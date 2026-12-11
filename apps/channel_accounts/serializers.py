from rest_framework import serializers

from apps.channel_accounts.connectors.email import OAUTH_PROVIDERS
from apps.channel_accounts.models import EmailAccount, TelegramAccount

SECURITY = [choice for choice, _ in EmailAccount.SECURITY_CHOICES]


class TelegramBotSerializer(serializers.Serializer):
    connection_type = serializers.ChoiceField(choices=[TelegramAccount.TYPE_BOT])
    name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    bot_token = serializers.CharField(max_length=255, trim_whitespace=True)


class TelegramUserSerializer(serializers.Serializer):
    connection_type = serializers.ChoiceField(choices=[TelegramAccount.TYPE_USER])
    name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    phone_number = serializers.RegexField(
        r'^\+?[0-9][0-9 ()-]{5,24}$', max_length=30,
        error_messages={'invalid': 'Enter the phone number with country code, e.g. +971 50 123 4567.'},
    )

    def validate_phone_number(self, value):
        digits = ''.join(ch for ch in value if ch.isdigit())
        return f'+{digits}'


class TelegramCodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=20)


class TelegramPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(max_length=255, trim_whitespace=False)


class ImapConnectSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    email_address = serializers.EmailField()
    username = serializers.CharField(max_length=254, required=False, allow_blank=True)
    password = serializers.CharField(max_length=1024, trim_whitespace=False)
    imap_host = serializers.CharField(max_length=255)
    imap_port = serializers.IntegerField(min_value=1, max_value=65535)
    imap_security = serializers.ChoiceField(choices=SECURITY)
    smtp_host = serializers.CharField(max_length=255)
    smtp_port = serializers.IntegerField(min_value=1, max_value=65535)
    smtp_security = serializers.ChoiceField(choices=SECURITY)


class OAuthStartSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(choices=list(OAUTH_PROVIDERS))
    name = serializers.CharField(max_length=255, required=False, allow_blank=True)


class RenameSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    is_active = serializers.BooleanField()


def _common(account):
    communication = account.communication_account
    return {
        'id': account.pk,
        'communication_account_id': communication.pk,
        'name': communication.name,
        'is_active': communication.is_active,
        'status': account.status,
        'last_error': account.last_error,
        'last_verified_at': account.last_verified_at,
        'created_at': account.created_at,
        'has_credentials': bool(account.encrypted_secret),
    }


def telegram_payload(account):
    return {
        **_common(account),
        'channel': 'telegram',
        'connection_type': account.connection_type,
        'display_name': account.display_name,
        'username': account.username,
        'telegram_id': account.telegram_id,
        'phone_number': account.phone_number,
        'sync_state': account.sync_state,
        'history_imported_at': account.history_imported_at,
        'listener_heartbeat_at': account.listener_heartbeat_at,
        'listener_running': _listener_running(account),
        'listener_error': account.listener_error,
    }


def _listener_running(account):
    from apps.channel_accounts.services import listener_is_running
    return listener_is_running(account)


def email_payload(account):
    return {
        **_common(account),
        'channel': account.communication_account.channel,
        'auth_type': account.auth_type,
        'email_address': account.email_address,
        'display_name': account.display_name,
        'imap_host': account.imap_host,
        'imap_port': account.imap_port,
        'imap_security': account.imap_security,
        'smtp_host': account.smtp_host,
        'smtp_port': account.smtp_port,
        'smtp_security': account.smtp_security,
        'username': account.username,
        'sync_supported': account.sync_supported,
        'sync_state': account.sync_state,
        'sync_running': _email_sync_running(account),
        'history_imported_at': account.history_imported_at,
        'last_synced_at': account.last_synced_at,
        'sync_error': account.sync_error,
    }


def _email_sync_running(account):
    from apps.channel_accounts.email_sync.sync import sync_is_running
    return sync_is_running(account)
