"""Microsoft Graph mail access for a connected Microsoft 365 mailbox.

Every request asks for immutable ids (`Prefer: IdType="ImmutableId"`): a message keeps its id
when it moves between folders, and a draft keeps it once sent and filed in Sent Items, which
is how a reply sent from ChatLens is matched exactly to its Sent Items copy.

Bodies are read as plain text (`outlook.body-content-type="text"`), so ChatLens never renders
email HTML.
"""
import html
import re
import time
from datetime import timedelta

import requests
from django.db import transaction
from django.utils import timezone

from apps.channel_accounts.connectors.email import OAUTH_PROVIDERS, TIMEOUT, _json
from apps.channel_accounts.connectors.errors import ConnectorError
from apps.tenancy.services import secret_box

GRAPH = 'https://graph.microsoft.com/v1.0'
TOKEN_MARGIN = timedelta(minutes=2)
MAX_RETRY_AFTER_SECONDS = 60
THROTTLE_ATTEMPTS = 3
PAGE_SIZE = 50
MESSAGE_FIELDS = ','.join((
    'subject', 'from', 'toRecipients', 'ccRecipients', 'body', 'bodyPreview', 'conversationId',
    'internetMessageId', 'receivedDateTime', 'sentDateTime', 'isRead', 'hasAttachments', 'isDraft',
))
PREFER_TEXT = 'IdType="ImmutableId", outlook.body-content-type="text"'
PREFER_HTML = 'IdType="ImmutableId", outlook.body-content-type="html"'


class GraphError(ConnectorError):
    def __init__(self, detail, *, status_code=None, code='graph_error'):
        super().__init__(detail, code=code)
        self.status_code = status_code


class DeltaExpired(GraphError):
    """Graph no longer accepts a stored delta link (HTTP 410); the folder must be re-read."""


def provider():
    return OAUTH_PROVIDERS['microsoft']


def store_tokens(account, tokens):
    """Keep the (possibly rotated) refresh token and the current access token, both encrypted."""
    account.encrypted_secret = secret_box.encrypt(tokens.refresh_token)
    account.encrypted_access_token = secret_box.encrypt(tokens.access_token)
    account.token_expires_at = tokens.expires_at


def access_token(account_id, *, force_refresh=False):
    """A valid access token for the mailbox, refreshing (under a row lock) only when needed.

    Raises ConnectorError; code 'reauth_required' means the sign-in expired or was revoked.
    """
    from apps.channel_accounts.models import EmailAccount
    with transaction.atomic():
        account = EmailAccount.objects.select_for_update().get(pk=account_id)
        if account.auth_type != EmailAccount.AUTH_MICROSOFT:
            raise ConnectorError('This mailbox is not a Microsoft 365 mailbox.')
        fresh = account.token_expires_at and account.token_expires_at > timezone.now() + TOKEN_MARGIN
        if account.encrypted_access_token and fresh and not force_refresh:
            return secret_box.decrypt(account.encrypted_access_token)
        tokens = provider().refresh(secret_box.decrypt(account.encrypted_secret))
        store_tokens(account, tokens)
        account.save(update_fields=['encrypted_secret', 'encrypted_access_token', 'token_expires_at', 'updated_at'])
        return tokens.access_token


def _graph_message(payload, status_code):
    error = (payload or {}).get('error') or {}
    if isinstance(error, dict) and error.get('message'):
        return f"{error['message']} ({error.get('code') or status_code})"
    return f'HTTP {status_code}'


class GraphMailbox:
    def __init__(self, account_id, *, sleep=time.sleep):
        self.account_id = account_id
        self._token = None
        self._sleep = sleep

    def _request(self, method, url, *, params=None, json=None, prefer=PREFER_TEXT, extra_prefer=''):
        refreshed = False
        for attempt in range(THROTTLE_ATTEMPTS):
            if self._token is None:
                self._token = access_token(self.account_id)
            headers = {
                'Authorization': f'Bearer {self._token}',
                'Prefer': f'{prefer}, {extra_prefer}' if extra_prefer else prefer,
            }
            try:
                response = requests.request(method, url, params=params, json=json, headers=headers, timeout=TIMEOUT)
            except requests.RequestException as exc:
                raise GraphError(f'Could not reach Microsoft Graph ({exc.__class__.__name__}).') from exc
            if response.status_code == 401 and not refreshed:
                # The cached token was revoked or rejected early; get a new one once.
                self._token = access_token(self.account_id, force_refresh=True)
                refreshed = True
                continue
            if response.status_code in (429, 503, 504) and attempt < THROTTLE_ATTEMPTS - 1:
                try:
                    wait = int(response.headers.get('Retry-After') or 5)
                except ValueError:
                    wait = 5
                self._sleep(min(max(wait, 1), MAX_RETRY_AFTER_SECONDS))
                continue
            payload = _json(response) if response.content else None
            if response.status_code == 410:
                raise DeltaExpired('Microsoft Graph expired the sync position.', status_code=410)
            if not response.ok:
                raise GraphError(
                    f'Microsoft Graph refused the request: {_graph_message(payload, response.status_code)}.',
                    status_code=response.status_code,
                )
            return payload
        raise GraphError('Microsoft Graph kept throttling the request; it will be tried again on the next sync.')

    # ── reading ──────────────────────────────────────────────────────────────

    def me(self):
        return self._request('GET', f'{GRAPH}/me', params={'$select': 'mail,userPrincipalName,displayName'})

    def delta(self, folder, delta_link=None, since=None):
        """All changes in `folder` since `delta_link` (or, without one, every message received
        since `since`). Returns (items, new_delta_link); removed items carry '@removed'.

        After the first round, Graph sends a changed message with only its id and the changed
        fields (e.g. just isRead); see sync._complete_item."""
        if delta_link:
            url, params = delta_link, None
        else:
            url = f'{GRAPH}/me/mailFolders/{folder}/messages/delta'
            params = {'$select': MESSAGE_FIELDS}
            if since:
                params['$filter'] = f"receivedDateTime ge {since.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        items = []
        while True:
            payload = self._request('GET', url, params=params, extra_prefer=f'odata.maxpagesize={PAGE_SIZE}') or {}
            items.extend(payload.get('value') or [])
            if payload.get('@odata.nextLink'):
                url, params = payload['@odata.nextLink'], None
                continue
            if payload.get('@odata.deltaLink'):
                return items, payload['@odata.deltaLink']
            raise GraphError('Microsoft Graph ended a sync page without a next or delta link.')

    def message(self, message_id):
        """The full message (same fields as the first sync), or None when it no longer exists."""
        try:
            return self._request('GET', f'{GRAPH}/me/messages/{message_id}', params={'$select': MESSAGE_FIELDS})
        except GraphError as exc:
            if exc.status_code == 404:
                return None
            raise

    def attachments(self, message_id):
        payload = self._request(
            'GET', f'{GRAPH}/me/messages/{message_id}/attachments',
            params={'$select': 'name,size,contentType,isInline'},
        ) or {}
        return [
            {'name': row.get('name') or 'Attachment', 'size': row.get('size') or 0, 'content_type': row.get('contentType') or ''}
            for row in payload.get('value') or [] if not row.get('isInline')
        ]

    # ── replying ─────────────────────────────────────────────────────────────

    def send_reply(self, message_id, text, *, reply_all=False):
        """Reply (or reply all) to `message_id` with plain `text` above Outlook's quoted original.

        Returns the draft's immutable id, which the message keeps in Sent Items.
        """
        action = 'createReplyAll' if reply_all else 'createReply'
        draft = self._request('POST', f'{GRAPH}/me/messages/{message_id}/{action}', json={}, prefer=PREFER_HTML) or {}
        draft_id = draft.get('id')
        if not draft_id:
            raise GraphError('Microsoft Graph did not return the reply draft.')
        try:
            quoted = ((draft.get('body') or {}).get('content') or '')
            self._request('PATCH', f'{GRAPH}/me/messages/{draft_id}', json={
                'body': {'contentType': 'HTML', 'content': _reply_html(text, quoted)},
            }, prefer=PREFER_HTML)
            self._request('POST', f'{GRAPH}/me/messages/{draft_id}/send', json={})
        except ConnectorError as exc:
            try:
                self._request('DELETE', f'{GRAPH}/me/messages/{draft_id}')
            except ConnectorError:
                exc.detail += ' An unsent reply draft may be left in Outlook Drafts.'
            raise
        return draft_id


_BODY_TAG = re.compile(r'<body[^>]*>', re.IGNORECASE)


def _reply_html(text, quoted_html):
    lines = html.escape(text).replace('\r\n', '\n').replace('\n', '<br>')
    reply = f'<div style="font-family:Calibri,Arial,sans-serif;font-size:11pt">{lines}</div><br>'
    match = _BODY_TAG.search(quoted_html)
    if not match:
        return reply + quoted_html
    return quoted_html[:match.end()] + reply + quoted_html[match.end():]
