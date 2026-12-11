"""Connect, verify and remove Telegram and email accounts.

Credentials are verified before anything is stored, so a wrong token or password never
leaves a half-made account behind. The one exception is a personal Telegram login, which
is stored as "waiting for code" between steps so the user can finish it.
"""
import logging

from django.db import transaction
from django.utils import timezone

from apps.channel_accounts.connectors import email as email_connector
from apps.channel_accounts.connectors import graph_mail
from apps.channel_accounts.connectors import telegram as telegram_connector
from apps.channel_accounts.connectors.errors import ConnectorError
from apps.channel_accounts.models import ChannelAccountStatus, EmailAccount, TelegramAccount
from apps.tenancy.models import AccountEndpoint
from apps.tenancy.services import secret_box
from apps.tenancy.services.account_binding import bind_communication_account

logger = logging.getLogger(__name__)


LISTENER_FRESH_SECONDS = 60


def listener_is_running(account):
    """True when the Telegram listener service reported in for this account recently."""
    beat = getattr(account, 'listener_heartbeat_at', None)
    return bool(beat and (timezone.now() - beat).total_seconds() < LISTENER_FRESH_SECONDS)


class DuplicateAccountError(Exception):
    def __init__(self, detail, existing):
        self.detail = detail
        self.existing = existing
        super().__init__(detail)


# ── Telegram ─────────────────────────────────────────────────────────────────

def _telegram_duplicate(company, telegram_id, exclude_pk=None):
    queryset = TelegramAccount.objects.filter(
        communication_account__company=company, telegram_id=telegram_id,
    ).select_related('communication_account')
    if exclude_pk:
        queryset = queryset.exclude(pk=exclude_pk)
    return queryset.first()


def _set_telegram_identity(account, identity):
    account.telegram_id = identity.telegram_id
    account.username = identity.username
    account.display_name = identity.display_name
    if identity.phone_number:
        account.phone_number = identity.phone_number


def _telegram_handle(account):
    return f'@{account.username}' if account.username else (account.phone_number or str(account.telegram_id or ''))


def connect_telegram_bot(*, company, user, name, bot_token):
    identity = telegram_connector.verify_bot_token(bot_token)
    secret = secret_box.encrypt(bot_token.strip())  # fails loudly before anything is created
    existing = _telegram_duplicate(company, identity.telegram_id)
    if existing:
        raise DuplicateAccountError(f'@{identity.username} is already connected as "{existing.communication_account.name}".', existing)
    with transaction.atomic():
        communication, _ = bind_communication_account(
            company=company, owner=user, channel='telegram', provider_key='telegram_bot',
            name=name or f'@{identity.username}', external_account_id=f'telegram-bot:{identity.telegram_id}',
            endpoint_type=AccountEndpoint.TYPE_HANDLE, endpoint_value=f'@{identity.username}',
        )
        account = TelegramAccount(
            communication_account=communication, connection_type=TelegramAccount.TYPE_BOT,
            status=ChannelAccountStatus.CONNECTED, last_verified_at=timezone.now(),
            encrypted_secret=secret, created_by=user,
        )
        _set_telegram_identity(account, identity)
        account.save()
    return account


def start_telegram_login(*, company, user, name, phone_number):
    phone_number = (phone_number or '').strip()
    if not phone_number:
        raise ConnectorError('Enter the phone number of the Telegram account, with country code.', field='phone_number')
    secret_box.encrypt('check')  # refuse before Telegram sends a code we could not store
    session, code_hash = telegram_connector.send_login_code(phone_number)
    with transaction.atomic():
        communication, _ = bind_communication_account(
            company=company, owner=user, channel='telegram', provider_key='telegram_mtproto',
            name=name or phone_number, endpoint_type=AccountEndpoint.TYPE_PHONE, endpoint_value=phone_number,
        )
        return TelegramAccount.objects.create(
            communication_account=communication, connection_type=TelegramAccount.TYPE_USER,
            status=ChannelAccountStatus.PENDING_CODE, phone_number=phone_number,
            pending_code_hash=code_hash, encrypted_secret=secret_box.encrypt(session), created_by=user,
        )


def resend_telegram_code(account):
    _require(account, TelegramAccount.TYPE_USER, {ChannelAccountStatus.PENDING_CODE, ChannelAccountStatus.ERROR})
    session, code_hash = telegram_connector.send_login_code(account.phone_number)
    account.encrypted_secret = secret_box.encrypt(session)
    account.pending_code_hash = code_hash
    account.status = ChannelAccountStatus.PENDING_CODE
    account.last_error = ''
    account.save(update_fields=['encrypted_secret', 'pending_code_hash', 'status', 'last_error', 'updated_at'])
    return account


def submit_telegram_code(account, code):
    _require(account, TelegramAccount.TYPE_USER, {ChannelAccountStatus.PENDING_CODE})
    if not str(code or '').strip():
        raise ConnectorError('Enter the login code Telegram sent.', field='code')
    result = telegram_connector.sign_in_with_code(
        secret_box.decrypt(account.encrypted_secret), account.phone_number, account.pending_code_hash, code,
    )
    return _finish_telegram_login(account, result)


def submit_telegram_password(account, password):
    _require(account, TelegramAccount.TYPE_USER, {ChannelAccountStatus.PENDING_PASSWORD})
    if not password:
        raise ConnectorError('Enter the account\'s two-step verification password.', field='password')
    result = telegram_connector.sign_in_with_password(secret_box.decrypt(account.encrypted_secret), password)
    return _finish_telegram_login(account, result)


def _finish_telegram_login(account, result):
    account.encrypted_secret = secret_box.encrypt(result.session_string)
    if result.identity is None:
        account.status = ChannelAccountStatus.PENDING_PASSWORD
        account.save(update_fields=['encrypted_secret', 'status', 'updated_at'])
        return account
    company = account.communication_account.company
    existing = _telegram_duplicate(company, result.identity.telegram_id, exclude_pk=account.pk)
    if existing:
        # The same Telegram user is already connected: drop this second login (and end the
        # session it just created at Telegram) instead of keeping two copies.
        _end_telegram_session(result.session_string)
        account.communication_account.delete()
        raise DuplicateAccountError(
            f'This Telegram account is already connected as "{existing.communication_account.name}".', existing,
        )
    _set_telegram_identity(account, result.identity)
    account.status = ChannelAccountStatus.CONNECTED
    account.pending_code_hash = ''
    account.last_error = ''
    account.last_verified_at = timezone.now()
    account.save()
    communication = account.communication_account
    communication.external_account_id = f'telegram-user:{account.telegram_id}'
    communication.save(update_fields=['external_account_id', 'updated_at'])
    if account.username:
        AccountEndpoint.objects.get_or_create(
            communication_account=communication, endpoint_type=AccountEndpoint.TYPE_HANDLE,
            value=f'@{account.username}', defaults={'is_primary': False, 'metadata': {'source': 'telegram_login'}},
        )
    return account


def _end_telegram_session(session_string):
    try:
        telegram_connector.log_out(session_string)
    except ConnectorError as exc:
        logger.warning('Telegram log-out of a duplicate login failed: %s', exc.detail)


# ── Email ────────────────────────────────────────────────────────────────────

def _email_duplicate(company, address, exclude_pk=None):
    queryset = EmailAccount.objects.filter(
        communication_account__company=company, email_address__iexact=address,
    ).select_related('communication_account')
    if exclude_pk:
        queryset = queryset.exclude(pk=exclude_pk)
    return queryset.first()


def connect_imap(*, company, user, name, email_address, username, password, imap, smtp):
    email_address = (email_address or '').strip()
    existing = _email_duplicate(company, email_address)
    if existing:
        raise DuplicateAccountError(f'{email_address} is already connected as "{existing.communication_account.name}".', existing)
    secret = secret_box.encrypt(password)
    email_connector.verify_imap_smtp(imap, smtp, username or email_address, password)
    with transaction.atomic():
        communication, _ = bind_communication_account(
            company=company, owner=user, channel='imap', provider_key='imap_smtp',
            name=name or email_address, external_account_id=f'imap:{email_address.lower()}',
            endpoint_type=AccountEndpoint.TYPE_EMAIL, endpoint_value=email_address,
        )
        return EmailAccount.objects.create(
            communication_account=communication, auth_type=EmailAccount.AUTH_IMAP,
            email_address=email_address, display_name=name or '',
            imap_host=imap.host, imap_port=imap.port, imap_security=imap.security,
            smtp_host=smtp.host, smtp_port=smtp.port, smtp_security=smtp.security,
            username=username or email_address, status=ChannelAccountStatus.CONNECTED,
            last_verified_at=timezone.now(), encrypted_secret=secret, created_by=user,
        )


def connect_oauth_mailbox(*, company, user, provider, name, code, redirect_uri):
    secret_box.encrypt('check')
    tokens = provider.exchange_code(code, redirect_uri)
    identity = provider.identity(tokens.access_token)
    existing = _email_duplicate(company, identity.email_address)
    if existing and existing.auth_type == provider.auth_type:
        return _renew_oauth_mailbox(existing, tokens)
    if existing:
        raise DuplicateAccountError(f'{identity.email_address} is already connected as "{existing.communication_account.name}".', existing)
    with transaction.atomic():
        communication, _ = bind_communication_account(
            company=company, owner=user, channel=provider.channel, provider_key=provider.provider_key,
            name=name or identity.email_address, external_account_id=f'{provider.key}:{identity.email_address.lower()}',
            endpoint_type=AccountEndpoint.TYPE_EMAIL, endpoint_value=identity.email_address,
        )
        return EmailAccount.objects.create(
            communication_account=communication, auth_type=provider.auth_type,
            email_address=identity.email_address, display_name=identity.display_name,
            status=ChannelAccountStatus.CONNECTED, last_verified_at=timezone.now(),
            token_expires_at=tokens.expires_at, encrypted_secret=secret_box.encrypt(tokens.refresh_token),
            encrypted_access_token=secret_box.encrypt(tokens.access_token), created_by=user,
        )


def _renew_oauth_mailbox(account, tokens):
    """Signing in again to an already connected mailbox renews its tokens (e.g. after the
    sign-in expired or was revoked) and keeps its synced mail."""
    graph_mail.store_tokens(account, tokens)
    account.status = ChannelAccountStatus.CONNECTED
    account.last_error = ''
    account.sync_error = ''
    account.last_verified_at = timezone.now()
    account.save(update_fields=[
        'encrypted_secret', 'encrypted_access_token', 'token_expires_at', 'status', 'last_error',
        'sync_error', 'last_verified_at', 'updated_at',
    ])
    return account


# ── Shared ───────────────────────────────────────────────────────────────────

def _require(account, connection_type, statuses):
    if account.connection_type != connection_type or account.status not in statuses:
        raise ConnectorError('This account is not waiting for that step.', code='wrong_step')


def test_account(account):
    """Re-check the stored credentials. Returns (ok, detail); the result is saved on the account."""
    try:
        if isinstance(account, TelegramAccount):
            if account.status in (ChannelAccountStatus.PENDING_CODE, ChannelAccountStatus.PENDING_PASSWORD):
                raise ConnectorError('Finish the Telegram login first.', code='wrong_step')
            if account.connection_type == TelegramAccount.TYPE_USER and listener_is_running(account):
                # The listener holds this login; a second connection on it could knock the
                # listener's off (AUTH_KEY_DUPLICATED), so report what the listener sees.
                account.last_verified_at = timezone.now()
                account.save(update_fields=['last_verified_at', 'updated_at'])
                if account.listener_error:
                    return False, f'Connected, but the listener reports: {account.listener_error}'
                return True, f'Connected; the listener is {account.get_sync_state_display().lower()}.'
            secret = secret_box.decrypt(account.encrypted_secret)
            identity = (
                telegram_connector.verify_bot_token(secret) if account.connection_type == TelegramAccount.TYPE_BOT
                else telegram_connector.check_session(secret)
            )
            _set_telegram_identity(account, identity)
        elif account.auth_type == EmailAccount.AUTH_IMAP:
            email_connector.verify_imap_smtp(
                email_connector.MailServer(account.imap_host, account.imap_port, account.imap_security),
                email_connector.MailServer(account.smtp_host, account.smtp_port, account.smtp_security),
                account.username, secret_box.decrypt(account.encrypted_secret),
            )
        elif account.auth_type == EmailAccount.AUTH_MICROSOFT:
            # Same token path as the inbox sync (graph_mail stores rotated tokens itself).
            graph_mail.GraphMailbox(account.pk).me()
        else:
            provider = email_connector.OAUTH_BY_AUTH_TYPE[account.auth_type]
            tokens = provider.refresh(secret_box.decrypt(account.encrypted_secret))
            provider.identity(tokens.access_token)
            graph_mail.store_tokens(account, tokens)
    except (ConnectorError, secret_box.SecretBoxError) as exc:
        detail = getattr(exc, 'detail', None) or str(exc)
        if getattr(exc, 'code', '') != 'wrong_step':
            account.status = ChannelAccountStatus.ERROR
            account.last_error = detail
            _save_checked(account)
        return False, detail
    account.status = ChannelAccountStatus.CONNECTED
    account.last_error = ''
    account.last_verified_at = timezone.now()
    _save_checked(account)
    return True, 'Connection is working.'


def _save_checked(account):
    """Save what a check changed without overwriting fields the background sync or listener
    may have written meanwhile (delta links, sync state, rotated tokens)."""
    fields = ['status', 'last_error', 'last_verified_at', 'updated_at']
    if isinstance(account, TelegramAccount):
        fields += ['telegram_id', 'username', 'display_name', 'phone_number']
    elif account.auth_type == EmailAccount.AUTH_GMAIL:
        fields += ['encrypted_secret', 'encrypted_access_token', 'token_expires_at']
    account.save(update_fields=fields)


def remove_account(account):
    """Delete the account; returns a warning when the provider-side sign-out could not be done."""
    warning = ''
    try:
        secret = secret_box.decrypt(account.encrypted_secret)
    except secret_box.SecretBoxError as exc:
        secret, warning = '', f'{exc} The account was removed here, but its login was not signed out at the provider.'
    if secret:
        try:
            if isinstance(account, TelegramAccount) and account.connection_type == TelegramAccount.TYPE_USER:
                telegram_connector.log_out(secret)
            elif isinstance(account, EmailAccount) and account.auth_type in email_connector.OAUTH_BY_AUTH_TYPE:
                email_connector.OAUTH_BY_AUTH_TYPE[account.auth_type].revoke(secret)
        except (ConnectorError, OSError) as exc:
            warning = (
                f'Removed from ChatLens, but signing out at the provider failed ({getattr(exc, "detail", exc)}). '
                'You can end the session from the account\'s own security settings.'
            )
        except Exception as exc:  # noqa: BLE001 - provider SDK/HTTP failures must not block removal
            logger.exception('Provider sign-out failed while removing channel account %s', account.pk)
            warning = f'Removed from ChatLens, but signing out at the provider failed ({exc.__class__.__name__}).'
    account.communication_account.delete()
    return warning
