"""Send a reply typed in ChatLens through Microsoft Graph (run by the task worker).

Sending is not idempotent, so a failed send is never retried automatically: the message is
marked failed with Graph's reason and the person decides whether to retry.
"""
from django.db import transaction

from apps.channel_accounts.connectors.errors import ConnectorError
from apps.channel_accounts.connectors.graph_mail import GraphMailbox
from apps.channel_accounts.email_sync.sync import record_failure
from apps.channel_accounts.models import EmailMessage

MERGED_FIELDS = ('internet_message_id', 'folder', 'to', 'cc', 'subject', 'body_text', 'has_attachments',
                 'attachments', 'message_time', 'is_read_in_outlook')


def send_reply(message_id, *, mailbox=None):
    message = EmailMessage.objects.select_related('account', 'reply_to').get(pk=message_id)
    if message.send_status != EmailMessage.SEND_PENDING:
        return {'skipped': f'send_status is {message.send_status or "empty"}'}
    target = message.reply_to
    try:
        if target is None or not target.provider_message_id:
            raise ConnectorError('The email being replied to is no longer available in ChatLens.')
        mailbox = mailbox or GraphMailbox(message.account_id)
        draft_id = mailbox.send_reply(target.provider_message_id, message.body_text, reply_all=message.reply_all)
    except Exception as exc:
        detail = getattr(exc, 'detail', None) or f'{exc.__class__.__name__}: {exc}'
        EmailMessage.objects.filter(pk=message.pk).update(send_status=EmailMessage.SEND_FAILED, send_error=detail)
        if getattr(exc, 'code', '') == 'reauth_required':
            record_failure(message.account_id, exc)
        raise
    mark_sent(message, draft_id)
    return {'sent': message.pk}


def mark_sent(message, provider_message_id):
    """Attach the Graph id; if the sync already stored the Sent Items copy, fold it in."""
    with transaction.atomic():
        message = EmailMessage.objects.select_for_update().get(pk=message.pk)
        copy = (
            EmailMessage.objects.select_for_update()
            .filter(account_id=message.account_id, provider_message_id=provider_message_id)
            .exclude(pk=message.pk).first()
        )
        if copy is not None:
            for name in MERGED_FIELDS:
                setattr(message, name, getattr(copy, name))
            copy.delete()
        message.provider_message_id = provider_message_id
        message.folder = EmailMessage.FOLDER_SENT
        message.send_status = EmailMessage.SEND_SENT
        message.send_error = ''
        message.save()
    return message
