"""Pull new and changed mail of a Microsoft 365 mailbox (Inbox and Sent Items) via Graph delta."""
from datetime import timedelta

from django.utils import timezone

from apps.channel_accounts.connectors.graph_mail import DeltaExpired, GraphMailbox
from apps.channel_accounts.email_sync import store
from apps.channel_accounts.models import ChannelAccountStatus, EmailAccount, EmailMessage, SyncState

HISTORY_DAYS = 7
FOLDERS = (EmailMessage.FOLDER_INBOX, EmailMessage.FOLDER_SENT)
# The task scheduler runs the sync every minute; older than this means it is not running.
SYNC_FRESH_SECONDS = 5 * 60
# A reply still "sending" after this long was lost (worker stopped mid-send); say so.
PENDING_REPLY_TIMEOUT = timedelta(minutes=10)
REAUTH_MESSAGE = (
    'Microsoft sign-in for this mailbox has expired or was revoked. Connect it again with '
    'Microsoft (same address) to resume syncing; synced mail is kept.'
)


def sync_is_running(account, now=None):
    now = now or timezone.now()
    return bool(account.last_synced_at and (now - account.last_synced_at).total_seconds() < SYNC_FRESH_SECONDS)


def sync_accounts():
    return EmailAccount.objects.filter(
        auth_type=EmailAccount.AUTH_MICROSOFT, status=ChannelAccountStatus.CONNECTED,
        communication_account__is_active=True,
    ).order_by('pk')


def record_failure(account_id, exc):
    detail = getattr(exc, 'detail', None) or f'{exc.__class__.__name__}: {exc}'
    updates = {'sync_state': SyncState.ERROR, 'sync_error': detail, 'updated_at': timezone.now()}
    if getattr(exc, 'code', '') == 'reauth_required':
        updates.update(status=ChannelAccountStatus.ERROR, last_error=REAUTH_MESSAGE)
    EmailAccount.objects.filter(pk=account_id).update(**updates)


def fail_stale_replies(account_id, now):
    return EmailMessage.objects.filter(
        account_id=account_id, send_status=EmailMessage.SEND_PENDING,
        created_at__lt=now - PENDING_REPLY_TIMEOUT,
    ).update(
        send_status=EmailMessage.SEND_FAILED,
        send_error='Sending did not finish (the task worker stopped). Check Sent Items in Outlook before retrying.',
    )


def _complete_item(account, item, mailbox):
    """A delta item ready for store.upsert_message, or None when it was fully applied here.

    Graph sends a message changed after the first round with only its id and the changed
    fields. A read/unread change to a stored message is applied directly; any other partial
    change (or one for a message ChatLens does not have) is replaced by the full message.
    """
    if '@removed' in item or 'receivedDateTime' in item:
        return item
    changed = {key for key in item if key != 'id' and not key.startswith('@odata.')}
    if changed <= {'isRead'} and store.set_read_in_outlook(account, item['id'], item.get('isRead')):
        return None
    full = mailbox.message(item['id'])
    if full is None:
        # Gone between the change and now; the next delta reports the removal too.
        return {'id': item['id'], '@removed': {'reason': 'deleted'}}
    return full


def sync_account(account_id, *, mailbox=None, now=None):
    """Sync one mailbox; on failure the reason is saved on the account and re-raised."""
    now = now or timezone.now()
    account = EmailAccount.objects.get(pk=account_id)
    first_import = account.history_imported_at is None
    if first_import and account.sync_state != SyncState.IMPORTING:
        EmailAccount.objects.filter(pk=account_id).update(sync_state=SyncState.IMPORTING)
    mailbox = mailbox or GraphMailbox(account_id)
    counts = {'created': 0, 'updated': 0, 'removed': 0, 'stale_replies_failed': fail_stale_replies(account_id, now)}
    try:
        for folder in FOLDERS:
            link = (account.delta_links or {}).get(folder)
            try:
                items, new_link = mailbox.delta(folder, link, now - timedelta(days=HISTORY_DAYS))
            except DeltaExpired:
                # Re-read from shortly before the last good sync; upserts make the overlap harmless.
                since = (account.last_synced_at or now) - timedelta(days=1)
                items, new_link = mailbox.delta(folder, None, max(since, now - timedelta(days=HISTORY_DAYS)))
            for item in items:
                item = _complete_item(account, item, mailbox)
                if item is None:
                    counts['updated'] += 1
                    continue
                if '@removed' in item:
                    counts['removed'] += 1
                message, created = store.upsert_message(account, folder, item, live=not first_import)
                if message is None:
                    continue
                counts['created' if created else 'updated'] += 1
                if message.has_attachments and not message.attachments:
                    message.attachments = mailbox.attachments(message.provider_message_id)
                    message.save(update_fields=['attachments'])
            account.delta_links = {**(account.delta_links or {}), folder: new_link}
            EmailAccount.objects.filter(pk=account_id).update(delta_links=account.delta_links)
    except Exception as exc:
        record_failure(account_id, exc)
        raise
    updates = {
        'sync_state': SyncState.LIVE, 'sync_error': '', 'last_synced_at': now, 'updated_at': now,
        # A successful sync proves the sign-in works.
        'status': ChannelAccountStatus.CONNECTED, 'last_error': '',
    }
    if first_import:
        updates['history_imported_at'] = now
    EmailAccount.objects.filter(pk=account_id).update(**updates)
    return counts


def sync_all():
    """Sync every connected Microsoft 365 mailbox; one failing mailbox does not stop the rest,
    but any failure fails the task so it is visible in Task Operations."""
    results, failures = {}, []
    for account_id in sync_accounts().values_list('pk', flat=True):
        try:
            results[account_id] = sync_account(account_id)
        except Exception as exc:  # noqa: BLE001 - recorded on the mailbox, reported below
            failures.append(f'mailbox {account_id}: {getattr(exc, "detail", None) or exc}')
    if failures:
        raise RuntimeError('Email sync failed for ' + '; '.join(failures))
    return {'mailboxes': len(results), 'results': results}
