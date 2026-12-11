"""The Telegram listener: one Telethon connection per connected personal account.

The listener is the only place a personal account's login is used while it runs. The web
app queues replies in the database and reads the listener's state from the account row;
it never opens a second connection on the same login.

Per account:
  1. connect; a revoked login marks the account as needing reconnection and stops;
  2. catch up: every private chat and group (broadcast channels skipped) gets the
     messages newer than the newest one stored, going back at most HISTORY_DAYS — on
     first connect that is the initial import, after a restart it fills the gap;
  3. live: new, edited and deleted messages, and replies queued in ChatLens.
"""
import asyncio
import logging
from datetime import timedelta

from asgiref.sync import sync_to_async
from django.db import close_old_connections
from django.utils import timezone

from apps.channel_accounts.connectors import telegram as telegram_connector
from apps.channel_accounts.models import TelegramSyncState
from apps.channel_accounts.telegram_listener import convert, store

logger = logging.getLogger('chatlens.telegram_listener')

HISTORY_DAYS = 7
RECONCILE_SECONDS = 15
SEND_POLL_SECONDS = 2
SEND_SPACING_SECONDS = 1
RESTART_BASE_SECONDS = 60
RESTART_MAX_SECONDS = 15 * 60
SESSION_ENDED = (
    'The Telegram login has ended (logged out from another device or revoked). '
    'Remove the account and connect it again.'
)


def db(fn):
    """Run a store function off the event loop. The service runs for weeks, so stale
    database connections are dropped before each call, as Django does per request."""
    def call(*args, **kwargs):
        close_old_connections()
        return fn(*args, **kwargs)
    return sync_to_async(call, thread_sensitive=True)


class SessionEnded(Exception):
    pass


class AccountListener:
    def __init__(self, account: store.ListenerAccount, client_factory=None):
        self.account = account
        self.client_factory = client_factory or telegram_connector._client
        self.client = None
        self.connected = False
        self.went_live = False

    @property
    def id(self):
        return self.account.id

    async def run(self):
        from telethon import events

        self.client = self.client_factory(self.account.session_string)
        self.client.flood_sleep_threshold = 120
        await self.client.connect()
        try:
            if not await self.client.is_user_authorized():
                raise SessionEnded(SESSION_ENDED)
            self.connected = True
            self.client.add_event_handler(self.on_new_message, events.NewMessage())
            self.client.add_event_handler(self.on_edited_message, events.MessageEdited())
            self.client.add_event_handler(self.on_deleted_messages, events.MessageDeleted())
            first = not self.account.history_imported
            await db(store.set_sync_state)(self.id, TelegramSyncState.IMPORTING if first else TelegramSyncState.LIVE)
            await self.catch_up()
            await db(store.finish_history_import)(self.id)
            await db(store.set_sync_state)(self.id, TelegramSyncState.LIVE)
            self.went_live = True
            logger.info('Telegram account %s is live', self.id)
            while self.client.is_connected():
                await self.send_pending_replies()
                await asyncio.sleep(SEND_POLL_SECONDS)
            raise ConnectionError('The connection to Telegram closed.')
        finally:
            self.connected = False
            await self.client.disconnect()

    # ── catch-up / first import ──────────────────────────────────────────────
    async def catch_up(self):
        from telethon import errors

        newest = await db(store.latest_message_ids)(self.id)
        cutoff = timezone.now() - timedelta(days=HISTORY_DAYS)
        imported = 0
        async for dialog in self.client.iter_dialogs():
            info = convert.chat_info(dialog.entity)
            top = dialog.message
            if info is None or top is None:
                continue
            known_newest = newest.get(info.peer_id)
            if known_newest is not None and top.id <= known_newest:
                await db(store.upsert_chat)(self.id, info, unread_count=dialog.unread_count)
                continue
            if known_newest is None and top.date < cutoff:
                continue
            while True:
                try:
                    imported += await self._import_chat(dialog.entity, info, known_newest or 0, cutoff)
                    break
                except errors.FloodWaitError as exc:
                    note = f'Importing: Telegram asked to wait {exc.seconds} s before continuing.'
                    logger.warning('Account %s: %s', self.id, note)
                    await db(store.set_sync_state)(self.id, TelegramSyncState.IMPORTING, note)
                    await asyncio.sleep(exc.seconds + 1)
            await db(store.upsert_chat)(self.id, info, unread_count=dialog.unread_count)
        logger.info('Telegram account %s caught up: %s messages stored', self.id, imported)

    async def _import_chat(self, entity, info, min_id, cutoff):
        count = 0
        async for message in self.client.iter_messages(entity, min_id=min_id):
            if message.date < cutoff:
                break
            if not convert.is_content(message):
                continue
            if await db(store.store_message)(self.id, info, convert.message_info(message), live=False):
                count += 1
        return count

    # ── live updates ─────────────────────────────────────────────────────────
    async def on_new_message(self, event):
        await self._store_event(event, live=True)

    async def on_edited_message(self, event):
        await self._store_event(event, live=False)

    async def _store_event(self, event, *, live):
        try:
            message = event.message
            if not convert.is_content(message):
                return
            info = convert.chat_info(await event.get_chat())
            if info is None:
                return
            sender = await message.get_sender()
            await db(store.store_message)(self.id, info, convert.message_info(message, sender), live=live)
        except Exception:  # noqa: BLE001 - one bad update must not stop the listener; it is logged loudly
            logger.exception('Account %s: could not store Telegram message %s', self.id, getattr(event.message, 'id', '?'))
            await db(store.set_sync_state)(
                self.id, TelegramSyncState.LIVE,
                f'A message could not be saved at {timezone.now():%Y-%m-%d %H:%M} UTC; see telegram-listener log.',
            )

    async def on_deleted_messages(self, event):
        try:
            await db(store.mark_deleted)(self.id, event.deleted_ids, peer_id=event.chat_id)
        except Exception:  # noqa: BLE001
            logger.exception('Account %s: could not mark deleted messages %s', self.id, event.deleted_ids)

    # ── replies typed in ChatLens ────────────────────────────────────────────
    async def send_pending_replies(self):
        for reply in await db(store.claim_pending_replies)(self.id):
            error = await self._send(reply)
            if error:
                logger.warning('Account %s: reply %s failed: %s', self.id, reply.id, error)
                await db(store.mark_reply_failed)(reply.id, error)
            await asyncio.sleep(SEND_SPACING_SECONDS)

    async def _send(self, reply):
        from telethon import errors

        try:
            peer = convert.input_peer(reply.peer_id, reply.access_hash)
            if peer is None:
                peer = await self.client.get_input_entity(reply.peer_id)
            sent = await self.client.send_message(peer, reply.text)
        except errors.FloodWaitError as exc:
            return f'Telegram is limiting how fast this account can send; try again in {exc.seconds} seconds.'
        except errors.RPCError as exc:
            return f'Telegram refused the message: {exc.__class__.__name__} ({exc.message or exc}).'
        except ValueError as exc:
            return f'Telegram could not find this chat: {exc}'
        await db(store.mark_reply_sent)(reply.id, sent.id, sent.date)
        return ''


class Supervisor:
    """Keeps one AccountListener running per connected personal account."""

    def __init__(self, listener_factory=AccountListener):
        self.listener_factory = listener_factory
        self.running = {}  # account id -> (listener, task)
        self.failures = {}  # account id -> (consecutive failures, retry not before)

    async def reconcile(self):
        accounts = {account.id: account for account in await db(store.listener_accounts)()}
        for account_id in list(self.running):
            if account_id not in accounts:
                listener, task = self.running.pop(account_id)
                task.cancel()
                logger.info('Telegram account %s removed or disabled; disconnected', account_id)
        now = timezone.now()
        for account_id, account in accounts.items():
            if account_id in self.running:
                continue
            failures, retry_at = self.failures.get(account_id, (0, None))
            if retry_at and now < retry_at:
                continue
            listener = self.listener_factory(account)
            self.running[account_id] = (listener, asyncio.create_task(self._watch(listener)))
        await db(store.heartbeat)([account_id for account_id, (listener, _) in self.running.items() if listener.connected])

    async def _watch(self, listener):
        try:
            await listener.run()
        except asyncio.CancelledError:
            raise
        except SessionEnded as exc:
            logger.error('Telegram account %s: %s', listener.id, exc)
            await db(store.mark_session_ended)(listener.id, str(exc))
        except Exception as exc:  # noqa: BLE001 - recorded on the account and retried with backoff
            # A connection that got to live and later dropped starts the backoff afresh.
            previous = 0 if listener.went_live else self.failures.get(listener.id, (0, None))[0]
            failures = previous + 1
            delay = min(RESTART_BASE_SECONDS * 2 ** (failures - 1), RESTART_MAX_SECONDS)
            self.failures[listener.id] = (failures, timezone.now() + timedelta(seconds=delay))
            logger.exception('Telegram account %s stopped; retrying in %s s', listener.id, delay)
            await db(store.set_listener_error)(
                listener.id, f'{exc.__class__.__name__}: {exc}. Reconnecting in {delay // 60 or 1} min.',
            )
        else:
            self.failures.pop(listener.id, None)
        finally:
            current = self.running.get(listener.id)
            if current and current[0] is listener:
                self.running.pop(listener.id, None)

    async def run_forever(self, stop_event):
        while not stop_event.is_set():
            try:
                await self.reconcile()
            except Exception:  # noqa: BLE001 - database blips must not kill the service
                logger.exception('Telegram listener reconcile failed')
            try:
                await asyncio.wait_for(stop_event.wait(), RECONCILE_SECONDS)
            except asyncio.TimeoutError:
                pass
        for listener, task in self.running.values():
            task.cancel()
        await asyncio.gather(*(task for _, task in self.running.values()), return_exceptions=True)
