"""Create the company-level records every connected channel account needs.

A channel account (WhatsApp, Telegram, email) is company-owned through a CommunicationAccount.
The person who connects it gets an owner assignment, which is what account visibility
(`visible_accounts_queryset`) and the Users page are based on.
"""
from django.db import transaction

from apps.tenancy.models import (
    AccountEndpoint, CommunicationAccount, CommunicationAccountAssignment, CompanyMembership,
    ConnectionProvider,
)


@transaction.atomic
def bind_communication_account(
    *, company, owner, channel, provider_key=None, name, external_account_id='',
    endpoint_type=None, endpoint_value='', is_active=True, endpoint_source='api_account_create',
):
    """Return (communication_account, primary_endpoint_or_None).

    `provider_key` picks a specific ConnectionProvider; without it the channel's default is used.
    """
    if provider_key:
        provider = ConnectionProvider.objects.get(key=provider_key)
    else:
        provider = ConnectionProvider.objects.get(channel=channel, is_default_for_channel=True)
    communication = CommunicationAccount.objects.create(
        company=company, provider=provider, channel=channel, name=name,
        is_active=is_active, external_account_id=external_account_id,
    )
    endpoint = None
    if endpoint_type and endpoint_value:
        endpoint = AccountEndpoint.objects.create(
            communication_account=communication, endpoint_type=endpoint_type,
            value=endpoint_value, is_primary=True, is_active=is_active,
            metadata={'source': endpoint_source},
        )
    membership = CompanyMembership.objects.filter(company=company, user=owner, is_active=True).first() if owner else None
    if membership:
        CommunicationAccountAssignment.objects.update_or_create(
            company=company, communication_account=communication, membership=membership,
            defaults={
                'access_level': CommunicationAccountAssignment.ACCESS_OWNER,
                'is_active': True,
                'assigned_by': owner,
            },
        )
    return communication, endpoint
