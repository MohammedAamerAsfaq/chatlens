from django.db import migrations

# One ConnectionProvider per way of connecting. A provider becomes its channel's default only
# when that channel has no default yet, so an existing choice is never overridden.
PROVIDERS = [
    ('telegram_mtproto', 'Telegram (personal account)', 'telegram', 'mtproto_client', True),
    ('telegram_bot', 'Telegram Bot API', 'telegram', 'bot_api', False),
    ('gmail_api', 'Google (Gmail)', 'gmail', 'oauth_api', True),
    ('microsoft_graph', 'Microsoft 365 (Graph)', 'exchange', 'oauth_api', True),
    ('imap_smtp', 'IMAP / SMTP mailbox', 'imap', 'imap_client', True),
]


def seed(apps, schema_editor):
    ConnectionProvider = apps.get_model('tenancy', 'ConnectionProvider')
    for key, name, channel, provider_type, default in PROVIDERS:
        provider, created = ConnectionProvider.objects.get_or_create(
            key=key,
            defaults={'name': name, 'channel': channel, 'provider_type': provider_type, 'is_active': True},
        )
        if not created and provider.channel != channel:
            raise RuntimeError(f'ConnectionProvider "{key}" exists for channel "{provider.channel}", expected "{channel}".')
        if default and not ConnectionProvider.objects.filter(channel=channel, is_default_for_channel=True).exists():
            provider.is_default_for_channel = True
            provider.save(update_fields=['is_default_for_channel'])


class Migration(migrations.Migration):
    dependencies = [
        ('channel_accounts', '0001_initial'),
        ('tenancy', '0018_membership_drop_role_field'),
    ]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
