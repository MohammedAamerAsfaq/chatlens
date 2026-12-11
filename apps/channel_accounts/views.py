from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.http import HttpResponseRedirect
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.channel_accounts import services
from apps.channel_accounts.connectors import email as email_connector
from apps.channel_accounts.connectors import telegram as telegram_connector
from apps.channel_accounts.connectors.errors import ConnectorError
from apps.channel_accounts.models import EmailAccount, TelegramAccount
from apps.channel_accounts.serializers import (
    ImapConnectSerializer, OAuthStartSerializer, RenameSerializer, TelegramBotSerializer, TelegramCodeSerializer,
    TelegramPasswordSerializer, TelegramUserSerializer, email_payload, telegram_payload,
)
from apps.tenancy.services import secret_box
from apps.tenancy.services.access import default_company_for_user, visible_accounts_queryset
from apps.tenancy.services.authorization import permission_scope

VIEW = 'conversations.accounts.view'
MANAGE = 'conversations.accounts.manage'
OAUTH_STATE_SALT = 'channel-accounts.oauth'
OAUTH_STATE_MAX_AGE = 600


# ── helpers ──────────────────────────────────────────────────────────────────

def _forbidden():
    return Response({'detail': 'You do not have permission to perform this action.'}, status=status.HTTP_403_FORBIDDEN)


def _company_or_error(request, permission_code):
    if not permission_scope(request.user, permission_code):
        return None, _forbidden()
    company = default_company_for_user(request.user)
    if not company:
        return None, Response({'detail': 'No active company is selected.'}, status=status.HTTP_404_NOT_FOUND)
    return company, None


def _account(request, model, pk, permission_code):
    return visible_accounts_queryset(
        request.user, model.objects.select_related('communication_account'), permission_code=permission_code,
    ).filter(pk=pk).first()


def _error(exc):
    body = {'detail': exc.detail, 'code': exc.code}
    if exc.field:
        body['field'] = exc.field
    return Response(body, status=status.HTTP_400_BAD_REQUEST)


def _secret_error(exc):
    return Response({'detail': str(exc), 'code': 'secrets_not_configured'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)


def _duplicate(exc):
    return Response({'detail': exc.detail, 'code': 'duplicate'}, status=status.HTTP_409_CONFLICT)


def _run(action):
    """Run a connector-backed action and turn its failures into clear API errors."""
    try:
        return action()
    except ConnectorError as exc:
        return _error(exc)
    except secret_box.SecretBoxError as exc:
        return _secret_error(exc)
    except services.DuplicateAccountError as exc:
        return _duplicate(exc)


def _rename(account, request, payload):
    serializer = RenameSerializer(data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    communication = account.communication_account
    fields = []
    if 'name' in serializer.validated_data:
        communication.name = serializer.validated_data['name']
        fields.append('name')
    if 'is_active' in serializer.validated_data:
        communication.is_active = serializer.validated_data['is_active']
        fields.append('is_active')
    if fields:
        communication.save(update_fields=[*fields, 'updated_at'])
    return Response(payload(account))


def _detail(request, model, pk, payload):
    if request.method == 'GET':
        account = _account(request, model, pk, VIEW)
        if not account:
            return Response({'detail': 'Account not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(payload(account))
    if not permission_scope(request.user, MANAGE):
        return _forbidden()
    account = _account(request, model, pk, MANAGE)
    if not account:
        return Response({'detail': 'Account not found.'}, status=status.HTTP_404_NOT_FOUND)
    if request.method == 'PATCH':
        return _rename(account, request, payload)
    warning = services.remove_account(account)
    return Response({'removed': True, 'warning': warning})


def _test(request, model, pk, payload):
    if not permission_scope(request.user, MANAGE):
        return _forbidden()
    account = _account(request, model, pk, MANAGE)
    if not account:
        return Response({'detail': 'Account not found.'}, status=status.HTTP_404_NOT_FOUND)
    ok, detail = services.test_account(account)
    return Response({'ok': ok, 'detail': detail, 'account': payload(account)})


# ── Telegram ─────────────────────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def telegram_options_view(request):
    return Response({
        'secrets_configured': secret_box.is_configured(),
        'personal_login_configured': telegram_connector.personal_login_configured(),
    })


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def telegram_accounts_view(request):
    if request.method == 'GET':
        if not permission_scope(request.user, VIEW):
            return _forbidden()
        accounts = visible_accounts_queryset(request.user, TelegramAccount.objects.select_related('communication_account'))
        return Response([telegram_payload(account) for account in accounts])

    company, error = _company_or_error(request, MANAGE)
    if error:
        return error
    if request.data.get('connection_type') == TelegramAccount.TYPE_BOT:
        serializer = TelegramBotSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        result = _run(lambda: services.connect_telegram_bot(
            company=company, user=request.user, name=data.get('name', ''), bot_token=data['bot_token'],
        ))
    else:
        serializer = TelegramUserSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        result = _run(lambda: services.start_telegram_login(
            company=company, user=request.user, name=data.get('name', ''), phone_number=data['phone_number'],
        ))
    if isinstance(result, Response):
        return result
    return Response(telegram_payload(result), status=status.HTTP_201_CREATED)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def telegram_account_detail_view(request, pk):
    return _detail(request, TelegramAccount, pk, telegram_payload)


def _telegram_step(request, pk, step, serializer_class=None):
    # Authorization comes before input validation, so a caller without access learns nothing.
    if not permission_scope(request.user, MANAGE):
        return _forbidden()
    account = _account(request, TelegramAccount, pk, MANAGE)
    if not account:
        return Response({'detail': 'Account not found.'}, status=status.HTTP_404_NOT_FOUND)
    data = {}
    if serializer_class:
        serializer = serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
    result = _run(lambda: step(account, data))
    return result if isinstance(result, Response) else Response(telegram_payload(result))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def telegram_code_view(request, pk):
    return _telegram_step(
        request, pk, lambda account, data: services.submit_telegram_code(account, data['code']), TelegramCodeSerializer,
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def telegram_resend_code_view(request, pk):
    return _telegram_step(request, pk, lambda account, data: services.resend_telegram_code(account))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def telegram_password_view(request, pk):
    return _telegram_step(
        request, pk, lambda account, data: services.submit_telegram_password(account, data['password']),
        TelegramPasswordSerializer,
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def telegram_test_view(request, pk):
    return _test(request, TelegramAccount, pk, telegram_payload)


# ── Email ────────────────────────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def email_options_view(request):
    return Response({
        'secrets_configured': secret_box.is_configured(),
        'providers': {key: provider.configured() for key, provider in email_connector.OAUTH_PROVIDERS.items()},
        'redirect_uris': {key: _redirect_uri(request, key) for key in email_connector.OAUTH_PROVIDERS},
    })


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def email_accounts_view(request):
    if request.method == 'GET':
        if not permission_scope(request.user, VIEW):
            return _forbidden()
        accounts = visible_accounts_queryset(request.user, EmailAccount.objects.select_related('communication_account'))
        return Response([email_payload(account) for account in accounts])

    company, error = _company_or_error(request, MANAGE)
    if error:
        return error
    serializer = ImapConnectSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    result = _run(lambda: services.connect_imap(
        company=company, user=request.user, name=data.get('name', ''), email_address=data['email_address'],
        username=data.get('username', ''), password=data['password'],
        imap=email_connector.MailServer(data['imap_host'], data['imap_port'], data['imap_security']),
        smtp=email_connector.MailServer(data['smtp_host'], data['smtp_port'], data['smtp_security']),
    ))
    if isinstance(result, Response):
        return result
    return Response(email_payload(result), status=status.HTTP_201_CREATED)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def email_account_detail_view(request, pk):
    return _detail(request, EmailAccount, pk, email_payload)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def email_test_view(request, pk):
    return _test(request, EmailAccount, pk, email_payload)


def _redirect_uri(request, provider_key):
    path = f'/api/email-accounts/oauth/{provider_key}/callback/'
    base = settings.PUBLIC_BASE_URL
    return f'{base}{path}' if base else request.build_absolute_uri(path)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def email_oauth_start_view(request):
    company, error = _company_or_error(request, MANAGE)
    if error:
        return error
    serializer = OAuthStartSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    provider = email_connector.OAUTH_PROVIDERS[serializer.validated_data['provider']]
    if not secret_box.is_configured():
        return _secret_error(secret_box.SecretBoxError(
            'CHANNEL_SECRETS_KEY is not set on the server, so account credentials cannot be stored safely.',
        ))
    state = signing.dumps({
        'company': company.pk, 'user': request.user.pk, 'provider': provider.key,
        'name': serializer.validated_data.get('name', ''),
    }, salt=OAUTH_STATE_SALT)
    try:
        url = provider.authorization_url(_redirect_uri(request, provider.key), state)
    except ConnectorError as exc:
        return _error(exc)
    return Response({'authorization_url': url})


def _back_to_inbox(**params):
    return HttpResponseRedirect('/inbox/email/accounts?' + urlencode(params))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def email_oauth_callback_view(request, provider_key):
    provider = email_connector.OAUTH_PROVIDERS.get(provider_key)
    if not provider:
        return _back_to_inbox(error='Unknown sign-in provider.')
    if request.query_params.get('error'):
        reason = request.query_params.get('error_description') or request.query_params['error']
        return _back_to_inbox(error=f'{provider.label} sign-in was not completed: {reason}')
    try:
        state = signing.loads(request.query_params.get('state', ''), salt=OAUTH_STATE_SALT, max_age=OAUTH_STATE_MAX_AGE)
    except signing.SignatureExpired:
        return _back_to_inbox(error='The sign-in took too long. Please start again.')
    except signing.BadSignature:
        return _back_to_inbox(error='The sign-in response could not be verified. Please start again.')
    company = default_company_for_user(request.user)
    if (
        state.get('provider') != provider.key or state.get('user') != request.user.pk
        or not company or state.get('company') != company.pk
    ):
        return _back_to_inbox(error='This sign-in was started by another user or company. Please start again.')
    if not permission_scope(request.user, MANAGE):
        return _back_to_inbox(error='You do not have permission to connect email accounts.')
    code = request.query_params.get('code')
    if not code:
        return _back_to_inbox(error=f'{provider.label} did not return a sign-in code.')
    try:
        account = services.connect_oauth_mailbox(
            company=company, user=request.user, provider=provider, name=state.get('name', ''),
            code=code, redirect_uri=_redirect_uri(request, provider.key),
        )
    except (ConnectorError, services.DuplicateAccountError) as exc:
        return _back_to_inbox(error=exc.detail)
    except secret_box.SecretBoxError as exc:
        return _back_to_inbox(error=str(exc))
    return _back_to_inbox(connected=account.pk)
