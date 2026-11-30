"""Encryption for stored channel credentials.

Mailbox passwords, OAuth refresh tokens, Telegram sessions and bot tokens each give full
access to an account, so they are never stored in plaintext. Without CHANNEL_SECRETS_KEY
nothing can be stored or read: callers get a SecretBoxError naming the missing setting.
"""
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class SecretBoxError(Exception):
    pass


def _fernet():
    key = getattr(settings, 'CHANNEL_SECRETS_KEY', '')
    if not key:
        raise SecretBoxError(
            'CHANNEL_SECRETS_KEY is not set on the server, so account credentials cannot be stored safely.',
        )
    try:
        return Fernet(key.encode() if isinstance(key, str) else key)
    except (ValueError, TypeError) as exc:
        raise SecretBoxError('CHANNEL_SECRETS_KEY is not a valid Fernet key.') from exc


def is_configured():
    try:
        _fernet()
    except SecretBoxError:
        return False
    return True


def encrypt(value: str) -> str:
    if value is None or value == '':
        return ''
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    if not token:
        return ''
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise SecretBoxError(
            'A stored credential could not be decrypted; CHANNEL_SECRETS_KEY may have changed.',
        ) from exc
