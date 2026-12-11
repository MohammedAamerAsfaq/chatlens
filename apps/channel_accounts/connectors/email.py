"""Email connections: IMAP/SMTP logins and Google / Microsoft 365 OAuth.

Every check reports which side failed (IMAP or SMTP, sign-in or token refresh) so the person
connecting the mailbox can fix the right setting.
"""
import imaplib
import smtplib
import ssl
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.utils import timezone

from apps.channel_accounts.connectors.errors import ConnectorError, NotConfiguredError

TIMEOUT = 20


# ── IMAP / SMTP ──────────────────────────────────────────────────────────────

@dataclass
class MailServer:
    host: str
    port: int
    security: str  # 'ssl' | 'starttls' | 'none'


def _imap_login(server, username, password):
    context = ssl.create_default_context()
    try:
        if server.security == 'ssl':
            client = imaplib.IMAP4_SSL(server.host, server.port, ssl_context=context, timeout=TIMEOUT)
        else:
            client = imaplib.IMAP4(server.host, server.port, timeout=TIMEOUT)
            if server.security == 'starttls':
                client.starttls(ssl_context=context)
        try:
            client.login(username, password)
        finally:
            try:
                client.logout()
            except (imaplib.IMAP4.error, OSError):
                pass
    except imaplib.IMAP4.error as exc:
        raise ConnectorError(f'IMAP sign-in failed: {_text(exc)}', field='password') from exc
    except (OSError, ssl.SSLError) as exc:
        raise ConnectorError(f'Could not reach the IMAP server {server.host}:{server.port} ({_text(exc)}).', field='imap_host') from exc


def _smtp_login(server, username, password):
    context = ssl.create_default_context()
    try:
        if server.security == 'ssl':
            client = smtplib.SMTP_SSL(server.host, server.port, context=context, timeout=TIMEOUT)
        else:
            client = smtplib.SMTP(server.host, server.port, timeout=TIMEOUT)
            client.ehlo()
            if server.security == 'starttls':
                client.starttls(context=context)
                client.ehlo()
        try:
            client.login(username, password)
        finally:
            try:
                client.quit()
            except (smtplib.SMTPException, OSError):
                pass
    except smtplib.SMTPAuthenticationError as exc:
        raise ConnectorError(f'SMTP sign-in failed: {_text(exc)}', field='password') from exc
    except smtplib.SMTPException as exc:
        raise ConnectorError(f'SMTP error: {_text(exc)}', field='smtp_host') from exc
    except (OSError, ssl.SSLError) as exc:
        raise ConnectorError(f'Could not reach the SMTP server {server.host}:{server.port} ({_text(exc)}).', field='smtp_host') from exc


def verify_imap_smtp(imap, smtp, username, password):
    """Sign in to both servers; raises ConnectorError naming the side that failed."""
    _imap_login(imap, username, password)
    _smtp_login(smtp, username, password)


def _text(exc):
    if isinstance(exc, smtplib.SMTPResponseException):
        message = exc.smtp_error.decode(errors='replace') if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error)
        return f'{exc.smtp_code} {message}'.strip()
    parts = [part.decode(errors='replace') if isinstance(part, bytes) else str(part) for part in exc.args]
    return ' '.join(parts).strip() or exc.__class__.__name__


# ── OAuth (Google / Microsoft) ───────────────────────────────────────────────

@dataclass
class OAuthTokens:
    access_token: str
    refresh_token: str
    expires_at: object  # datetime


@dataclass
class MailboxIdentity:
    email_address: str
    display_name: str


class OAuthProvider:
    key = ''
    label = ''

    def configured(self):
        raise NotImplementedError

    def require_configured(self):
        if not self.configured():
            raise NotConfiguredError(f'Sign in with {self.label} is not set up on this server.')

    def _token_request(self, data, *, step):
        try:
            response = requests.post(self.token_url, data=data, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise ConnectorError(f'Could not reach {self.label} ({exc.__class__.__name__}).') from exc
        payload = _json(response)
        if not response.ok or not payload or 'access_token' not in payload:
            reason = (payload or {}).get('error_description') or (payload or {}).get('error') or response.status_code
            # invalid_grant: the refresh token expired or consent was revoked; only a new sign-in helps.
            code = 'reauth_required' if (payload or {}).get('error') == 'invalid_grant' else 'oauth_failed'
            raise ConnectorError(f'{self.label} {step} failed: {reason}.', code=code)
        return payload

    def _tokens(self, payload, previous_refresh=''):
        refresh = payload.get('refresh_token') or previous_refresh
        if not refresh:
            raise ConnectorError(
                f'{self.label} did not return a refresh token, so the mailbox could not stay connected. '
                'Remove ChatLens from the account\'s connected apps and try again.', code='oauth_failed',
            )
        return OAuthTokens(
            access_token=payload['access_token'], refresh_token=refresh,
            expires_at=timezone.now() + timedelta(seconds=int(payload.get('expires_in') or 3600)),
        )

    def exchange_code(self, code, redirect_uri):
        self.require_configured()
        payload = self._token_request({
            'code': code, 'client_id': self.client_id, 'client_secret': self.client_secret,
            'redirect_uri': redirect_uri, 'grant_type': 'authorization_code', **self.extra_token_params,
        }, step='sign-in')
        return self._tokens(payload)

    def refresh(self, refresh_token):
        self.require_configured()
        payload = self._token_request({
            'refresh_token': refresh_token, 'client_id': self.client_id, 'client_secret': self.client_secret,
            'grant_type': 'refresh_token', **self.extra_token_params,
        }, step='token refresh')
        return self._tokens(payload, previous_refresh=refresh_token)

    def _get_json(self, url, access_token):
        try:
            response = requests.get(url, headers={'Authorization': f'Bearer {access_token}'}, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise ConnectorError(f'Could not reach {self.label} ({exc.__class__.__name__}).') from exc
        payload = _json(response)
        if not response.ok or not payload:
            raise ConnectorError(f'{self.label} did not return the mailbox details ({response.status_code}).')
        return payload


class GoogleOAuth(OAuthProvider):
    key = 'gmail'
    label = 'Google'
    auth_type = 'gmail_oauth'
    channel = 'gmail'
    provider_key = 'gmail_api'
    authorize_url = 'https://accounts.google.com/o/oauth2/v2/auth'
    token_url = 'https://oauth2.googleapis.com/token'
    revoke_url = 'https://oauth2.googleapis.com/revoke'
    scope = 'openid email profile https://mail.google.com/'
    extra_token_params = {}

    @property
    def client_id(self):
        return settings.GOOGLE_OAUTH_CLIENT_ID

    @property
    def client_secret(self):
        return settings.GOOGLE_OAUTH_CLIENT_SECRET

    def configured(self):
        return bool(self.client_id and self.client_secret)

    def authorization_url(self, redirect_uri, state):
        self.require_configured()
        return f'{self.authorize_url}?' + urlencode({
            'client_id': self.client_id, 'redirect_uri': redirect_uri, 'response_type': 'code',
            'scope': self.scope, 'access_type': 'offline', 'prompt': 'consent',
            'include_granted_scopes': 'true', 'state': state,
        })

    def identity(self, access_token):
        data = self._get_json('https://openidconnect.googleapis.com/v1/userinfo', access_token)
        if not data.get('email'):
            raise ConnectorError('Google did not share the mailbox address.')
        return MailboxIdentity(email_address=data['email'], display_name=data.get('name', ''))

    def revoke(self, refresh_token):
        requests.post(self.revoke_url, data={'token': refresh_token}, timeout=TIMEOUT)


class MicrosoftOAuth(OAuthProvider):
    key = 'microsoft'
    label = 'Microsoft'
    auth_type = 'microsoft_oauth'
    channel = 'exchange'
    provider_key = 'microsoft_graph'
    scope = 'offline_access openid email User.Read Mail.ReadWrite Mail.Send'

    @property
    def client_id(self):
        return settings.MS_OAUTH_CLIENT_ID

    @property
    def client_secret(self):
        return settings.MS_OAUTH_CLIENT_SECRET

    @property
    def base(self):
        return f'https://login.microsoftonline.com/{settings.MS_OAUTH_TENANT or "common"}/oauth2/v2.0'

    @property
    def token_url(self):
        return f'{self.base}/token'

    @property
    def extra_token_params(self):
        return {'scope': self.scope}

    def configured(self):
        return bool(self.client_id and self.client_secret)

    def authorization_url(self, redirect_uri, state):
        self.require_configured()
        return f'{self.base}/authorize?' + urlencode({
            'client_id': self.client_id, 'redirect_uri': redirect_uri, 'response_type': 'code',
            'response_mode': 'query', 'scope': self.scope, 'prompt': 'select_account', 'state': state,
        })

    def identity(self, access_token):
        data = self._get_json('https://graph.microsoft.com/v1.0/me?$select=mail,userPrincipalName,displayName', access_token)
        address = data.get('mail') or data.get('userPrincipalName')
        if not address:
            raise ConnectorError('Microsoft did not share the mailbox address.')
        return MailboxIdentity(email_address=address, display_name=data.get('displayName', ''))

    def revoke(self, refresh_token):
        # Microsoft has no per-token revoke endpoint; access ends when the app is removed
        # from the account or the refresh token expires.
        return None


OAUTH_PROVIDERS = {provider.key: provider for provider in (GoogleOAuth(), MicrosoftOAuth())}
OAUTH_BY_AUTH_TYPE = {provider.auth_type: provider for provider in OAUTH_PROVIDERS.values()}


def _json(response):
    try:
        return response.json()
    except ValueError:
        return None
