from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core import signing
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.channel_accounts.connectors.email import GoogleOAuth, MailboxIdentity, OAuthTokens
from apps.channel_accounts.connectors.errors import ConnectorError
from apps.channel_accounts.connectors.telegram import SignInResult, TelegramIdentity
from apps.channel_accounts.models import EmailAccount, TelegramAccount
from apps.channel_accounts.views import OAUTH_STATE_SALT
from apps.tenancy.models import CommunicationAccount, CommunicationAccountAssignment, Company
from apps.tenancy.services import secret_box
from apps.tenancy.testing import create_member

KEY = Fernet.generate_key().decode()
TELEGRAM = 'apps.channel_accounts.services.telegram_connector'
EMAIL = 'apps.channel_accounts.services.email_connector'

IMAP_BODY = {
    'name': 'Sales inbox', 'email_address': 'sales@example.com', 'password': 'app-password',
    'imap_host': 'imap.example.com', 'imap_port': 993, 'imap_security': 'ssl',
    'smtp_host': 'smtp.example.com', 'smtp_port': 465, 'smtp_security': 'ssl',
}


@override_settings(CHANNEL_SECRETS_KEY=KEY, TELEGRAM_API_ID='1', TELEGRAM_API_HASH='hash',
                   GOOGLE_OAUTH_CLIENT_ID='gid', GOOGLE_OAUTH_CLIENT_SECRET='gsecret', PUBLIC_BASE_URL='https://app.test')
class ChannelAccountTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Channel Co', slug='channel-co')
        self.owner = get_user_model().objects.create_user('channel-owner')
        self.membership = create_member(company=self.company, user=self.owner, role='super_user')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    # ── secrets ──
    def test_secrets_round_trip_and_refuse_without_a_key(self):
        token = secret_box.encrypt('bot-token')
        self.assertNotIn('bot-token', token)
        self.assertEqual(secret_box.decrypt(token), 'bot-token')
        with override_settings(CHANNEL_SECRETS_KEY=''):
            with self.assertRaisesMessage(secret_box.SecretBoxError, 'CHANNEL_SECRETS_KEY'):
                secret_box.encrypt('x')
            with patch(f'{TELEGRAM}.verify_bot_token', return_value=TelegramIdentity(5, 'leads_bot', 'Leads')):
                response = self.client.post('/api/telegram-accounts/', {'connection_type': 'bot', 'bot_token': '5:abc'}, format='json')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(TelegramAccount.objects.count(), 0)

    # ── Telegram bot ──
    def test_bot_is_verified_then_created_with_owner_and_hidden_token(self):
        with patch(f'{TELEGRAM}.verify_bot_token', return_value=TelegramIdentity(5, 'leads_bot', 'Leads')):
            response = self.client.post('/api/telegram-accounts/', {
                'connection_type': 'bot', 'name': 'Leads bot', 'bot_token': '5:abc',
            }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertNotIn('5:abc', str(response.data))
        self.assertEqual(response.data['username'], 'leads_bot')
        account = TelegramAccount.objects.get()
        self.assertEqual(secret_box.decrypt(account.encrypted_secret), '5:abc')
        communication = account.communication_account
        self.assertEqual((communication.channel, communication.provider.key), ('telegram', 'telegram_bot'))
        self.assertTrue(CommunicationAccountAssignment.objects.filter(
            communication_account=communication, membership=self.membership, access_level='owner', is_active=True,
        ).exists())

        with patch(f'{TELEGRAM}.verify_bot_token', return_value=TelegramIdentity(5, 'leads_bot', 'Leads')):
            duplicate = self.client.post('/api/telegram-accounts/', {'connection_type': 'bot', 'bot_token': '5:abc'}, format='json')
        self.assertEqual(duplicate.status_code, 409)
        self.assertIn('Leads bot', duplicate.data['detail'])

    def test_a_rejected_bot_token_creates_nothing(self):
        with patch(f'{TELEGRAM}.verify_bot_token', side_effect=ConnectorError('Telegram rejected this bot token.', field='bot_token')):
            response = self.client.post('/api/telegram-accounts/', {'connection_type': 'bot', 'bot_token': '5:bad'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['field'], 'bot_token')
        self.assertFalse(CommunicationAccount.objects.exists())

    # ── Telegram personal ──
    def test_personal_login_goes_code_then_password_then_connected(self):
        with patch(f'{TELEGRAM}.send_login_code', return_value=('session-1', 'hash-1')) as send:
            started = self.client.post('/api/telegram-accounts/', {
                'connection_type': 'user', 'name': 'Sales phone', 'phone_number': '+971 50 123 4567',
            }, format='json')
        self.assertEqual(started.status_code, 201, started.data)
        send.assert_called_once_with('+971501234567')
        self.assertEqual(started.data['status'], 'pending_code')
        pk = started.data['id']

        with patch(f'{TELEGRAM}.sign_in_with_code', return_value=SignInResult('session-2', None)) as sign_in:
            needs_password = self.client.post(f'/api/telegram-accounts/{pk}/code/', {'code': '12345'}, format='json')
        sign_in.assert_called_once_with('session-1', '+971501234567', 'hash-1', '12345')
        self.assertEqual(needs_password.data['status'], 'pending_password')

        me = TelegramIdentity(77, 'sales_uae', 'Sales UAE', '+971501234567')
        with patch(f'{TELEGRAM}.sign_in_with_password', return_value=SignInResult('session-3', me)) as password:
            done = self.client.post(f'/api/telegram-accounts/{pk}/password/', {'password': 'secret'}, format='json')
        password.assert_called_once_with('session-2', 'secret')
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual((done.data['status'], done.data['username']), ('connected', 'sales_uae'))
        account = TelegramAccount.objects.get()
        self.assertEqual(secret_box.decrypt(account.encrypted_secret), 'session-3')
        self.assertEqual(account.communication_account.external_account_id, 'telegram-user:77')

        wrong_step = self.client.post(f'/api/telegram-accounts/{pk}/code/', {'code': '1'}, format='json')
        self.assertEqual(wrong_step.status_code, 400)
        self.assertEqual(wrong_step.data['code'], 'wrong_step')

    def test_a_second_login_of_the_same_telegram_user_is_dropped(self):
        with patch(f'{TELEGRAM}.verify_bot_token', return_value=TelegramIdentity(77, 'sales_uae', 'Sales')):
            self.client.post('/api/telegram-accounts/', {'connection_type': 'bot', 'name': 'First', 'bot_token': '7:x'}, format='json')
        with patch(f'{TELEGRAM}.send_login_code', return_value=('s', 'h')):
            pk = self.client.post('/api/telegram-accounts/', {'connection_type': 'user', 'phone_number': '+971500000000'}, format='json').data['id']
        with patch(f'{TELEGRAM}.sign_in_with_code', return_value=SignInResult('s2', TelegramIdentity(77, 'sales_uae', 'Sales'))), \
                patch(f'{TELEGRAM}.log_out') as log_out:
            response = self.client.post(f'/api/telegram-accounts/{pk}/code/', {'code': '1'}, format='json')
        self.assertEqual(response.status_code, 409)
        log_out.assert_called_once_with('s2')
        self.assertEqual(TelegramAccount.objects.count(), 1)

    # ── IMAP ──
    def test_imap_failure_names_smtp_and_creates_nothing(self):
        with patch(f'{EMAIL}.verify_imap_smtp', side_effect=ConnectorError('SMTP sign-in failed: 535 bad credentials', field='password')):
            response = self.client.post('/api/email-accounts/', IMAP_BODY, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('SMTP', response.data['detail'])
        self.assertFalse(EmailAccount.objects.exists())

    def test_imap_account_is_created_and_can_be_tested_renamed_and_removed(self):
        with patch(f'{EMAIL}.verify_imap_smtp') as verify:
            response = self.client.post('/api/email-accounts/', IMAP_BODY, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertNotIn('app-password', str(response.data))
        imap, smtp, username, password = verify.call_args.args
        self.assertEqual((imap.host, imap.port, smtp.host, username, password), ('imap.example.com', 993, 'smtp.example.com', 'sales@example.com', 'app-password'))
        pk = response.data['id']
        self.assertEqual(EmailAccount.objects.get().communication_account.channel, 'imap')

        duplicate = self.client.post('/api/email-accounts/', {**IMAP_BODY, 'email_address': 'SALES@example.com'}, format='json')
        self.assertEqual(duplicate.status_code, 409)

        with patch(f'{EMAIL}.verify_imap_smtp', side_effect=ConnectorError('IMAP sign-in failed: AUTHENTICATIONFAILED')):
            failed = self.client.post(f'/api/email-accounts/{pk}/test/')
        self.assertFalse(failed.data['ok'])
        self.assertEqual(failed.data['account']['status'], 'error')
        self.assertIn('IMAP', failed.data['account']['last_error'])

        renamed = self.client.patch(f'/api/email-accounts/{pk}/', {'name': 'Renamed', 'is_active': False}, format='json')
        self.assertEqual((renamed.data['name'], renamed.data['is_active']), ('Renamed', False))

        removed = self.client.delete(f'/api/email-accounts/{pk}/')
        self.assertTrue(removed.data['removed'])
        self.assertFalse(CommunicationAccount.objects.filter(channel='imap').exists())

    # ── OAuth ──
    def test_oauth_start_and_callback_create_a_gmail_account(self):
        started = self.client.post('/api/email-accounts/oauth/start/', {'provider': 'gmail', 'name': 'Founder'}, format='json')
        self.assertEqual(started.status_code, 200, started.data)
        query = parse_qs(urlparse(started.data['authorization_url']).query)
        self.assertEqual(query['redirect_uri'], ['https://app.test/api/email-accounts/oauth/gmail/callback/'])
        self.assertEqual(query['access_type'], ['offline'])

        with patch.object(GoogleOAuth, 'exchange_code', return_value=OAuthTokens('access', 'refresh-1', None)),                 patch.object(GoogleOAuth, 'identity', return_value=MailboxIdentity('founder@gmail.com', 'Founder')):
            callback = self.client.get('/api/email-accounts/oauth/gmail/callback/', {'state': query['state'][0], 'code': 'abc'})
        self.assertEqual(callback.status_code, 302)
        account = EmailAccount.objects.get()
        self.assertIn(f'connected={account.pk}', callback['Location'])
        self.assertEqual((account.auth_type, account.communication_account.channel), ('gmail_oauth', 'gmail'))
        self.assertEqual(secret_box.decrypt(account.encrypted_secret), 'refresh-1')
        self.assertEqual(account.communication_account.name, 'Founder')

    def test_oauth_callback_rejects_tampered_foreign_or_expired_state(self):
        tampered = self.client.get('/api/email-accounts/oauth/gmail/callback/', {'state': 'nope', 'code': 'abc'})
        self.assertIn('could+not+be+verified', tampered['Location'])

        other = get_user_model().objects.create_user('other-admin')
        create_member(company=self.company, user=other, role='super_user')
        foreign_state = signing.dumps({'company': self.company.pk, 'user': other.pk, 'provider': 'gmail', 'name': ''}, salt=OAUTH_STATE_SALT)
        foreign = self.client.get('/api/email-accounts/oauth/gmail/callback/', {'state': foreign_state, 'code': 'abc'})
        self.assertIn('another+user', foreign['Location'])

        state = signing.dumps({'company': self.company.pk, 'user': self.owner.pk, 'provider': 'gmail', 'name': ''}, salt=OAUTH_STATE_SALT)
        with patch('apps.channel_accounts.views.OAUTH_STATE_MAX_AGE', -1):
            expired = self.client.get('/api/email-accounts/oauth/gmail/callback/', {'state': state, 'code': 'abc'})
        self.assertIn('took+too+long', expired['Location'])
        self.assertFalse(EmailAccount.objects.exists())

    def test_unconfigured_oauth_provider_is_reported_not_hidden(self):
        options = self.client.get('/api/email-accounts/options/')
        self.assertEqual(options.data['providers'], {'gmail': True, 'microsoft': False})
        response = self.client.post('/api/email-accounts/oauth/start/', {'provider': 'microsoft'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'not_configured')

    # ── access ──
    def test_agents_see_only_assigned_accounts_and_cannot_connect(self):
        with patch(f'{TELEGRAM}.verify_bot_token', return_value=TelegramIdentity(5, 'leads_bot', 'Leads')):
            bot_id = self.client.post('/api/telegram-accounts/', {'connection_type': 'bot', 'bot_token': '5:abc'}, format='json').data['id']
        agent = get_user_model().objects.create_user('channel-agent')
        agent_membership = create_member(company=self.company, user=agent, role='user')
        agent_client = APIClient()
        agent_client.force_authenticate(agent)

        self.assertEqual(agent_client.get('/api/telegram-accounts/').data, [])
        self.assertEqual(agent_client.get(f'/api/telegram-accounts/{bot_id}/').status_code, 404)
        self.assertEqual(agent_client.post('/api/telegram-accounts/', {'connection_type': 'bot', 'bot_token': '9:x'}, format='json').status_code, 403)

        CommunicationAccountAssignment.objects.create(
            company=self.company, communication_account=TelegramAccount.objects.get().communication_account,
            membership=agent_membership,
        )
        self.assertEqual([row['id'] for row in agent_client.get('/api/telegram-accounts/').data], [bot_id])
        self.assertEqual(agent_client.delete(f'/api/telegram-accounts/{bot_id}/').status_code, 403)

    def test_editing_a_users_accounts_keeps_ownership_of_a_telegram_account(self):
        with patch(f'{TELEGRAM}.verify_bot_token', return_value=TelegramIdentity(5, 'leads_bot', 'Leads')):
            self.client.post('/api/telegram-accounts/', {'connection_type': 'bot', 'bot_token': '5:abc'}, format='json')
        communication = TelegramAccount.objects.get().communication_account
        listed = self.client.get('/api/company/communication-accounts/').data
        row = next(item for item in listed if item['id'] == communication.pk)
        self.assertEqual((row['identity'], row['owner_user_id']), ('@leads_bot', self.owner.pk))

        response = self.client.put(f'/api/company/users/{self.membership.pk}/communication-accounts/', {'communication_account_ids': []}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        assignment = CommunicationAccountAssignment.objects.get(communication_account=communication, membership=self.membership)
        self.assertTrue(assignment.is_active)
        self.assertEqual(assignment.access_level, 'owner')
