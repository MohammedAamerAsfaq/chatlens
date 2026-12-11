"""Telegram Inbox API: chats, messages and replies of personal Telegram accounts.

Messages arrive through the Telegram listener service (run_telegram_listener). Replies are
queued here as `pending` rows and sent by that service; a reply is refused up front when
the service is not running for the account, so nothing is queued into nothing.
"""
from django.db.models import F, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.channel_accounts.models import ChannelAccountStatus, TelegramAccount, TelegramChat, TelegramMessage
from apps.channel_accounts.services import listener_is_running
from apps.tenancy.services.access import visible_accounts_queryset
from apps.tenancy.services.authorization import permission_scope

CHATS_VIEW = 'conversations.chats.view'
MESSAGES_VIEW = 'conversations.messages.view'
MESSAGES_SEND = 'conversations.messages.send'
TEXT_LIMIT = 4096  # Telegram's limit for one text message
DEFAULT_PAGE = 40
MAX_PAGE = 200


class ReplySerializer(serializers.Serializer):
    text = serializers.CharField(max_length=TEXT_LIMIT, trim_whitespace=True, error_messages={
        'blank': 'Type a message first.',
        'max_length': f'Telegram allows at most {TEXT_LIMIT} characters in one message.',
    })


def _forbidden():
    return Response({'detail': 'You do not have permission to perform this action.'}, status=status.HTTP_403_FORBIDDEN)


def _not_found(what='Chat'):
    return Response({'detail': f'{what} not found.'}, status=status.HTTP_404_NOT_FOUND)


def _visible_account_ids(user, permission_code):
    accounts = TelegramAccount.objects.filter(connection_type=TelegramAccount.TYPE_USER)
    return visible_accounts_queryset(user, accounts, permission_code=permission_code).values('pk')


def _chat(request, pk, permission_code):
    return (
        TelegramChat.objects.select_related('account__communication_account')
        .filter(pk=pk, account__in=_visible_account_ids(request.user, permission_code)).first()
    )


def chat_payload(chat):
    return {
        'id': chat.pk,
        'account_id': chat.account_id,
        'account_name': chat.account.communication_account.name,
        'peer_id': chat.peer_id,
        'chat_type': chat.chat_type,
        'title': chat.title or (f'@{chat.username}' if chat.username else str(chat.peer_id)),
        'username': chat.username,
        'last_message_at': chat.last_message_at,
        'last_message_preview': chat.last_message_preview,
        'unread_count': chat.unread_count,
    }


def message_payload(message, quoted=None):
    payload = {
        'id': message.pk,
        'chat_id': message.chat_id,
        'telegram_message_id': message.telegram_message_id,
        'direction': message.direction,
        'sender_id': message.sender_id,
        'sender_name': message.sender_name,
        'sender_username': message.sender_username,
        'text': '' if message.is_deleted else message.text,
        'message_type': message.message_type,
        'media_file_name': message.media_file_name,
        'reply_to_message_id': message.reply_to_message_id,
        'reply_to': None,
        'message_time': message.message_time,
        'edited_at': message.edited_at,
        'is_deleted': message.is_deleted,
        'send_status': message.send_status,
        'send_error': message.send_error,
    }
    if quoted is not None:
        payload['reply_to'] = {
            'sender_name': quoted.sender_name or ('You' if quoted.direction == TelegramMessage.DIRECTION_OUTBOUND else ''),
            'text': '' if quoted.is_deleted else (quoted.text[:200] or quoted.get_message_type_display()),
        }
    return payload


def _payloads(messages):
    reply_ids = {m.reply_to_message_id for m in messages if m.reply_to_message_id}
    quoted = {}
    if reply_ids:
        chat_ids = {m.chat_id for m in messages}
        for row in TelegramMessage.objects.filter(chat_id__in=chat_ids, telegram_message_id__in=reply_ids):
            quoted[(row.chat_id, row.telegram_message_id)] = row
    return [message_payload(m, quoted.get((m.chat_id, m.reply_to_message_id))) for m in messages]


def _parse_time(value, name):
    parsed = parse_datetime(value) if value else None
    if value and parsed is None:
        raise serializers.ValidationError({name: 'Use an ISO date-time.'})
    return parsed


def _send_blocker(account):
    """Why a reply cannot be queued for this account right now, or ''."""
    if not account.communication_account.is_active:
        return 'This Telegram account is disabled.'
    if account.status != ChannelAccountStatus.CONNECTED:
        return account.last_error or 'This Telegram account is not connected.'
    if not listener_is_running(account):
        return ('The Telegram listener service is not running, so the message could not be sent. '
                'Start ChatLensTelegramListener and try again.')
    return ''


# ── endpoints ────────────────────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def chats_view(request):
    if not permission_scope(request.user, CHATS_VIEW):
        return _forbidden()
    chats = TelegramChat.objects.select_related('account__communication_account').filter(
        account__in=_visible_account_ids(request.user, CHATS_VIEW), last_message_at__isnull=False,
    )
    account = request.query_params.get('account', '')
    if account:
        if not account.isdigit():
            return Response({'account': 'Use an account id.'}, status=status.HTTP_400_BAD_REQUEST)
        chats = chats.filter(account_id=int(account))
    if request.query_params.get('type') in (TelegramChat.TYPE_PRIVATE, TelegramChat.TYPE_GROUP):
        chats = chats.filter(chat_type=request.query_params['type'])
    search = (request.query_params.get('search') or '').strip()
    if search:
        chats = chats.filter(Q(title__icontains=search) | Q(username__icontains=search.lstrip('@')))
    try:
        limit = min(max(int(request.query_params.get('limit', 100)), 1), 300)
    except ValueError:
        limit = 100
    chats = chats.order_by(F('last_message_at').desc(nulls_last=True), '-pk')[:limit]
    return Response([chat_payload(chat) for chat in chats])


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def chat_messages_view(request, pk):
    """Newest page by default; `before`/`after` page by message time; `ids` re-reads given
    messages (the inbox uses it to follow replies that are still sending)."""
    if not permission_scope(request.user, MESSAGES_VIEW):
        return _forbidden()
    chat = _chat(request, pk, MESSAGES_VIEW)
    if not chat:
        return _not_found()
    messages = chat.messages.all()
    params = request.query_params
    if params.get('ids'):
        try:
            ids = [int(value) for value in params['ids'].split(',') if value.strip()][:MAX_PAGE]
        except ValueError:
            return Response({'ids': 'Use comma-separated message ids.'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(_payloads(list(messages.filter(pk__in=ids).order_by('message_time', 'pk'))))
    try:
        limit = min(max(int(params.get('limit', DEFAULT_PAGE)), 1), MAX_PAGE)
    except ValueError:
        limit = DEFAULT_PAGE
    before = _parse_time(params.get('before'), 'before')
    after = _parse_time(params.get('after'), 'after')
    if after:
        rows = list(messages.filter(message_time__gte=after).order_by('message_time', 'pk')[:limit])
    else:
        if before:
            messages = messages.filter(message_time__lt=before)
        rows = list(messages.order_by('-message_time', '-pk')[:limit])
        rows.reverse()
    return Response(_payloads(rows))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def chat_mark_read_view(request, pk):
    if not permission_scope(request.user, CHATS_VIEW):
        return _forbidden()
    chat = _chat(request, pk, CHATS_VIEW)
    if not chat:
        return _not_found()
    TelegramChat.objects.filter(pk=chat.pk).update(unread_count=0)
    return Response({'unread_count': 0})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def chat_send_view(request, pk):
    if not permission_scope(request.user, MESSAGES_SEND):
        return _forbidden()
    chat = _chat(request, pk, MESSAGES_SEND)
    if not chat:
        return _not_found()
    serializer = ReplySerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    blocker = _send_blocker(chat.account)
    if blocker:
        return Response({'detail': blocker, 'code': 'cannot_send'}, status=status.HTTP_409_CONFLICT)
    message = TelegramMessage.objects.create(
        account=chat.account, chat=chat, direction=TelegramMessage.DIRECTION_OUTBOUND,
        text=serializer.validated_data['text'], message_type='text', message_time=timezone.now(),
        sender_id=chat.account.telegram_id, sender_name=chat.account.display_name,
        send_status=TelegramMessage.SEND_PENDING, sent_by=request.user,
    )
    return Response(message_payload(message), status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def message_retry_view(request, pk):
    if not permission_scope(request.user, MESSAGES_SEND):
        return _forbidden()
    message = (
        TelegramMessage.objects.select_related('account__communication_account')
        .filter(pk=pk, account__in=_visible_account_ids(request.user, MESSAGES_SEND)).first()
    )
    if not message:
        return _not_found('Message')
    if message.send_status != TelegramMessage.SEND_FAILED:
        return Response({'detail': 'Only a message that failed to send can be retried.'}, status=status.HTTP_409_CONFLICT)
    blocker = _send_blocker(message.account)
    if blocker:
        return Response({'detail': blocker, 'code': 'cannot_send'}, status=status.HTTP_409_CONFLICT)
    message.send_status = TelegramMessage.SEND_PENDING
    message.send_error = ''
    message.message_time = timezone.now()
    message.save(update_fields=['send_status', 'send_error', 'message_time'])
    return Response(message_payload(message))
