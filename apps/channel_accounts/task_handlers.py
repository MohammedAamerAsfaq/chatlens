"""Durable tasks for email inboxes (queue `email`)."""
from apps.task_management.registry import UnsupportedTaskPayload, task_handler, validate_versioned_message_payload


def validate_sync_payload(payload):
    if not isinstance(payload, dict) or payload.get('version') != 1:
        raise UnsupportedTaskPayload('Payload version 1 is required.')


@task_handler(
    key='channel_accounts.sync_email', default_queue='email',
    payload_validator=validate_sync_payload, retry_safe=True,
)
def sync_email_task(payload, context):
    from apps.channel_accounts.email_sync.sync import sync_all
    return sync_all()


@task_handler(
    key='channel_accounts.send_email_reply', default_queue='email',
    payload_validator=validate_versioned_message_payload, retry_safe=False,
)
def send_email_reply_task(payload, context):
    from apps.channel_accounts.email_sync.send import send_reply
    return send_reply(payload['message_id'])
