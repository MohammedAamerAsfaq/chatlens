"""Control-workspace administration of AI and background task timeouts."""
import json

from django.db import transaction
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from apps.ai_providers.models import AIProviderConfig, KiwiRouter, KiwiRouterMember
from apps.chatlens_core.models import SystemSettings
from apps.queue_management.models import QueueDefinition
from apps.tenancy.services.access import default_company_for_user, is_control_company_admin
from apps.trading.services.trading_settings_service import (
    TRADING_TIMEOUTS_KEY, get_trading_timeouts, get_v2_matching_settings,
    save_v2_matching_settings,
)


def snapshot(company):
    trading = get_trading_timeouts(company)
    trading['pass2_seconds'] = get_v2_matching_settings(company)['pass2_ai_timeout_seconds']
    return {
        'trading': trading,
        'providers': [
            {'id': p.pk, 'name': p.display_name, 'model': p.model, 'capability': p.capability,
             'active': p.is_active, 'timeout': (p.extra_config or {}).get('request_timeout_seconds')}
            for p in AIProviderConfig.objects.filter(company=company, capability__in=['chat', 'agent'])
        ],
        'routers': [
            {'id': r.pk, 'name': r.name, 'timeout': r.default_request_timeout_seconds,
             'members': [{'id': m.pk, 'name': m.provider_config.display_name,
                          'timeout': m.request_timeout_seconds} for m in r.members.all()]}
            for r in KiwiRouter.objects.filter(company=company).prefetch_related('members__provider_config')
        ],
        'queues': list(QueueDefinition.objects.values('name', 'display_name', 'task_timeout_seconds', 'lock_timeout_seconds')),
    }


def seconds(value, label, nullable=False):
    if nullable and value is None:
        return None
    if type(value) is not int or not 1 <= value <= 7200:
        raise ValueError(f'{label} must be a whole number between 1 and 7200 seconds.')
    return value


@api_view(['GET', 'PATCH'])
@permission_classes([IsAdminUser])
def timeout_settings(request):
    if not is_control_company_admin(request.user):
        raise PermissionDenied('Only control workspace administrators can manage shared queue timeouts.')
    company = default_company_for_user(request.user)
    if request.method == 'GET':
        return Response(snapshot(company))

    try:
        data = request.data
        trading = data['trading']
        pass1 = seconds(trading['pass1_seconds'], 'Extraction timeout')
        stale = seconds(trading['stale_pass1_seconds'], 'Stale extraction recovery')
        pass2 = seconds(trading['pass2_seconds'], 'Matching timeout')
        providers = data['providers']
        routers = data['routers']
        queues = data['queues']
        if not all(isinstance(items, list) for items in (providers, routers, queues)):
            raise ValueError('Providers, routers and queues must be lists.')
        with transaction.atomic():
            for item in providers:
                provider = AIProviderConfig.objects.select_for_update().get(pk=item['id'], company=company, capability__in=['chat', 'agent'])
                timeout = seconds(item['timeout'], 'Provider timeout', nullable=True)
                extra = dict(provider.extra_config or {})
                if timeout is None:
                    extra.pop('request_timeout_seconds', None)
                else:
                    extra['request_timeout_seconds'] = timeout
                provider.extra_config = extra
                provider.save(update_fields=['extra_config', 'updated_at'])
            for item in routers:
                router = KiwiRouter.objects.select_for_update().get(pk=item['id'], company=company)
                router.default_request_timeout_seconds = seconds(item['timeout'], 'Router timeout')
                router.save(update_fields=['default_request_timeout_seconds', 'updated_at'])
                for member_data in item['members']:
                    member = KiwiRouterMember.objects.select_for_update().get(pk=member_data['id'], router=router)
                    member.request_timeout_seconds = seconds(member_data['timeout'], 'Router member timeout', nullable=True)
                    member.save(update_fields=['request_timeout_seconds', 'updated_at'])
            for item in queues:
                queue = QueueDefinition.objects.select_for_update().get(name=item['name'])
                queue.task_timeout_seconds = seconds(item['task_timeout_seconds'], 'Queue task timeout')
                queue.lock_timeout_seconds = seconds(item['lock_timeout_seconds'], 'Queue heartbeat timeout')
                queue.save(update_fields=['task_timeout_seconds', 'lock_timeout_seconds', 'updated_at'])
            SystemSettings.objects.update_or_create(company=company, key=TRADING_TIMEOUTS_KEY, defaults={
                'value': json.dumps({'pass1_seconds': pass1, 'stale_pass1_seconds': stale}),
                'description': 'Trading extraction and stale recovery timeouts in seconds.',
            })
            matching = get_v2_matching_settings(company)
            matching['pass2_ai_timeout_seconds'] = pass2
            save_v2_matching_settings(company, matching)
    except (KeyError, TypeError, ValueError, AIProviderConfig.DoesNotExist, KiwiRouter.DoesNotExist,
            KiwiRouterMember.DoesNotExist, QueueDefinition.DoesNotExist) as exc:
        return Response({'detail': str(exc) or 'Invalid timeout settings.'}, status=400)
    return Response(snapshot(company))
