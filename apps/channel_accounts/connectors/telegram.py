"""Telegram connections: Bot API tokens and personal-account (MTProto) logins.

Personal logins use Telethon with a StringSession that is kept (encrypted) between the
"send code", "enter code" and "enter 2FA password" steps. Each step opens its own client
on a fresh event loop (`asyncio.run`), so it is safe from any Django request thread.
"""
import asyncio
from dataclasses import dataclass

import requests
from django.conf import settings

from apps.channel_accounts.connectors.errors import ConnectorError, NotConfiguredError

BOT_API = 'https://api.telegram.org'
TIMEOUT = 15


@dataclass
class TelegramIdentity:
    telegram_id: int
    username: str
    display_name: str
    phone_number: str = ''


# ── Bot API ──────────────────────────────────────────────────────────────────

def verify_bot_token(token):
    token = (token or '').strip()
    if not token or ':' not in token:
        raise ConnectorError('Enter the bot token from @BotFather (it looks like 123456:ABC...).', field='bot_token')
    try:
        response = requests.get(f'{BOT_API}/bot{token}/getMe', timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise ConnectorError(f'Could not reach Telegram: {exc.__class__.__name__}.') from exc
    data = _json(response)
    if response.status_code == 401 or (data and data.get('error_code') == 401):
        raise ConnectorError('Telegram rejected this bot token.', field='bot_token')
    if not response.ok or not data or not data.get('ok'):
        raise ConnectorError(f'Telegram returned an error: {(data or {}).get("description") or response.status_code}.')
    bot = data['result']
    return TelegramIdentity(
        telegram_id=bot['id'], username=bot.get('username', ''),
        display_name=bot.get('first_name') or bot.get('username', ''),
    )


def _json(response):
    try:
        return response.json()
    except ValueError:
        return None


# ── Personal account (MTProto) ───────────────────────────────────────────────

def personal_login_configured():
    return bool(settings.TELEGRAM_API_ID and settings.TELEGRAM_API_HASH)


def _client(session_string=''):
    if not personal_login_configured():
        raise NotConfiguredError('Personal Telegram login is not set up on this server (TELEGRAM_API_ID / TELEGRAM_API_HASH).')
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    try:
        api_id = int(settings.TELEGRAM_API_ID)
    except (TypeError, ValueError) as exc:
        raise NotConfiguredError('TELEGRAM_API_ID must be a number.') from exc
    return TelegramClient(StringSession(session_string or None), api_id, settings.TELEGRAM_API_HASH)


def _identity(me):
    name = ' '.join(part for part in (me.first_name, me.last_name) if part)
    return TelegramIdentity(
        telegram_id=me.id, username=me.username or '', display_name=name or me.username or '',
        phone_number=f'+{me.phone}' if me.phone else '',
    )


def _run(coroutine_factory):
    from telethon import errors
    try:
        return asyncio.run(coroutine_factory())
    except ConnectorError:
        raise
    except errors.PhoneNumberInvalidError as exc:
        raise ConnectorError('Telegram says this phone number is not valid.', field='phone_number') from exc
    except errors.PhoneNumberBannedError as exc:
        raise ConnectorError('This phone number is banned by Telegram.', field='phone_number') from exc
    except errors.FloodWaitError as exc:
        raise ConnectorError(f'Telegram is rate-limiting logins; try again in {exc.seconds} seconds.') from exc
    except errors.PhoneCodeInvalidError as exc:
        raise ConnectorError('That login code is not correct.', field='code') from exc
    except errors.PhoneCodeExpiredError as exc:
        raise ConnectorError('That login code has expired. Request a new code.', field='code', code='code_expired') from exc
    except errors.PasswordHashInvalidError as exc:
        raise ConnectorError('That 2FA password is not correct.', field='password') from exc
    except errors.RPCError as exc:
        raise ConnectorError(f'Telegram returned an error: {exc.__class__.__name__}.') from exc
    except (OSError, ConnectionError, asyncio.TimeoutError) as exc:
        raise ConnectorError(f'Could not reach Telegram: {exc.__class__.__name__}.') from exc


def send_login_code(phone_number):
    """Return (session_string, phone_code_hash)."""
    async def go():
        client = _client()
        await client.connect()
        try:
            sent = await client.send_code_request(phone_number)
            return client.session.save(), sent.phone_code_hash
        finally:
            await client.disconnect()
    return _run(go)


@dataclass
class SignInResult:
    session_string: str
    identity: TelegramIdentity | None  # None means a 2FA password is still needed


def sign_in_with_code(session_string, phone_number, phone_code_hash, code):
    from telethon import errors

    async def go():
        client = _client(session_string)
        await client.connect()
        try:
            try:
                await client.sign_in(phone=phone_number, code=str(code).strip(), phone_code_hash=phone_code_hash)
            except errors.SessionPasswordNeededError:
                return SignInResult(client.session.save(), None)
            return SignInResult(client.session.save(), _identity(await client.get_me()))
        finally:
            await client.disconnect()
    return _run(go)


def sign_in_with_password(session_string, password):
    async def go():
        client = _client(session_string)
        await client.connect()
        try:
            await client.sign_in(password=password)
            return SignInResult(client.session.save(), _identity(await client.get_me()))
        finally:
            await client.disconnect()
    return _run(go)


def check_session(session_string):
    async def go():
        client = _client(session_string)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise ConnectorError('The Telegram login has ended (logged out or revoked). Remove and reconnect the account.', code='session_ended')
            return _identity(await client.get_me())
        finally:
            await client.disconnect()
    return _run(go)


def log_out(session_string):
    async def go():
        client = _client(session_string)
        await client.connect()
        try:
            if await client.is_user_authorized():
                await client.log_out()
        finally:
            await client.disconnect()
    return _run(go)
