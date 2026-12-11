"""Email Inbox API: threads, messages and replies of synced Microsoft 365 mailboxes.

Mail arrives through the `channel_accounts.sync_email` task (every minute, queue `email`).
A reply is stored as a `pending` message and its send task is enqueued in the same
transaction; it is refused up front when the mailbox cannot send or the sync is not running.
"""
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.channel_accounts.email_sync.store import preview
from apps.channel_accounts.email_sync.sync import sync_is_running
from apps.channel_accounts.inbox_views import (
    CHATS_VIEW, MESSAGES_SEND, MESSAGES_VIEW, _forbidden, _not_found, _parse_time,
)
from apps.channel_accounts.models import ChannelAccountStatus, EmailAccount, EmailMessage, EmailThread
from apps.queue_management.services import QueueConfigurationError, enqueue_task
from apps.tenancy.services.access import visible_accounts_queryset
from apps.tenancy.services.authorization import permission_scope

TEXT_LIMIT = 100_000
DEFAULT_PAGE = 30
MAX_PAGE = 100


class ReplySerializer(serializers.Serializer):
    text = serializers.CharField(max_length=TEXT_LIMIT, trim_whitespace=True, error_messages={
        'blank': 'Type a reply first.',
        'max_length': f'A reply can be at most {TEXT_LIMIT} characters.',
    })
    reply_all = serializers.BooleanField(default=False)
    message_id = serializers.IntegerField(required=False, min_value=1)


def _visible_account_ids(user, permission_code):
    return visible_accounts_queryset(user, EmailAccount.objects.all(), permission_code=permission_code).values('pk')


def _thread(request, pk, permission_code):
    return (
        EmailThread.objects.select_related('account__communication_account')
        .filter(pk=pk, account__in=_visible_account_ids(request.user, permission_code)).first()
    )


def thread_payload(thread):
    account = thread.account
    return {
        'id': thread.pk,
        'account_id': account.pk,
        'account_name': account.communication_account.name,
        'account_email': account.email_address,
        'subject': thread.subject,
        'participants': thread.participants,
        'last_message_at': thread.last_message_at,
        'last_message_preview': thread.last_message_preview,
        'unread_count': thread.unread_count,
        'has_attachments': thread.has_attachments,
    }


def message_payload(message):
    return {
        'id': message.pk,
        'thread_id': message.thread_id,
        'direction': message.direction,
        'folder': message.folder,
        'from_name': message.from_name,
        'from_address': message.from_address,
        'to': message.to,
        'cc': message.cc,
        'subject': message.subject,
        'body_text': message.body_text,
        'has_attachments': message.has_attachments,
        'attachments': message.attachments,
        'message_time': message.message_time,
        'removed_in_outlook': message.removed_in_outlook,
        'reply_all': message.reply_all,
        'sent_from_chatlens': message.sent_by_id is not None or bool(message.send_status),
        'send_status': message.send_status,
        'send_error': message.send_error,
    }


def _send_blocker(account):
    """Why a reply cannot be queued for this mailbox right now, or ''."""
    if not account.communication_account.is_active:
        return 'This mailbox is disabled.'
    if not account.sync_supported:
        return 'Replying is available for Microsoft 365 mailboxes only for now.'
    if account.status != ChannelAccountStatus.CONNECTED:
        return account.last_error or 'This mailbox is not connected.'
    if not sync_is_running(account):
        return ('Email sync has not run in the last few minutes, so the reply could not be sent. '
                'Make sure ChatLensTaskWorker and ChatLensTaskScheduler are running, then try again.')
    return ''


def _reply_target(thread, message_id):
    messages = thread.messages.filter(provider_message_id__isnull=False)
    if message_id:
        return messages.filter(pk=message_id).first()
    inbound = messages.filter(direction=EmailMessage.DIRECTION_INBOUND, removed_in_outlook=False)
    return (inbound.order_by('-message_time', '-pk').first()
            or messages.filter(removed_in_outlook=False).order_by('-message_time', '-pk').first())


def _recipients(account, target, reply_all):
    own = account.email_address.lower()
    if target.direction == EmailMessage.DIRECTION_OUTBOUND:
        people = list(target.to) + (list(target.cc) if reply_all else [])
    else:
        people = [{'name': target.from_name, 'address': target.from_address}]
        if reply_all:
            people += list(target.to) + list(target.cc)
    seen, result = set(), []
    for person in people:
        key = (person.get('address') or '').lower()
        if key and key != own and key not in seen:
            seen.add(key)
            result.append(person)
    return result


def _enqueue_send(message, user):
    enqueue_task(
        task_key='channel_accounts.send_email_reply', queue_name='email',
        payload={'version': 1, 'message_id': message.pk},
        idempotency_key=f'email-reply:{message.pk}', max_attempts=1,
        company=message.account.communication_account.company, created_by=user,
    )


def _queue_error(exc):
    return Response({'detail': f'The reply could not be queued: {exc}', 'code': 'cannot_send'}, status=status.HTTP_409_CONFLICT)


# ── endpoints ────────────────────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def threads_view(request):
    if not permission_scope(request.user, CHATS_VIEW):
        return _forbidden()
    threads = EmailThread.objects.select_related('account__communication_account').filter(
        account__in=_visible_account_ids(request.user, CHATS_VIEW), last_message_at__isnull=False,
    )
    params = request.query_params
    account = params.get('account', '')
    if account:
        if not account.isdigit():
            return Response({'account': 'Use an account id.'}, status=status.HTTP_400_BAD_REQUEST)
        threads = threads.filter(account_id=int(account))
    if params.get('unread') in ('1', 'true'):
        threads = threads.filter(unread_count__gt=0)
    search = (params.get('search') or '').strip()
    if search:
        matching = EmailMessage.objects.filter(
            Q(from_address__icontains=search) | Q(from_name__icontains=search) | Q(subject__icontains=search),
        ).values('thread_id')
        threads = threads.filter(Q(subject__icontains=search) | Q(pk__in=matching))
    try:
        limit = min(max(int(params.get('limit', 100)), 1), 300)
    except ValueError:
        limit = 100
    threads = threads.order_by(F('last_message_at').desc(nulls_last=True), '-pk')[:limit]
    return Response([thread_payload(thread) for thread in threads])


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def thread_messages_view(request, pk):
    """Newest page by default; `before`/`after` page by message time; `ids` re-reads given
    messages (the inbox uses it to follow replies that are still sending)."""
    if not permission_scope(request.user, MESSAGES_VIEW):
        return _forbidden()
    thread = _thread(request, pk, MESSAGES_VIEW)
    if not thread:
        return _not_found('Conversation')
    messages = thread.messages.all()
    params = request.query_params
    if params.get('ids'):
        try:
            ids = [int(value) for value in params['ids'].split(',') if value.strip()][:MAX_PAGE]
        except ValueError:
            return Response({'ids': 'Use comma-separated message ids.'}, status=status.HTTP_400_BAD_REQUEST)
        return Response([message_payload(m) for m in messages.filter(pk__in=ids).order_by('message_time', 'pk')])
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
    return Response([message_payload(m) for m in rows])


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def thread_mark_read_view(request, pk):
    if not permission_scope(request.user, CHATS_VIEW):
        return _forbidden()
    thread = _thread(request, pk, CHATS_VIEW)
    if not thread:
        return _not_found('Conversation')
    EmailThread.objects.filter(pk=thread.pk).update(unread_count=0)
    return Response({'unread_count': 0})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def thread_reply_view(request, pk):
    if not permission_scope(request.user, MESSAGES_SEND):
        return _forbidden()
    thread = _thread(request, pk, MESSAGES_SEND)
    if not thread:
        return _not_found('Conversation')
    serializer = ReplySerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    account = thread.account
    blocker = _send_blocker(account)
    if blocker:
        return Response({'detail': blocker, 'code': 'cannot_send'}, status=status.HTTP_409_CONFLICT)
    target = _reply_target(thread, data.get('message_id'))
    if target is None:
        return Response({'detail': 'There is no synced email in this conversation to reply to.', 'code': 'cannot_send'},
                        status=status.HTTP_409_CONFLICT)
    now = timezone.now()
    subject = thread.subject or target.subject
    try:
        with transaction.atomic():
            message = EmailMessage.objects.create(
                account=account, thread=thread, direction=EmailMessage.DIRECTION_OUTBOUND,
                folder=EmailMessage.FOLDER_SENT, from_name=account.display_name, from_address=account.email_address,
                to=_recipients(account, target, data['reply_all']), subject=subject if subject.lower().startswith('re:') else f'RE: {subject}',
                body_text=data['text'], message_time=now, is_read_in_outlook=True, reply_to=target,
                reply_all=data['reply_all'], send_status=EmailMessage.SEND_PENDING, sent_by=request.user,
            )
            EmailThread.objects.filter(pk=thread.pk).update(last_message_at=now, last_message_preview=preview(data['text']))
            _enqueue_send(message, request.user)
    except QueueConfigurationError as exc:
        return _queue_error(exc)
    return Response(message_payload(message), status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def message_retry_view(request, pk):
    if not permission_scope(request.user, MESSAGES_SEND):
        return _forbidden()
    message = (
        EmailMessage.objects.select_related('account__communication_account')
        .filter(pk=pk, account__in=_visible_account_ids(request.user, MESSAGES_SEND)).first()
    )
    if not message:
        return _not_found('Message')
    if message.send_status != EmailMessage.SEND_FAILED:
        return Response({'detail': 'Only a reply that failed to send can be retried.'}, status=status.HTTP_409_CONFLICT)
    blocker = _send_blocker(message.account)
    if blocker:
        return Response({'detail': blocker, 'code': 'cannot_send'}, status=status.HTTP_409_CONFLICT)
    try:
        with transaction.atomic():
            message.send_status = EmailMessage.SEND_PENDING
            message.send_error = ''
            message.message_time = timezone.now()
            # The stale-reply check counts from created_at, so a retry gets a fresh window.
            message.created_at = message.message_time
            message.save(update_fields=['send_status', 'send_error', 'message_time', 'created_at'])
            _enqueue_send(message, request.user)
    except QueueConfigurationError as exc:
        return _queue_error(exc)
    return Response(message_payload(message))
