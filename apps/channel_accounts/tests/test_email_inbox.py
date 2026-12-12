from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.channel_accounts.connectors import graph_mail
from apps.channel_accounts.connectors.email import MailboxIdentity, MicrosoftOAuth, OAuthTokens
from apps.channel_accounts.connectors.errors import ConnectorError
from apps.channel_accounts.email_sync import send, store, sync
from apps.channel_accounts.models import ChannelAccountStatus, EmailAccount, EmailMessage, EmailThread, SyncState
from apps.task_management.models import BackgroundTask, BackgroundTaskSchedule
from apps.tenancy.models import CommunicationAccountAssignment, Company
from apps.tenancy.services import secret_box
from apps.tenancy.services.account_binding import bind_communication_account
from apps.tenancy.testing import create_member

KEY = Fernet.generate_key().decode()
NOW = timezone.now().replace(microsecond=0)
OWN = 'sales@contoso.com'


def iso(minutes_ago):
    return (NOW - timedelta(minutes=minutes_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')


def person(address, name=''):
    return {'emailAddress': {'address': address, 'name': name}}


def item(mid, *, conversation='conv-1', sender='buyer@client.com', to=(OWN,), cc=(), minutes_ago=5,
         body='Need 20 pcs', subject='Price request', is_read=False, **fields):
    return {
        'id': mid, 'conversationId': conversation, 'internetMessageId': f'<{mid}@mail>',
        'subject': subject, 'from': person(sender, sender.split('@')[0].title()),
        'toRecipients': [person(a) for a in to], 'ccRecipients': [person(a) for a in cc],
        'body': {'contentType': 'text', 'content': body}, 'bodyPreview': body[:50],
        'receivedDateTime': iso(minutes_ago), 'sentDateTime': iso(minutes_ago),
        'isRead': is_read, 'hasAttachments': False, 'isDraft': False, **fields,
    }


class EmailFixtures:
    def setup_company(self):
        self.company = Company.objects.create(name='Mail Co', slug='mail-co')
        self.owner = get_user_model().objects.create_user('mail-owner')
        create_member(company=self.company, user=self.owner, role='super_user')
        self.account = self.make_account()

    def make_account(self, *, address=OWN, auth_type=EmailAccount.AUTH_MICROSOFT, synced=True):
        communication, _ = bind_communication_account(company=self.company, owner=self.owner, channel='exchange', name='Sales mailbox')
        return EmailAccount.objects.create(
            communication_account=communication, auth_type=auth_type, email_address=address,
            display_name='Sales', status=ChannelAccountStatus.CONNECTED,
            encrypted_secret=secret_box.encrypt('refresh-1'), encrypted_access_token=secret_box.encrypt('access-1'),
            token_expires_at=timezone.now() + timedelta(hours=1),
            last_synced_at=timezone.now() if synced else None,
            history_imported_at=timezone.now() if synced else None,
        )


class FakeMailbox:
    def __init__(self, folders=None, *, attachments=None, error=None, messages=None):
        self.folders = folders or {}
        self.attachment_rows = attachments or []
        self.error = error
        self.messages = messages or {}
        self.calls = []
        self.fetched = []
        self.sent = []

    def message(self, message_id):
        self.fetched.append(message_id)
        return self.messages.get(message_id)

    def delta(self, folder, link=None, since=None):
        self.calls.append((folder, link, since))
        if self.error:
            raise self.error
        items = self.folders.get(folder, [])
        self.folders[folder] = []
        return items, f'delta-{folder}-{len(self.calls)}'

    def attachments(self, message_id):
        return self.attachment_rows

    def send_reply(self, message_id, text, *, reply_all=False):
        if self.error:
            raise self.error
        self.sent.append((message_id, text, reply_all))
        return 'sent-immutable-id'


@override_settings(CHANNEL_SECRETS_KEY=KEY)
class EmailStoreTests(EmailFixtures, TestCase):
    def setUp(self):
        self.setup_company()

    def test_same_item_twice_is_one_message_and_conversations_become_threads(self):
        store.upsert_message(self.account, 'inbox', item('m1'), live=True)
        message, created = store.upsert_message(self.account, 'inbox', item('m1', is_read=True), live=True)
        self.assertFalse(created)
        store.upsert_message(self.account, 'inbox', item('m2', conversation='conv-2', subject='Other'), live=True)

        self.assertEqual(EmailMessage.objects.count(), 2)
        self.assertTrue(EmailMessage.objects.get(provider_message_id='m1').is_read_in_outlook)
        thread = EmailThread.objects.get(conversation_id='conv-1')
        self.assertEqual((thread.subject, thread.unread_count, thread.last_message_preview), ('Price request', 1, 'Need 20 pcs'))
        self.assertEqual(thread.participants, [{'name': 'Buyer', 'address': 'buyer@client.com'}])

    def test_direction_unread_and_drafts(self):
        store.upsert_message(self.account, 'inbox', item('old', minutes_ago=600), live=False)
        store.upsert_message(self.account, 'sentitems', item('out', sender=OWN, to=('buyer@client.com',), minutes_ago=1), live=True)
        self.assertEqual(store.upsert_message(self.account, 'inbox', item('draft', isDraft=True), live=True), (None, False))

        self.assertEqual(EmailMessage.objects.get(provider_message_id='out').direction, 'outbound')
        thread = EmailThread.objects.get()
        self.assertEqual(thread.unread_count, 0)  # history import and own mail are not unread
        self.assertFalse(EmailMessage.objects.filter(provider_message_id='draft').exists())

    def test_removed_items_are_kept_and_marked(self):
        store.upsert_message(self.account, 'inbox', item('m1'), live=True)
        store.upsert_message(self.account, 'inbox', {'id': 'm1', '@removed': {'reason': 'deleted'}}, live=True)
        self.assertTrue(EmailMessage.objects.get().removed_in_outlook)

    def test_an_older_message_does_not_replace_the_thread_preview(self):
        store.upsert_message(self.account, 'inbox', item('new', minutes_ago=1, body='newest'), live=True)
        store.upsert_message(self.account, 'inbox', item('old', minutes_ago=50, body='older'), live=True)
        self.assertEqual(EmailThread.objects.get().last_message_preview, 'newest')


@override_settings(CHANNEL_SECRETS_KEY=KEY)
class EmailSyncTests(EmailFixtures, TestCase):
    def setUp(self):
        self.setup_company()
        EmailAccount.objects.filter(pk=self.account.pk).update(history_imported_at=None, last_synced_at=None)

    def test_first_import_reads_seven_days_of_inbox_and_sent_then_follows_delta_links(self):
        mailbox = FakeMailbox({
            'inbox': [item('m1', hasAttachments=True)],
            'sentitems': [item('s1', sender=OWN, to=('buyer@client.com',), minutes_ago=1)],
        }, attachments=[{'name': 'prices.pdf', 'size': 10, 'content_type': 'application/pdf'}])
        result = sync.sync_account(self.account.pk, mailbox=mailbox, now=NOW)

        self.assertEqual(result['created'], 2)
        self.assertEqual([(c[0], c[1], c[2]) for c in mailbox.calls], [
            ('inbox', None, NOW - timedelta(days=7)), ('sentitems', None, NOW - timedelta(days=7)),
        ])
        account = EmailAccount.objects.get()
        self.assertEqual((account.sync_state, account.history_imported_at, account.last_synced_at), (SyncState.LIVE, NOW, NOW))
        self.assertEqual(account.delta_links, {'inbox': 'delta-inbox-1', 'sentitems': 'delta-sentitems-2'})
        self.assertEqual(EmailMessage.objects.get(provider_message_id='m1').attachments[0]['name'], 'prices.pdf')
        self.assertEqual(EmailThread.objects.get().unread_count, 0)

        mailbox.folders['inbox'] = [item('m2', minutes_ago=0)]
        sync.sync_account(self.account.pk, mailbox=mailbox, now=NOW)
        self.assertEqual(mailbox.calls[2][1], 'delta-inbox-1')
        self.assertEqual(EmailThread.objects.get().unread_count, 1)

    def test_partial_changes_from_delta_are_applied_or_completed(self):
        # After the first round Graph sends changed messages with only id + changed fields.
        EmailAccount.objects.filter(pk=self.account.pk).update(history_imported_at=NOW, last_synced_at=NOW)
        store.upsert_message(self.account, 'inbox', item('known'), live=True)
        store.upsert_message(self.account, 'inbox', item('edited', subject='Old subject'), live=True)
        partial = lambda mid, **fields: {'@odata.type': '#microsoft.graph.message', 'id': mid, **fields}
        mailbox = FakeMailbox({'inbox': [
            partial('known', isRead=True),
            partial('unknown', isRead=True),
            partial('edited', subject='New subject'),
            partial('vanished', isRead=True),
        ]}, messages={
            'unknown': item('unknown', conversation='conv-2', is_read=True),
            'edited': item('edited', subject='New subject'),
        })
        result = sync.sync_account(self.account.pk, mailbox=mailbox, now=NOW)

        self.assertEqual(mailbox.fetched, ['unknown', 'edited', 'vanished'])  # 'known' needed no fetch
        self.assertEqual((result['created'], result['updated'], result['removed']), (1, 2, 1))
        self.assertTrue(EmailMessage.objects.get(provider_message_id='known').is_read_in_outlook)
        self.assertEqual(EmailMessage.objects.get(provider_message_id='edited').subject, 'New subject')
        self.assertTrue(EmailMessage.objects.filter(provider_message_id='unknown').exists())
        self.assertEqual(EmailAccount.objects.get().sync_state, SyncState.LIVE)

    def test_expired_delta_link_restarts_the_folder(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(
            delta_links={'inbox': 'old-link'}, history_imported_at=NOW, last_synced_at=NOW - timedelta(hours=2),
        )
        mailbox = FakeMailbox()
        original = mailbox.delta

        def delta(folder, link=None, since=None):
            if link == 'old-link':
                mailbox.calls.append((folder, link, since))
                raise graph_mail.DeltaExpired('expired', status_code=410)
            return original(folder, link, since)
        mailbox.delta = delta
        sync.sync_account(self.account.pk, mailbox=mailbox, now=NOW)
        self.assertEqual(mailbox.calls[1], ('inbox', None, NOW - timedelta(hours=2) - timedelta(days=1)))

    def test_failures_are_recorded_and_a_revoked_sign_in_needs_reconnecting(self):
        with self.assertRaises(ConnectorError):
            sync.sync_account(self.account.pk, mailbox=FakeMailbox(error=ConnectorError('Graph down')), now=NOW)
        account = EmailAccount.objects.get()
        self.assertEqual((account.sync_state, account.sync_error, account.status), (SyncState.ERROR, 'Graph down', 'connected'))

        revoked = ConnectorError('Microsoft token refresh failed: invalid_grant.', code='reauth_required')
        with self.assertRaises(ConnectorError):
            sync.sync_account(self.account.pk, mailbox=FakeMailbox(error=revoked), now=NOW)
        account.refresh_from_db()
        self.assertEqual(account.status, ChannelAccountStatus.ERROR)
        self.assertIn('Connect it again', account.last_error)
        self.assertNotIn(account.pk, list(sync.sync_accounts().values_list('pk', flat=True)))

    def test_sync_all_keeps_going_past_a_failing_mailbox_and_then_fails_loudly(self):
        other = self.make_account(address='support@contoso.com')
        calls = []

        def fake_sync(account_id, **kwargs):
            calls.append(account_id)
            if account_id == self.account.pk:
                raise ConnectorError('boom')
            return {'created': 0}
        with patch.object(sync, 'sync_account', side_effect=fake_sync):
            with self.assertRaisesMessage(RuntimeError, f'mailbox {self.account.pk}: boom'):
                sync.sync_all()
        self.assertEqual(calls, [self.account.pk, other.pk])

    def test_replies_stuck_in_sending_are_failed_loudly(self):
        store.upsert_message(self.account, 'inbox', item('m1'), live=True)
        stuck = EmailMessage.objects.create(
            account=self.account, thread=EmailThread.objects.get(), direction='outbound', message_time=NOW,
            body_text='hi', send_status='pending',
        )
        EmailMessage.objects.filter(pk=stuck.pk).update(created_at=NOW - timedelta(minutes=11))
        sync.sync_account(self.account.pk, mailbox=FakeMailbox(), now=NOW)
        stuck.refresh_from_db()
        self.assertEqual(stuck.send_status, 'failed')
        self.assertIn('Sent Items', stuck.send_error)

    def test_the_sync_schedule_and_queue_exist(self):
        schedule = BackgroundTaskSchedule.objects.get(name='channel-accounts-email-sync')
        self.assertEqual((schedule.task_key, schedule.queue_name, schedule.interval_seconds), ('channel_accounts.sync_email', 'email', 60))


@override_settings(CHANNEL_SECRETS_KEY=KEY)
class EmailSendTests(EmailFixtures, TestCase):
    def setUp(self):
        self.setup_company()
        self.target, _ = store.upsert_message(self.account, 'inbox', item('m1'), live=True)
        self.reply = EmailMessage.objects.create(
            account=self.account, thread=self.target.thread, direction='outbound', message_time=NOW,
            body_text='We have stock', send_status='pending', reply_to=self.target, reply_all=True,
        )

    def test_sent_reply_takes_the_immutable_id_and_absorbs_a_synced_copy(self):
        store.upsert_message(self.account, 'sentitems', item(
            'sent-immutable-id', sender=OWN, to=('buyer@client.com',), body='We have stock\n\n> Need 20 pcs', minutes_ago=0,
        ), live=True)
        mailbox = FakeMailbox()
        send.send_reply(self.reply.pk, mailbox=mailbox)

        self.assertEqual(mailbox.sent, [('m1', 'We have stock', True)])
        self.reply.refresh_from_db()
        self.assertEqual((self.reply.send_status, self.reply.provider_message_id, self.reply.folder), ('sent', 'sent-immutable-id', 'sentitems'))
        self.assertEqual(self.reply.body_text, 'We have stock\n\n> Need 20 pcs')
        self.assertEqual(EmailMessage.objects.filter(provider_message_id='sent-immutable-id').count(), 1)

        # A later sync of the same Sent Items copy updates the reply instead of duplicating it.
        store.upsert_message(self.account, 'sentitems', item('sent-immutable-id', sender=OWN, minutes_ago=0), live=True)
        self.assertEqual(EmailMessage.objects.filter(direction='outbound').count(), 1)
        self.assertEqual(EmailMessage.objects.get(provider_message_id='sent-immutable-id').send_status, 'sent')

    def test_a_failed_send_keeps_graphs_reason_and_is_not_retried(self):
        with self.assertRaises(ConnectorError):
            send.send_reply(self.reply.pk, mailbox=FakeMailbox(error=ConnectorError('Microsoft Graph refused the request: Access denied.')))
        self.reply.refresh_from_db()
        self.assertEqual((self.reply.send_status, self.reply.send_error), ('failed', 'Microsoft Graph refused the request: Access denied.'))
        mailbox = FakeMailbox()
        self.assertIn('skipped', send.send_reply(self.reply.pk, mailbox=mailbox))
        self.assertEqual(mailbox.sent, [])


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.content = b'x' if payload is not None else b''
        self.ok = 200 <= status_code < 300

    def json(self):
        return self._payload


@override_settings(CHANNEL_SECRETS_KEY=KEY, MS_OAUTH_CLIENT_ID='mid', MS_OAUTH_CLIENT_SECRET='msecret')
class GraphMailboxTests(EmailFixtures, TestCase):
    def setUp(self):
        self.setup_company()

    def test_delta_follows_pages_and_asks_for_immutable_text_bodies(self):
        pages = [
            FakeResponse(payload={'value': [{'id': 'a'}], '@odata.nextLink': 'https://graph/next'}),
            FakeResponse(payload={'value': [{'id': 'b'}], '@odata.deltaLink': 'https://graph/delta'}),
        ]
        with patch('apps.channel_accounts.connectors.graph_mail.requests.request', side_effect=pages) as request:
            items, link = graph_mail.GraphMailbox(self.account.pk).delta('inbox', None, NOW)
        self.assertEqual(([i['id'] for i in items], link), (['a', 'b'], 'https://graph/delta'))
        first = request.call_args_list[0]
        self.assertIn('/me/mailFolders/inbox/messages/delta', first.args[1])
        self.assertIn('receivedDateTime ge', first.kwargs['params']['$filter'])
        self.assertIn('IdType="ImmutableId"', first.kwargs['headers']['Prefer'])
        self.assertIn('outlook.body-content-type="text"', first.kwargs['headers']['Prefer'])
        self.assertEqual(first.kwargs['headers']['Authorization'], 'Bearer access-1')  # cached token, no refresh
        self.assertEqual(request.call_args_list[1].args[1], 'https://graph/next')

    def test_fetching_one_message_selects_the_sync_fields_and_404_means_gone(self):
        responses = [FakeResponse(payload={'id': 'm1', 'receivedDateTime': iso(1)}), FakeResponse(404, {'error': {'message': 'not found'}})]
        with patch('apps.channel_accounts.connectors.graph_mail.requests.request', side_effect=responses) as request:
            mailbox = graph_mail.GraphMailbox(self.account.pk)
            self.assertEqual(mailbox.message('m1')['id'], 'm1')
            self.assertIsNone(mailbox.message('m2'))
        first = request.call_args_list[0]
        self.assertTrue(first.args[1].endswith('/me/messages/m1'))
        self.assertEqual(first.kwargs['params']['$select'], graph_mail.MESSAGE_FIELDS)

    def test_expired_token_is_refreshed_and_the_rotated_tokens_stored(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(token_expires_at=timezone.now())
        tokens = OAuthTokens('access-2', 'refresh-2', timezone.now() + timedelta(hours=1))
        with patch.object(MicrosoftOAuth, 'refresh', return_value=tokens) as refresh:
            self.assertEqual(graph_mail.access_token(self.account.pk), 'access-2')
            self.assertEqual(graph_mail.access_token(self.account.pk), 'access-2')
        refresh.assert_called_once_with('refresh-1')
        account = EmailAccount.objects.get()
        self.assertEqual(secret_box.decrypt(account.encrypted_secret), 'refresh-2')

    def test_revoked_consent_is_reported_as_needing_a_new_sign_in(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(token_expires_at=timezone.now())
        response = FakeResponse(400, {'error': 'invalid_grant', 'error_description': 'AADSTS50173: grant revoked'})
        with patch('apps.channel_accounts.connectors.email.requests.post', return_value=response):
            with self.assertRaises(ConnectorError) as caught:
                graph_mail.access_token(self.account.pk)
        self.assertEqual(caught.exception.code, 'reauth_required')

    def test_throttling_waits_for_retry_after_and_410_means_restart(self):
        waits = []
        responses = [FakeResponse(429, {}, {'Retry-After': '7'}), FakeResponse(410, {'error': {'message': 'gone'}})]
        with patch('apps.channel_accounts.connectors.graph_mail.requests.request', side_effect=responses):
            with self.assertRaises(graph_mail.DeltaExpired):
                graph_mail.GraphMailbox(self.account.pk, sleep=waits.append).delta('inbox', 'https://graph/delta')
        self.assertEqual(waits, [7])

    def test_reply_creates_a_draft_writes_the_text_above_the_quote_and_sends_it(self):
        responses = [
            FakeResponse(201, {'id': 'draft-1', 'body': {'content': '<html><body><p>Original</p></body></html>'}}),
            FakeResponse(200, {'id': 'draft-1'}),
            FakeResponse(202, None),
        ]
        with patch('apps.channel_accounts.connectors.graph_mail.requests.request', side_effect=responses) as request:
            draft_id = graph_mail.GraphMailbox(self.account.pk).send_reply('m1', 'Yes <b>20</b>\nThanks', reply_all=True)
        self.assertEqual(draft_id, 'draft-1')
        calls = request.call_args_list
        self.assertTrue(calls[0].args[1].endswith('/me/messages/m1/createReplyAll'))
        body = calls[1].kwargs['json']['body']['content']
        self.assertIn('<body>', body)
        self.assertLess(body.index('Yes &lt;b&gt;20&lt;/b&gt;<br>Thanks'), body.index('Original'))
        self.assertTrue(calls[2].args[1].endswith('/me/messages/draft-1/send'))

    def test_a_failed_send_deletes_the_draft_and_reports_graph(self):
        responses = [
            FakeResponse(201, {'id': 'draft-1', 'body': {'content': ''}}),
            FakeResponse(200, {'id': 'draft-1'}),
            FakeResponse(403, {'error': {'code': 'ErrorAccessDenied', 'message': 'Access is denied.'}}),
            FakeResponse(204, None),
        ]
        with patch('apps.channel_accounts.connectors.graph_mail.requests.request', side_effect=responses) as request:
            with self.assertRaisesMessage(ConnectorError, 'Access is denied. (ErrorAccessDenied)'):
                graph_mail.GraphMailbox(self.account.pk).send_reply('m1', 'hi')
        self.assertEqual(request.call_args_list[3].args[0], 'DELETE')


@override_settings(CHANNEL_SECRETS_KEY=KEY)
class EmailInboxApiTests(EmailFixtures, TestCase):
    def setUp(self):
        self.setup_company()
        for mid, minutes in (('m1', 30), ('m2', 20), ('m3', 10)):
            store.upsert_message(self.account, 'inbox', item(mid, minutes_ago=minutes, body=f'b{mid}', cc=('boss@client.com',)), live=True)
        self.thread = EmailThread.objects.get()
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def url(self, suffix=''):
        return f'/api/email-inbox/threads/{self.thread.pk}/{suffix}'

    def test_threads_and_message_paging(self):
        threads = self.client.get('/api/email-inbox/threads/').data
        self.assertEqual([(t['subject'], t['unread_count'], t['last_message_preview']) for t in threads], [('Price request', 3, 'bm3')])
        self.assertEqual(self.client.get('/api/email-inbox/threads/', {'search': 'buyer@'}).data[0]['id'], self.thread.pk)
        self.assertEqual(self.client.get('/api/email-inbox/threads/', {'search': 'nothing-like-this'}).data, [])

        latest = self.client.get(self.url('messages/'), {'limit': 2}).data
        self.assertEqual([m['body_text'] for m in latest], ['bm2', 'bm3'])
        older = self.client.get(self.url('messages/'), {'before': latest[0]['message_time']}).data
        self.assertEqual([m['body_text'] for m in older], ['bm1'])

        self.client.post(self.url('mark-read/'))
        self.assertEqual(EmailThread.objects.get().unread_count, 0)
        self.assertEqual(self.client.get('/api/email-inbox/threads/', {'unread': '1'}).data, [])

    def test_reply_all_queues_a_pending_reply_and_its_send_task(self):
        response = self.client.post(self.url('reply/'), {'text': '  We have stock  ', 'reply_all': True}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual((response.data['body_text'], response.data['send_status']), ('We have stock', 'pending'))
        self.assertEqual([p['address'] for p in response.data['to']], ['buyer@client.com', 'boss@client.com'])
        message = EmailMessage.objects.get(pk=response.data['id'])
        self.assertEqual((message.reply_to.provider_message_id, message.subject, message.sent_by), ('m3', 'RE: Price request', self.owner))
        task = BackgroundTask.objects.get(task_key='channel_accounts.send_email_reply')
        self.assertEqual((task.queue_name, task.payload, task.max_attempts), ('email', {'version': 1, 'message_id': message.pk}, 1))
        self.assertEqual(EmailThread.objects.get().last_message_preview, 'We have stock')

    def test_reply_is_refused_when_it_cannot_be_sent(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(last_synced_at=timezone.now() - timedelta(minutes=10))
        response = self.client.post(self.url('reply/'), {'text': 'hi'}, format='json')
        self.assertEqual(response.status_code, 409)
        self.assertIn('ChatLensTaskWorker', response.data['detail'])

        EmailAccount.objects.filter(pk=self.account.pk).update(last_synced_at=timezone.now(), status='error', last_error='Sign in again.')
        self.assertEqual(self.client.post(self.url('reply/'), {'text': 'hi'}, format='json').data['detail'], 'Sign in again.')
        self.assertEqual(EmailMessage.objects.filter(direction='outbound').count(), 0)
        self.assertEqual(self.client.post(self.url('reply/'), {'text': '   '}, format='json').status_code, 400)

    def test_retry_only_failed_replies(self):
        failed = EmailMessage.objects.create(
            account=self.account, thread=self.thread, direction='outbound', body_text='hi', message_time=NOW,
            send_status='failed', send_error='Access denied', reply_to=EmailMessage.objects.get(provider_message_id='m1'),
        )
        response = self.client.post(f'/api/email-inbox/messages/{failed.pk}/retry/')
        self.assertEqual((response.status_code, response.data['send_status'], response.data['send_error']), (200, 'pending', ''))
        self.assertEqual(self.client.post(f'/api/email-inbox/messages/{failed.pk}/retry/').status_code, 409)
        self.assertEqual(BackgroundTask.objects.filter(task_key='channel_accounts.send_email_reply').count(), 1)

    def test_unassigned_members_see_nothing_and_viewers_cannot_reply(self):
        agent = get_user_model().objects.create_user('mail-agent')
        membership = create_member(company=self.company, user=agent, role='user')
        agent_client = APIClient()
        agent_client.force_authenticate(agent)
        self.assertEqual(agent_client.get('/api/email-inbox/threads/').data, [])
        self.assertEqual(agent_client.get(self.url('messages/')).status_code, 404)
        self.assertEqual(agent_client.post(self.url('reply/'), {'text': 'x'}, format='json').status_code, 404)
        CommunicationAccountAssignment.objects.create(
            company=self.company, communication_account=self.account.communication_account, membership=membership,
        )
        self.assertEqual(len(agent_client.get('/api/email-inbox/threads/').data), 1)

        viewer = get_user_model().objects.create_user('mail-viewer')
        create_member(company=self.company, user=viewer, role='viewer')
        viewer_client = APIClient()
        viewer_client.force_authenticate(viewer)
        self.assertEqual(viewer_client.post(self.url('reply/'), {'text': 'x'}, format='json').status_code, 403)

    def test_account_payload_reports_sync(self):
        data = self.client.get('/api/email-accounts/').data[0]
        self.assertEqual((data['sync_supported'], data['sync_running'], data['sync_state']), (True, True, 'idle'))


@override_settings(CHANNEL_SECRETS_KEY=KEY, MS_OAUTH_CLIENT_ID='mid', MS_OAUTH_CLIENT_SECRET='msecret')
class MicrosoftReconnectTests(EmailFixtures, TestCase):
    def setUp(self):
        self.setup_company()
        EmailAccount.objects.filter(pk=self.account.pk).update(status='error', last_error='expired')

    def test_signing_in_again_renews_the_existing_mailbox(self):
        from apps.channel_accounts import services
        tokens = OAuthTokens('access-9', 'refresh-9', timezone.now() + timedelta(hours=1))
        with patch.object(MicrosoftOAuth, 'exchange_code', return_value=tokens), \
                patch.object(MicrosoftOAuth, 'identity', return_value=MailboxIdentity(OWN.upper(), 'Sales')):
            account = services.connect_oauth_mailbox(
                company=self.company, user=self.owner, provider=MicrosoftOAuth(), name='', code='c', redirect_uri='r',
            )
        self.assertEqual(account.pk, self.account.pk)
        account.refresh_from_db()
        self.assertEqual((account.status, account.last_error), ('connected', ''))
        self.assertEqual(secret_box.decrypt(account.encrypted_secret), 'refresh-9')
        self.assertEqual(EmailAccount.objects.count(), 1)

    def test_testing_a_microsoft_mailbox_uses_graph(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(status='connected')
        client = APIClient()
        client.force_authenticate(self.owner)
        with patch('apps.channel_accounts.connectors.graph_mail.requests.request', return_value=FakeResponse(payload={'mail': OWN})):
            response = client.post(f'/api/email-accounts/{self.account.pk}/test/')
        self.assertTrue(response.data['ok'], response.data)
