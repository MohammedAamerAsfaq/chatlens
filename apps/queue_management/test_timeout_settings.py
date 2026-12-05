from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.ai_providers.models import AIProviderConfig
from apps.queue_management.models import QueueDefinition
from apps.tenancy.models import Company
from apps.trading.services.trading_settings_service import get_trading_timeouts, get_v2_matching_settings
from .timeout_views import timeout_settings


class TimeoutSettingsTests(TestCase):
    def setUp(self):
        self.company = Company.objects.get(slug='control-account')
        self.admin = get_user_model().objects.create_superuser(username='timeout-admin', password='test')
        self.factory = APIRequestFactory()
        self.provider = AIProviderConfig.objects.create(company=self.company, display_name='Local', provider='lm_studio',
            capability='agent', model='test', api_key='', extra_config={'max_concurrency': 2})
        self.queue = QueueDefinition.objects.get(name='v2_pass1')

    def call(self, method, data=None):
        request = getattr(self.factory, method)('/api/timeout-settings/', data, format='json')
        force_authenticate(request, user=self.admin)
        return timeout_settings(request)

    def test_snapshot_defaults_and_update_preserve_other_provider_settings(self):
        response = self.call('get')
        self.assertEqual(response.status_code, 200)
        data = response.data
        self.assertEqual(data['trading']['pass1_seconds'], 180)
        data['trading'].update(pass1_seconds=240, pass2_seconds=360, stale_pass1_seconds=700)
        next(p for p in data['providers'] if p['id'] == self.provider.pk)['timeout'] = 400
        next(q for q in data['queues'] if q['name'] == self.queue.name)['task_timeout_seconds'] = 500
        response = self.call('patch', data)
        self.assertEqual(response.status_code, 200, response.data)
        self.provider.refresh_from_db()
        self.queue.refresh_from_db()
        self.assertEqual(self.provider.extra_config, {'max_concurrency': 2, 'request_timeout_seconds': 400})
        self.assertEqual(self.queue.task_timeout_seconds, 500)
        self.assertEqual(get_trading_timeouts(self.company), {'pass1_seconds': 240, 'stale_pass1_seconds': 700})
        self.assertEqual(get_v2_matching_settings(self.company)['pass2_ai_timeout_seconds'], 360)

    def test_invalid_value_rolls_back_earlier_updates(self):
        data = self.call('get').data
        next(p for p in data['providers'] if p['id'] == self.provider.pk)['timeout'] = 400
        data['queues'][-1]['lock_timeout_seconds'] = -1
        response = self.call('patch', data)
        self.assertEqual(response.status_code, 400)
        self.provider.refresh_from_db()
        self.assertNotIn('request_timeout_seconds', self.provider.extra_config)

    def test_non_admin_is_forbidden(self):
        user = get_user_model().objects.create_user(username='normal-timeout-user', password='test')
        request = self.factory.get('/api/timeout-settings/')
        force_authenticate(request, user=user)
        self.assertEqual(timeout_settings(request).status_code, 403)
