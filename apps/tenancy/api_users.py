from django.contrib.auth import update_session_auth_hash
from django.db import transaction
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.tenancy.api_views import _audit, _denied, _membership_payload
from apps.tenancy.models import (
    CommunicationAccount, CommunicationAccountAssignment, CompanyMembership,
    CompanyRole, MembershipRoleAssignment,
)
from apps.tenancy.services.access import active_membership_for_user, default_company_for_user
from apps.tenancy.services.authorization import bump_authorization_version, permission_scope_for_membership
from apps.tenancy.services.enrollment_service import CompanyEnrollmentService
from apps.tenancy.services import user_admin
from apps.tenancy.services.ownership import active_owner_count, is_owner


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def company_users_view(request):
    company = default_company_for_user(request.user)
    denied = _denied(request, 'users.memberships.view' if request.method == 'GET' else 'users.memberships.manage')
    if denied:
        return denied
    if request.method == 'POST':
        roles = {role.key: role for role in CompanyRole.objects.filter(company=company, is_active=True)}
        if 'user' not in roles:
            return Response({'detail': 'Default company roles are not initialized.'}, status=status.HTTP_409_CONFLICT)
        email = str(request.data.get('email') or '').strip()
        username = str(request.data.get('username') or '').strip()
        password = request.data.get('password') or ''
        try:
            result = CompanyEnrollmentService().create_company_user(
                company=company,
                email=email,
                username=username,
                password=password,
                role_key='user',
                assigned_by=request.user,
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        membership = CompanyMembership.objects.select_related('user').get(pk=result.membership_id)
        role_ids = request.data.get('role_ids') or [roles['user'].pk]
        error = _replace_roles(request, membership, role_ids)
        if error:
            return error
        _audit(company, request.user, 'membership.created', membership=membership, after=_membership_payload(membership))
        return Response(_membership_payload(membership), status=status.HTTP_201_CREATED)
    memberships = CompanyMembership.objects.filter(
        company=company, removed_at__isnull=True,
    ).select_related('user').order_by('user__username')
    return Response([_membership_payload(item) for item in memberships])


@transaction.atomic
def _replace_roles(request, membership, role_ids):
    if not isinstance(role_ids, list) or not role_ids:
        return Response({'detail': 'At least one role is required.'}, status=status.HTTP_400_BAD_REQUEST)
    roles = list(CompanyRole.objects.filter(company=membership.company, is_active=True, pk__in=role_ids))
    if len(roles) != len(set(role_ids)):
        return Response({'detail': 'One or more roles were not found.'}, status=status.HTTP_400_BAD_REQUEST)
    actor_membership = active_membership_for_user(request.user)
    changes_owner = any(role.is_owner_role for role in roles) or is_owner(membership)
    if changes_owner and not is_owner(actor_membership):
        return Response({'detail': 'Only an Owner can assign or remove the Owner role.'}, status=status.HTTP_403_FORBIDDEN)
    removing_owner = is_owner(membership) and not any(role.is_owner_role for role in roles)
    if removing_owner and membership.is_active and active_owner_count(membership.company) <= 1:
        return Response({'detail': 'A company must retain an active Owner.'}, status=status.HTTP_400_BAD_REQUEST)
    membership.role_assignments.all().delete()
    MembershipRoleAssignment.objects.bulk_create([
        MembershipRoleAssignment(
            company=membership.company, membership=membership, role=role,
            source=MembershipRoleAssignment.SOURCE_MANUAL, assigned_by=request.user,
        ) for role in roles
    ])
    bump_authorization_version(membership)
    return None


def _actor(request):
    return user_admin.Actor(user=request.user, membership=active_membership_for_user(request.user))


def _admin_error(exc):
    return Response({'detail': str(exc)}, status=exc.status)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def company_password_rules_view(request):
    denied = _denied(request, 'users.memberships.manage')
    if denied:
        return denied
    return Response({'rules': user_admin.password_rules()})


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def company_user_detail_view(request, membership_id):
    company = default_company_for_user(request.user)
    denied = _denied(request, 'users.memberships.manage')
    if denied:
        return denied
    membership = CompanyMembership.objects.select_for_update().select_related('user').filter(
        company=company, pk=membership_id,
    ).first()
    if not membership:
        return Response({'detail': 'Membership not found.'}, status=status.HTTP_404_NOT_FOUND)
    if request.method == 'DELETE':
        before = _membership_payload(membership)
        try:
            old = user_admin.remove_user(_actor(request), membership)
        except user_admin.UserAdminError as exc:
            return _admin_error(exc)
        _audit(
            company, request.user, 'membership.removed', membership=membership,
            before={**before, 'user': {**before['user'], **old}}, after=_membership_payload(membership),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
    if membership.removed_at:
        return Response({'detail': 'This user has been removed.'}, status=status.HTTP_409_CONFLICT)
    before = _membership_payload(membership)
    if 'username' in request.data:
        try:
            user_admin.change_username(_actor(request), membership, request.data.get('username'))
        except user_admin.UserAdminError as exc:
            transaction.set_rollback(True)
            return _admin_error(exc)
    if 'role_ids' in request.data:
        error = _replace_roles(request, membership, request.data['role_ids'])
        if error:
            transaction.set_rollback(True)
            return error
    if 'is_active' in request.data:
        active = request.data['is_active'] in (True, 1, '1', 'true')
        if not active and membership.is_active and is_owner(membership) and active_owner_count(company) <= 1:
            transaction.set_rollback(True)
            return Response({'detail': 'A company must retain an active Owner.'}, status=status.HTTP_400_BAD_REQUEST)
        membership.is_active = active
        membership.save(update_fields=['is_active'])
        bump_authorization_version(membership)
    _audit(company, request.user, 'membership.updated', membership=membership, before=before, after=_membership_payload(membership))
    return Response(_membership_payload(membership))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def company_user_password_view(request, membership_id):
    company = default_company_for_user(request.user)
    denied = _denied(request, 'users.memberships.manage')
    if denied:
        return denied
    membership = CompanyMembership.objects.select_for_update().select_related('user').filter(
        company=company, pk=membership_id,
    ).first()
    if not membership:
        return Response({'detail': 'Membership not found.'}, status=status.HTTP_404_NOT_FOUND)
    try:
        user_admin.set_password(_actor(request), membership, request.data.get('password') or '')
    except user_admin.UserAdminError as exc:
        return _admin_error(exc)
    if membership.user_id == request.user.pk:
        # Keep the admin signed in after changing their own password.
        update_session_auth_hash(request, membership.user)
    # The password itself is never written to the audit log.
    _audit(company, request.user, 'membership.password_set', membership=membership)
    return Response({'detail': f'Password changed for {membership.user.username}.'})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def company_communication_accounts_view(request):
    company = default_company_for_user(request.user)
    denied = _denied(request, 'users.memberships.view')
    if denied:
        return denied
    accounts = CommunicationAccount.objects.filter(company=company).select_related(
        'provider', 'whatsapp_account', 'whatsapp_account__owner',
    ).prefetch_related('endpoints', 'user_assignments__membership').order_by('name', 'id')
    rows = []
    for account in accounts:
        whatsapp = getattr(account, 'whatsapp_account', None)
        # Telegram and email accounts have no WhatsApp row: their identity is the primary
        # endpoint (email address or @handle) and their owner is the owner assignment.
        endpoint = next((item for item in account.endpoints.all() if item.is_primary and item.is_active), None)
        owner_assignment = next((
            item for item in account.user_assignments.all()
            if item.is_active and item.access_level == CommunicationAccountAssignment.ACCESS_OWNER
        ), None)
        rows.append({
            'id': account.pk,
            'name': account.name,
            'channel': account.channel,
            'is_active': account.is_active,
            'provider': account.provider.name,
            'whatsapp_account_id': whatsapp.pk if whatsapp else None,
            'display_name': (whatsapp.display_name if whatsapp else '') or account.name,
            'phone_number': whatsapp.phone_number if whatsapp else '',
            'identity': (whatsapp.phone_number if whatsapp else '') or (endpoint.value if endpoint else ''),
            'owner_user_id': whatsapp.owner_id if whatsapp else (
                owner_assignment.membership.user_id if owner_assignment else None
            ),
        })
    return Response(rows)


@api_view(['PUT'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def company_user_communication_accounts_view(request, membership_id):
    company = default_company_for_user(request.user)
    denied = _denied(request, 'users.memberships.manage')
    if denied:
        return denied
    membership = CompanyMembership.objects.select_for_update().select_related('user').filter(
        company=company, pk=membership_id,
    ).first()
    if not membership:
        return Response({'detail': 'Membership not found.'}, status=status.HTTP_404_NOT_FOUND)

    requested_ids = request.data.get('communication_account_ids')
    if not isinstance(requested_ids, list):
        return Response(
            {'detail': 'communication_account_ids must be a list.'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        requested_ids = {int(value) for value in requested_ids}
    except (TypeError, ValueError):
        return Response({'detail': 'Account IDs must be integers.'}, status=status.HTTP_400_BAD_REQUEST)

    company_ids = set(CommunicationAccount.objects.filter(
        company=company, pk__in=requested_ids,
    ).values_list('pk', flat=True))
    if company_ids != requested_ids:
        return Response({'detail': 'One or more accounts were not found.'}, status=status.HTTP_400_BAD_REQUEST)

    # Owners keep their accounts: WhatsApp accounts record the owner on the account itself,
    # other channels (Telegram, email) only through the owner assignment made at connection.
    owner_ids = set(CommunicationAccount.objects.filter(
        company=company, whatsapp_account__owner_id=membership.user_id,
    ).values_list('pk', flat=True)) | set(CommunicationAccountAssignment.objects.filter(
        company=company, membership=membership, is_active=True,
        access_level=CommunicationAccountAssignment.ACCESS_OWNER,
    ).values_list('communication_account_id', flat=True))
    selected_ids = requested_ids | owner_ids
    before = _membership_payload(membership)
    CommunicationAccountAssignment.objects.filter(
        company=company, membership=membership,
    ).exclude(communication_account_id__in=selected_ids).update(is_active=False)

    for account_id in selected_ids:
        access_level = (
            CommunicationAccountAssignment.ACCESS_OWNER
            if account_id in owner_ids else CommunicationAccountAssignment.ACCESS_MEMBER
        )
        CommunicationAccountAssignment.objects.update_or_create(
            company=company,
            membership=membership,
            communication_account_id=account_id,
            defaults={
                'access_level': access_level,
                'is_active': True,
                'assigned_by': request.user,
            },
        )
    bump_authorization_version(membership)
    after = _membership_payload(membership)
    _audit(
        company, request.user, 'membership.communication_accounts.updated',
        membership=membership, before=before, after=after,
    )
    after['account_access_scope'] = permission_scope_for_membership(
        membership, 'conversations.accounts.view',
    )
    return Response(after)
