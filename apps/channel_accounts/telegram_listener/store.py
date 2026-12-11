"""Database side of the Telegram listener.

Plain, synchronous Django ORM functions; the listener calls them through sync_to_async.
They take simple dataclasses rather than Telethon objects so they can be tested without
Telegram. Every write is idempotent on (chat, telegram_message_id).
"""
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.db.models import F, Max
from django.utils import timezone

from apps.channel_accounts.models import (
    ChannelAccountStatus, TelegramAccount, TelegramChat, TelegramMessage, TelegramSyncState,
)
from apps.tenancy.services import secret_box

PREVIEW_LENGTH = 255
MEDIA_LABELS = {
    'photo': 'Photo', 'video': 'Video', 'voice': 'Voice message', 'audio': 'Audio', 'document': 'Document',
    'sticker': 'Sticker', 'location': 'Location', 'contact': 'Contact', 'other': 'Message',
}


@dataclass
class ChatInfo:
    peer_id: int
    chat_type: str  # TelegramChat.TYPE_PRIVATE | TYPE_GROUP
    title: str = ''
    username: str = ''
    access_hash: int | None = None


@dataclass
class MessageInfo:
    telegram_message_id: int
    direction: str
    message_time: datetime
    text: str = ''
    message_type: str = 'text'
    media_file_name: str = ''
    sender_id: int | None = None
    sender_name: str = ''
    sender_username: str = ''
    reply_to_message_id: int | None = None
    edited_at: datetime | None = None


@dataclass
class ListenerAccount:
    id: int
    session_string: str
    history_imported: bool


@dataclass
class PendingReply:
    id: int
    chat_id: int
    peer_id: int
    chat_type: str
    access_hash: int | None
    text: str


def preview(info: MessageInfo) -> str:
    if info.text:
        return info.text[:PREVIEW_LENGTH]
    label = MEDIA_LABELS.get(info.message_type, 'Message')
    return f'{label}: {info.media_file_name}'[:PREVIEW_LENGTH] if info.media_file_name else label


# ── accounts and listener state ──────────────────────────────────────────────

def listener_accounts():
    """Connected, enabled personal accounts the listener should hold a connection for.

    An account whose secret cannot be decrypted is marked as needing attention rather than
    skipped silently."""
    rows = []
    accounts = TelegramAccount.objects.filter(
        connection_type=TelegramAccount.TYPE_USER, status=ChannelAccountStatus.CONNECTED,
        communication_account__is_active=True,
    ).exclude(encrypted_secret='')
    for account in accounts:
        try:
            session = secret_box.decrypt(account.encrypted_secret)
        except secret_box.SecretBoxError as exc:
            set_listener_error(account.pk, f'Cannot read the stored Telegram login: {exc}')
            continue
        rows.append(ListenerAccount(account.pk, session, account.history_imported_at is not None))
    return rows


def heartbeat(account_ids):
    if account_ids:
        TelegramAccount.objects.filter(pk__in=account_ids).update(listener_heartbeat_at=timezone.now())


def set_sync_state(account_id, state, error=''):
    TelegramAccount.objects.filter(pk=account_id).update(
        sync_state=state, listener_error=error, listener_heartbeat_at=timezone.now(),
    )


def set_listener_error(account_id, error):
    set_sync_state(account_id, TelegramSyncState.ERROR, error)


def mark_session_ended(account_id, detail):
    """The login was revoked or logged out elsewhere: the account needs reconnecting."""
    TelegramAccount.objects.filter(pk=account_id).update(
        status=ChannelAccountStatus.ERROR, last_error=detail,
        sync_state=TelegramSyncState.ERROR, listener_error=detail, listener_heartbeat_at=timezone.now(),
    )


def finish_history_import(account_id):
    TelegramAccount.objects.filter(pk=account_id, history_imported_at__isnull=True).update(
        history_imported_at=timezone.now(),
    )


def latest_message_ids(account_id):
    """{peer_id: newest telegram_message_id stored} — where each chat's catch-up starts."""
    rows = (
        TelegramMessage.objects.filter(account_id=account_id, telegram_message_id__isnull=False)
        .values('chat__peer_id').annotate(newest=Max('telegram_message_id'))
    )
    return {row['chat__peer_id']: row['newest'] for row in rows}


# ── chats and messages ───────────────────────────────────────────────────────

def upsert_chat(account_id, info: ChatInfo, unread_count=None):
    defaults = {'chat_type': info.chat_type}
    if info.title:
        defaults['title'] = info.title[:255]
    if info.username:
        defaults['username'] = info.username[:100]
    if info.access_hash is not None:
        defaults['access_hash'] = info.access_hash
    if unread_count is not None:
        defaults['unread_count'] = max(0, unread_count)
    chat, _ = TelegramChat.objects.update_or_create(account_id=account_id, peer_id=info.peer_id, defaults=defaults)
    return chat


def store_message(account_id, chat_info: ChatInfo, info: MessageInfo, *, live=True):
    """Insert or update one message; returns True when it was new.

    A new inbound message received live counts as unread; history imports take the unread
    count from Telegram's dialog instead (see upsert_chat)."""
    with transaction.atomic():
        chat = upsert_chat(account_id, chat_info)
        fields = _message_fields(info)
        message, created = TelegramMessage.objects.update_or_create(
            chat=chat, telegram_message_id=info.telegram_message_id,
            defaults={**fields, 'account_id': account_id},
        )
        if created and (chat.last_message_at is None or info.message_time >= chat.last_message_at):
            update = {'last_message_at': info.message_time, 'last_message_preview': preview(info)}
            if live and info.direction == TelegramMessage.DIRECTION_INBOUND:
                update['unread_count'] = F('unread_count') + 1
            TelegramChat.objects.filter(pk=chat.pk).update(**update)
        elif created and live and info.direction == TelegramMessage.DIRECTION_INBOUND:
            TelegramChat.objects.filter(pk=chat.pk).update(unread_count=F('unread_count') + 1)
    return created


def _message_fields(info: MessageInfo):
    return {
        'direction': info.direction,
        'message_time': info.message_time,
        'text': info.text or '',
        'message_type': info.message_type,
        'media_file_name': (info.media_file_name or '')[:255],
        'sender_id': info.sender_id,
        'sender_name': (info.sender_name or '')[:255],
        'sender_username': (info.sender_username or '')[:100],
        'reply_to_message_id': info.reply_to_message_id,
        'edited_at': info.edited_at,
    }


def mark_deleted(account_id, telegram_message_ids, peer_id=None):
    """Telegram reports deletions in private chats and basic groups without saying which
    chat (their message ids are unique across the account); supergroups give the chat."""
    qs = TelegramMessage.objects.filter(account_id=account_id, telegram_message_id__in=list(telegram_message_ids))
    if peer_id is not None:
        qs = qs.filter(chat__peer_id=peer_id)
    else:
        # Supergroup ids are per-chat and would collide, so only match account-wide id spaces.
        qs = qs.exclude(chat__peer_id__lte=-1000000000000)
    return qs.update(is_deleted=True)


# ── replies typed in ChatLens ────────────────────────────────────────────────

def claim_pending_replies(account_id, limit=5):
    """Pending replies for one account, oldest first. Only one listener process runs at a
    time (it holds a database advisory lock), so reading them is enough to own them."""
    rows = list(
        TelegramMessage.objects.select_related('chat')
        .filter(account_id=account_id, send_status=TelegramMessage.SEND_PENDING, telegram_message_id__isnull=True)
        .order_by('created_at', 'pk')[:limit]
    )
    return [
        PendingReply(row.pk, row.chat_id, row.chat.peer_id, row.chat.chat_type, row.chat.access_hash, row.text)
        for row in rows
    ]


def mark_reply_sent(reply_id, telegram_message_id, message_time):
    """Attach Telegram's id to the reply. If the listener already stored the same message
    from Telegram's update stream, that copy is removed so it appears once."""
    with transaction.atomic():
        reply = TelegramMessage.objects.select_for_update().select_related('chat').get(pk=reply_id)
        TelegramMessage.objects.filter(
            chat_id=reply.chat_id, telegram_message_id=telegram_message_id,
        ).exclude(pk=reply.pk).delete()
        reply.telegram_message_id = telegram_message_id
        reply.message_time = message_time
        reply.send_status = TelegramMessage.SEND_SENT
        reply.send_error = ''
        reply.save(update_fields=['telegram_message_id', 'message_time', 'send_status', 'send_error'])
        TelegramChat.objects.filter(pk=reply.chat_id).update(
            last_message_at=message_time, last_message_preview=reply.text[:PREVIEW_LENGTH],
        )


def mark_reply_failed(reply_id, error):
    TelegramMessage.objects.filter(pk=reply_id, send_status=TelegramMessage.SEND_PENDING).update(
        send_status=TelegramMessage.SEND_FAILED, send_error=error[:2000],
    )

