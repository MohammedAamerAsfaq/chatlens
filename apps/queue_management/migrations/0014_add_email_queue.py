from django.db import migrations


def add_queue(apps, schema_editor):
    QueueDefinition = apps.get_model('queue_management', 'QueueDefinition')
    QueueDefinition.objects.get_or_create(
        name='email',
        defaults={
            'display_name': 'Email',
            # One mailbox sync plus replies in parallel.
            'max_concurrency': 3,
            # A first import reads up to 7 days of mail and attachment details.
            'task_timeout_seconds': 900,
            'lock_timeout_seconds': 960,
            # Sync runs again every minute anyway, and a send must never repeat by itself.
            'default_max_attempts': 1,
        },
    )


def remove_queue(apps, schema_editor):
    apps.get_model('queue_management', 'QueueDefinition').objects.filter(name='email').delete()


class Migration(migrations.Migration):
    dependencies = [('queue_management', '0013_add_apiconsumer_webhooks_queue')]
    operations = [migrations.RunPython(add_queue, remove_queue)]
