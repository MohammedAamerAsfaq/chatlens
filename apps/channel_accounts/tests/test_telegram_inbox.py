import asyncio
from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from telethon import types

from apps.channel_accounts.models import (
    ChannelAccountStatus, TelegramAccount, TelegramChat, TelegramMessage, TelegramSyncState,
)
from apps.channel_accounts.telegram_listener import convert, store
from apps.channel_accounts.telegram_listener.runner import AccountListener, Supervisor
from apps.tenancy.models import CommunicationAccountAssignment, Company
from apps.tenancy.services import secret_box
from apps.tenancy.services.account_binding import bind_communication_account
from apps.tenancy.testing import create_member

KEY = Fernet.generate_key().decode()
NOW = timezone.now()
SUPERGROUP_PEER = -1001234567890


def user(uid=42, first='Ali', username='ali'):
    return types.User(id=uid, first_name=first, username=username, access_hash=777)


def supergroup(cid=1234567890, title='Dealers', megagroup=True):
    return types.Channel(
        id=cid, title=title, photo=types.ChatPhotoEmpty(), date=NOW, megagroup=megagroup,
        broadcast=not megagroup, access_hash=999,
    )


def tl_message(mid, peer, text='hello', *, minutes_ago=5, out=False, sender_id=42, **fields):
    return types.Message(
        id=mid, peer_id=peer, date=NOW - timedelta(minutes=minutes_ago), message=text, out=out,
        from_id=types.PeerUser(sender_id), **fields,
    )


class TelegramFixtures:
    def make_account(self, company, owner, *, heartbeat=True, status=ChannelAccountStatus.CONNECTED):
        communication, _ = bind_communication_account(
            company=company, owner=owner, channel='telegram', name='Sales Telegram',
        )
        return TelegramAccount.objects.create(
            communication_account=communication, connection_type=TelegramAccount.TYPE_USER, status=status,
            display_name='Sales', telegram_id=1000, encrypted_secret=secret_box.encrypt('session-string'),
            listener_heartbeat_at=timezone.now() if heartbeat else None,
        )

    def setup_company(self):
        self.company = Company.objects.create(name='Telegram Co', slug='telegram-co')
        self.owner = get_user_model().objects.create_user('tg-owner')
        create_member(company=self.company, user=self.owner, role='super_user')
        self.account = self.make_account(self.company, self.owner)
        self.private = store.ChatInfo(42, TelegramChat.TYPE_PRIVATE, 'Ali', 'ali', 777)


def info(mid, *, minutes_ago=5, direction='inbound', text='hello', **fields):
    return store.MessageInfo(
        telegram_message_id=mid, direction=direction, message_time=NOW - timedelta(minutes=minutes_ago), text=text, **fields,
    )


@override_settings(CHANNEL_SECRETS_KEY=KEY)
class ListenerStoreTests(TelegramFixtures, TestCase):
    def setUp(self):
        self.setup_company()

    def test_same_message_twice_is_stored_once_and_an_edit_updates_it(self):
        self.assertTrue(store.store_message(self.account.pk, self.private, info(10)))
        self.assertFalse(store.store_message(self.account.pk, self.private, info(10)))
        edited_at = timezone.now()
        store.store_message(self.account.pk, self.private, info(10, text='hello (edited)', edited_at=edited_at), live=False)

        message = TelegramMessage.objects.get()
        self.assertEqual((message.text, message.edited_at), ('hello (edited)', edited_at))
        chat = TelegramChat.objects.get()
        self.assertEqual((chat.title, chat.access_hash, chat.unread_count, chat.last_message_preview), ('Ali', 777, 1, 'hello'))

    def test_history_import_does_not_count_unread_but_live_inbound_does(self):
        store.store_message(self.account.pk, self.private, info(1, minutes_ago=60), live=False)
        store.store_message(self.account.pk, self.private, info(2, minutes_ago=1, direction='outbound'), live=True)
        store.store_message(self.account.pk, self.private, info(3, minutes_ago=0), live=True)
        chat = TelegramChat.objects.get()
        self.assertEqual(chat.unread_count, 1)
        self.assertEqual(chat.last_message_at, NOW)

    def test_an_older_message_does_not_replace_the_chat_preview(self):
        store.store_message(self.account.pk, self.private, info(5, minutes_ago=1, text='newest'))
        store.store_message(self.account.pk, self.private, info(4, minutes_ago=30, text='older'), live=False)
        self.assertEqual(TelegramChat.objects.get().last_message_preview, 'newest')

    def test_media_without_text_gets_a_readable_preview(self):
        store.store_message(self.account.pk, self.private, info(6, text='', message_type='document', media_file_name='prices.pdf'))
        self.assertEqual(TelegramChat.objects.get().last_message_preview, 'Document: prices.pdf')

    def test_deletions_without_a_chat_only_touch_account_wide_message_ids(self):
        group = store.ChatInfo(SUPERGROUP_PEER, TelegramChat.TYPE_GROUP, 'Dealers')
        store.store_message(self.account.pk, self.private, info(7))
        store.store_message(self.account.pk, group, info(7))
        self.assertEqual(store.mark_deleted(self.account.pk, [7]), 1)
        self.assertTrue(TelegramMessage.objects.get(chat__peer_id=42).is_deleted)
        self.assertFalse(TelegramMessage.objects.get(chat__peer_id=SUPERGROUP_PEER).is_deleted)
        self.assertEqual(store.mark_deleted(self.account.pk, [7], peer_id=SUPERGROUP_PEER), 1)

    def test_a_sent_reply_takes_telegrams_id_and_replaces_a_copy_from_the_update_stream(self):
        chat = store.upsert_chat(self.account.pk, self.private)
        reply = TelegramMessage.objects.create(
            account=self.account, chat=chat, direction='outbound', text='We have stock', message_time=NOW,
            send_status=TelegramMessage.SEND_PENDING,
        )
        self.assertEqual([r.id for r in store.claim_pending_replies(self.account.pk)], [reply.pk])
        # The update for our own message arrived before send_message returned.
        store.store_message(self.account.pk, self.private, info(50, direction='outbound', text='We have stock'))
        store.mark_reply_sent(reply.pk, 50, NOW)

        rows = list(TelegramMessage.objects.all())
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].pk, rows[0].telegram_message_id, rows[0].send_status), (reply.pk, 50, 'sent'))
        self.assertEqual(store.claim_pending_replies(self.account.pk), [])
        # A later copy from the update stream updates the reply instead of duplicating it.
        store.store_message(self.account.pk, self.private, info(50, direction='outbound', text='We have stock'))
        self.assertEqual(TelegramMessage.objects.count(), 1)

    def test_listener_accounts_are_connected_enabled_personal_logins(self):
        other = self.make_account(self.company, self.owner, status=ChannelAccountStatus.ERROR)
        disabled = self.make_account(self.company, self.owner)
        disabled.communication_account.is_active = False
        disabled.communication_account.save()
        broken = self.make_account(self.company, self.owner)
        TelegramAccount.objects.filter(pk=broken.pk).update(encrypted_secret='not-a-token')

        rows = store.listener_accounts()

        self.assertEqual([(row.id, row.session_string) for row in rows], [(self.account.pk, 'session-string')])
        broken.refresh_from_db()
        self.assertEqual(broken.sync_state, TelegramSyncState.ERROR)
        self.assertIn('Cannot read the stored Telegram login', broken.listener_error)
        self.assertNotIn(other.pk, [row.id for row in rows])


class ConvertTests(TestCase):
    def test_broadcast_channels_are_not_synced(self):
        self.assertIsNone(convert.chat_info(supergroup(megagroup=False)))
        self.assertEqual(convert.chat_info(supergroup()).peer_id, SUPERGROUP_PEER)
        self.assertEqual(convert.chat_info(user()).chat_type, 'private')

    def test_message_fields(self):
        doc = types.MessageMediaDocument(document=types.Document(
            id=1, access_hash=1, file_reference=b'', date=NOW, mime_type='application/pdf', size=1, dc_id=1,
            attributes=[types.DocumentAttributeFilename('prices.pdf')],
        ))
        message = tl_message(9, types.PeerUser(42), '', out=True, media=doc, reply_to=types.MessageReplyHeader(reply_to_msg_id=3))
        result = convert.message_info(message, user())
        self.assertEqual(
            (result.direction, result.message_type, result.media_file_name, result.reply_to_message_id, result.sender_name),
            ('outbound', 'document', 'prices.pdf', 3, 'Ali'),
        )

    def test_stored_chats_are_addressed_without_the_entity_cache(self):
        self.assertEqual(convert.input_peer(42, 777), types.InputPeerUser(42, 777))
        self.assertEqual(convert.input_peer(SUPERGROUP_PEER, 999), types.InputPeerChannel(1234567890, 999))
        self.assertEqual(convert.input_peer(-55, None), types.InputPeerChat(55))
        self.assertIsNone(convert.input_peer(42, None))


# ── listener with a fake Telethon client ─────────────────────────────────────

class FakeDialog:
    def __init__(self, entity, messages, unread=0):
        self.entity = entity
        self.message = messages[0] if messages else None
        self.unread_count = unread


class FakeClient:
    def __init__(self, dialogs, history, authorized=True):
        self.dialogs = dialogs
        self.history = history  # entity id -> messages newest first
        self.authorized = authorized
        self.sent = []
        self.handlers = []
        self.connected = True
        self.flood_sleep_threshold = 60

    async def connect(self):
        pass

    async def disconnect(self):
        self.connected = False

    async def is_user_authorized(self):
        return self.authorized

    def is_connected(self):
        # One pass of the live loop, then the connection "drops" and run() ends.
        connected, self.connected = self.connected, False
        return connected

    def add_event_handler(self, handler, event):
        self.handlers.append(handler)

    async def iter_dialogs(self):
        for dialog in self.dialogs:
            yield dialog

    async def iter_messages(self, entity, min_id=0):
        for message in self.history[entity.id]:
            if message.id > min_id:
                yield message

    async def send_message(self, peer, text):
        self.sent.append((peer, text))
        if text == 'fail':
            from telethon import errors
            raise errors.ChatWriteForbiddenError(request=None)
        return types.Message(id=900, peer_id=types.PeerUser(42), date=NOW, message=text, out=True)


@override_settings(CHANNEL_SECRETS_KEY=KEY)
class ListenerRunTests(TelegramFixtures, TransactionTestCase):
    serialized_rollback = True  # keeps the seeded ConnectionProvider rows between tests

    def setUp(self):
        self.setup_company()

    def tearDown(self):
        # The listener's database calls run on asgiref's worker thread; close its connection.
        asyncio.run(sync_to_async(connections.close_all, thread_sensitive=True)())
        super().tearDown()

    def run_listener(self, client, history_imported=False):
        account = store.ListenerAccount(self.account.pk, 'session-string', history_imported)
        listener = AccountListener(account, client_factory=lambda session: client)
        with patch('apps.channel_accounts.telegram_listener.runner.SEND_POLL_SECONDS', 0),                 self.assertRaises(ConnectionError):
            asyncio.run(listener.run())
        return listener

    def test_first_import_takes_seven_days_of_private_chats_and_groups_and_skips_channels(self):
        ali = user()
        group = supergroup()
        channel = supergroup(cid=555, title='News', megagroup=False)
        old_friend = user(uid=77, first='Old')
        history = {
            42: [tl_message(3, types.PeerUser(42), 'newest'), tl_message(2, types.PeerUser(42), 'older', minutes_ago=60),
                 tl_message(1, types.PeerUser(42), 'too old', minutes_ago=60 * 24 * 8)],
            group.id: [tl_message(11, types.PeerChannel(group.id), 'group msg')],
            channel.id: [tl_message(21, types.PeerChannel(channel.id), 'broadcast')],
            77: [tl_message(31, types.PeerUser(77), 'last month', minutes_ago=60 * 24 * 30)],
        }
        dialogs = [FakeDialog(ali, history[42], unread=2), FakeDialog(group, history[group.id]),
                   FakeDialog(channel, history[channel.id]), FakeDialog(old_friend, history[77])]
        client = FakeClient(dialogs, history)
        self.run_listener(client)

        self.assertEqual(
            sorted(TelegramMessage.objects.values_list('chat__title', 'text')),
            [('Ali', 'newest'), ('Ali', 'older'), ('Dealers', 'group msg')],
        )
        self.assertEqual(TelegramChat.objects.get(peer_id=42).unread_count, 2)
        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.history_imported_at)
        self.assertEqual((self.account.sync_state, self.account.listener_error), (TelegramSyncState.LIVE, ''))
        self.assertEqual(len(client.handlers), 3)

    def test_restart_fills_only_the_gap_after_the_newest_stored_message(self):
        store.store_message(self.account.pk, self.private, info(2, minutes_ago=60), live=False)
        history = {42: [tl_message(4, types.PeerUser(42), 'missed while down'), tl_message(2, types.PeerUser(42), 'have it', minutes_ago=60)]}
        self.run_listener(FakeClient([FakeDialog(user(), history[42])], history), history_imported=True)
        self.assertEqual(sorted(TelegramMessage.objects.values_list('telegram_message_id', flat=True)), [2, 4])

    def test_queued_replies_are_sent_and_failures_keep_telegrams_reason(self):
        chat = store.upsert_chat(self.account.pk, self.private)
        failing = TelegramMessage.objects.create(account=self.account, chat=chat, direction='outbound', text='fail', message_time=NOW, send_status='pending')
        ok = TelegramMessage.objects.create(account=self.account, chat=chat, direction='outbound', text='Price is 100', message_time=NOW, send_status='pending')
        client = FakeClient([], {})
        with patch('apps.channel_accounts.telegram_listener.runner.SEND_SPACING_SECONDS', 0):
            self.run_listener(client, history_imported=True)

        self.assertEqual(client.sent[1], (types.InputPeerUser(42, 777), 'Price is 100'))
        failing.refresh_from_db()
        ok.refresh_from_db()
        self.assertEqual(failing.send_status, 'failed')
        self.assertIn('ChatWriteForbiddenError', failing.send_error)
        self.assertEqual((ok.send_status, ok.telegram_message_id), ('sent', 900))

    def test_a_revoked_login_marks_the_account_for_reconnection(self):
        client = FakeClient([], {}, authorized=False)
        account = store.ListenerAccount(self.account.pk, 'session-string', True)
        supervisor = Supervisor(listener_factory=lambda acc: AccountListener(acc, client_factory=lambda s: client))

        async def go():
            await supervisor.reconcile()
            await asyncio.gather(*(task for _, task in list(supervisor.running.values())))
        with patch.object(store, 'listener_accounts', return_value=[account]):
            asyncio.run(go())

        self.account.refresh_from_db()
        self.assertEqual(self.account.status, ChannelAccountStatus.ERROR)
        self.assertIn('login has ended', self.account.last_error)
        self.assertEqual(supervisor.running, {})


# ── API ──────────────────────────────────────────────────────────────────────

@override_settings(CHANNEL_SECRETS_KEY=KEY)
class TelegramInboxApiTests(TelegramFixtures, TestCase):
    def setUp(self):
        self.setup_company()
        for mid, minutes in ((1, 30), (2, 20), (3, 10)):
            store.store_message(self.account.pk, self.private, info(mid, minutes_ago=minutes, text=f'm{mid}'))
        self.chat = TelegramChat.objects.get()
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def test_chats_and_message_paging(self):
        chats = self.client.get('/api/telegram-inbox/chats/').data
        self.assertEqual([(c['title'], c['unread_count'], c['last_message_preview']) for c in chats], [('Ali', 3, 'm3')])

        latest = self.client.get(f'/api/telegram-inbox/chats/{self.chat.pk}/messages/', {'limit': 2}).data
        self.assertEqual([m['text'] for m in latest], ['m2', 'm3'])
        older = self.client.get(f'/api/telegram-inbox/chats/{self.chat.pk}/messages/', {'before': latest[0]['message_time']}).data
        self.assertEqual([m['text'] for m in older], ['m1'])
        newer = self.client.get(f'/api/telegram-inbox/chats/{self.chat.pk}/messages/', {'after': latest[1]['message_time']}).data
        self.assertEqual([m['text'] for m in newer], ['m3'])

        self.client.post(f'/api/telegram-inbox/chats/{self.chat.pk}/mark-read/')
        self.assertEqual(TelegramChat.objects.get().unread_count, 0)

    def test_reply_shows_the_quoted_message(self):
        store.store_message(self.account.pk, self.private, info(4, minutes_ago=1, text='Yes', reply_to_message_id=2))
        latest = self.client.get(f'/api/telegram-inbox/chats/{self.chat.pk}/messages/').data
        self.assertEqual(latest[-1]['reply_to'], {'sender_name': '', 'text': 'm2'})

    def test_send_queues_a_pending_reply(self):
        response = self.client.post(f'/api/telegram-inbox/chats/{self.chat.pk}/send/', {'text': '  We have 20 pcs  '}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual((response.data['text'], response.data['send_status']), ('We have 20 pcs', 'pending'))
        message = TelegramMessage.objects.get(pk=response.data['id'])
        self.assertEqual((message.direction, message.sent_by, message.telegram_message_id), ('outbound', self.owner, None))

        ids = self.client.get(f'/api/telegram-inbox/chats/{self.chat.pk}/messages/', {'ids': str(message.pk)}).data
        self.assertEqual([m['id'] for m in ids], [message.pk])

    def test_send_is_refused_when_the_listener_is_not_running(self):
        TelegramAccount.objects.filter(pk=self.account.pk).update(listener_heartbeat_at=timezone.now() - timedelta(minutes=5))
        response = self.client.post(f'/api/telegram-inbox/chats/{self.chat.pk}/send/', {'text': 'hi'}, format='json')
        self.assertEqual(response.status_code, 409)
        self.assertIn('ChatLensTelegramListener', response.data['detail'])
        self.assertEqual(TelegramMessage.objects.filter(direction='outbound').count(), 0)

    def test_send_validation(self):
        self.assertEqual(self.client.post(f'/api/telegram-inbox/chats/{self.chat.pk}/send/', {'text': '   '}, format='json').status_code, 400)
        self.assertEqual(self.client.post(f'/api/telegram-inbox/chats/{self.chat.pk}/send/', {'text': 'x' * 4097}, format='json').status_code, 400)

    def test_retry_only_failed_replies(self):
        failed = TelegramMessage.objects.create(
            account=self.account, chat=self.chat, direction='outbound', text='hi', message_time=NOW,
            send_status='failed', send_error='ChatWriteForbiddenError',
        )
        response = self.client.post(f'/api/telegram-inbox/messages/{failed.pk}/retry/')
        self.assertEqual((response.status_code, response.data['send_status'], response.data['send_error']), (200, 'pending', ''))
        self.assertEqual(self.client.post(f'/api/telegram-inbox/messages/{failed.pk}/retry/').status_code, 409)

    def test_unassigned_members_see_nothing_and_viewers_cannot_send(self):
        agent = get_user_model().objects.create_user('tg-agent')
        membership = create_member(company=self.company, user=agent, role='user')
        agent_client = APIClient()
        agent_client.force_authenticate(agent)
        self.assertEqual(agent_client.get('/api/telegram-inbox/chats/').data, [])
        self.assertEqual(agent_client.get(f'/api/telegram-inbox/chats/{self.chat.pk}/messages/').status_code, 404)
        self.assertEqual(agent_client.post(f'/api/telegram-inbox/chats/{self.chat.pk}/send/', {'text': 'x'}, format='json').status_code, 404)

        CommunicationAccountAssignment.objects.create(
            company=self.company, communication_account=self.account.communication_account, membership=membership,
        )
        self.assertEqual(len(agent_client.get('/api/telegram-inbox/chats/').data), 1)

        viewer = get_user_model().objects.create_user('tg-viewer')
        create_member(company=self.company, user=viewer, role='viewer')
        viewer_client = APIClient()
        viewer_client.force_authenticate(viewer)
        self.assertEqual(viewer_client.post(f'/api/telegram-inbox/chats/{self.chat.pk}/send/', {'text': 'x'}, format='json').status_code, 403)

    def test_account_test_reports_the_listener_instead_of_opening_a_second_connection(self):
        with patch('apps.channel_accounts.services.telegram_connector.check_session') as check:
            response = self.client.post(f'/api/telegram-accounts/{self.account.pk}/test/')
        check.assert_not_called()
        self.assertTrue(response.data['ok'])
        self.assertIn('listener', response.data['detail'])
        self.assertTrue(response.data['account']['listener_running'])
