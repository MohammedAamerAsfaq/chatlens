"""Store Microsoft Graph messages as email threads and messages (plain ORM, no Graph calls).

Upserts are idempotent on the Graph immutable id, so re-reading a folder never duplicates mail.
"""
from django.db import transaction
from django.db.models import F
from django.utils.dateparse import parse_datetime

from apps.channel_accounts.models import EmailMessage, EmailThread

BODY_LIMIT = 200_000
PREVIEW_LIMIT = 255
PARTICIPANT_LIMIT = 20


def _recipient(row):
    address = ((row or {}).get('emailAddress') or {})
    return {'name': (address.get('name') or '').strip(), 'address': (address.get('address') or '').strip()}


def _recipients(rows):
    return [r for r in (_recipient(row) for row in rows or []) if r['address'] or r['name']]


def _time(value):
    parsed = parse_datetime(value) if value else None
    if value and parsed is None:
        raise ValueError(f'Microsoft Graph sent an unreadable date: {value!r}')
    return parsed


def _merge_participants(current, people, own_address):
    own = own_address.lower()
    merged = list(current or [])
    seen = {p['address'].lower() for p in merged if p.get('address')}
    for person in people:
        key = person['address'].lower()
        if not key or key == own or key in seen:
            continue
        seen.add(key)
        merged.append(person)
    return merged[:PARTICIPANT_LIMIT]


def message_fields(account, folder, item):
    """Model fields for one Graph message item."""
    sender = _recipient(item.get('from'))
    own = account.email_address.lower()
    outbound = folder == EmailMessage.FOLDER_SENT or sender['address'].lower() == own
    received = _time(item.get('receivedDateTime'))
    sent = _time(item.get('sentDateTime'))
    message_time = (sent if outbound else received) or received or sent
    if message_time is None:
        raise ValueError(f'Microsoft Graph sent message {item.get("id")} without a date.')
    return {
        'internet_message_id': (item.get('internetMessageId') or '')[:998],
        'folder': folder,
        'direction': EmailMessage.DIRECTION_OUTBOUND if outbound else EmailMessage.DIRECTION_INBOUND,
        'from_name': sender['name'][:255],
        'from_address': sender['address'][:320],
        'to': _recipients(item.get('toRecipients')),
        'cc': _recipients(item.get('ccRecipients')),
        'subject': (item.get('subject') or '')[:998],
        'body_text': ((item.get('body') or {}).get('content') or '')[:BODY_LIMIT],
        'has_attachments': bool(item.get('hasAttachments')),
        'message_time': message_time,
        'is_read_in_outlook': bool(item.get('isRead')),
    }


def upsert_message(account, folder, item, *, live):
    """Create or update the message for one Graph delta item.

    Returns (message, created); (None, False) for drafts and removals. `live` is False during
    the first import, so old mail does not count as unread in ChatLens.
    """
    if '@removed' in item:
        mark_removed(account, item['id'])
        return None, False
    if item.get('isDraft'):
        return None, False
    fields = message_fields(account, folder, item)
    conversation_id = item.get('conversationId') or fields['internet_message_id'] or item['id']
    with transaction.atomic():
        thread, _ = EmailThread.objects.select_for_update().get_or_create(
            account=account, conversation_id=conversation_id[:512],
            defaults={'subject': fields['subject']},
        )
        message = EmailMessage.objects.filter(account=account, provider_message_id=item['id']).first()
        created = message is None
        if created:
            message = EmailMessage.objects.create(account=account, thread=thread, provider_message_id=item['id'], **fields)
        else:
            for name, value in fields.items():
                setattr(message, name, value)
            message.thread = thread
            message.removed_in_outlook = False
            message.save()
        _update_thread(thread, account, message, fields, count_unread=(
            created and live and message.direction == EmailMessage.DIRECTION_INBOUND and not message.is_read_in_outlook
        ))
    return message, created


def _update_thread(thread, account, message, fields, *, count_unread):
    people = [{'name': message.from_name, 'address': message.from_address}, *message.to, *message.cc]
    thread.participants = _merge_participants(thread.participants, people, account.email_address)
    if not thread.subject and fields['subject']:
        thread.subject = fields['subject']
    thread.has_attachments = thread.has_attachments or message.has_attachments
    if thread.last_message_at is None or message.message_time >= thread.last_message_at:
        thread.last_message_at = message.message_time
        thread.last_message_preview = preview(message.body_text)
    thread.save()
    if count_unread:
        EmailThread.objects.filter(pk=thread.pk).update(unread_count=F('unread_count') + 1)


def preview(text):
    return ' '.join((text or '').split())[:PREVIEW_LIMIT]


def set_read_in_outlook(account, provider_message_id, is_read):
    """Apply a read/unread change made in Outlook. Returns how many stored messages it matched."""
    return EmailMessage.objects.filter(account=account, provider_message_id=provider_message_id).update(
        is_read_in_outlook=bool(is_read),
    )


def mark_removed(account, provider_message_id):
    """Graph reports the message gone from a synced folder: moved elsewhere or deleted. Kept and
    marked, so the conversation still shows what was said."""
    return EmailMessage.objects.filter(account=account, provider_message_id=provider_message_id).update(removed_in_outlook=True)
