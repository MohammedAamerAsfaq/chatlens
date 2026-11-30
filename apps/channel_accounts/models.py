"""Telegram and email accounts a company connects to ChatLens.

Each is company-owned through a 1:1 CommunicationAccount (see docs/Tenant Account Model
Plan.md section 4.7), like WhatsAppAccount. Credentials live only in `encrypted_secret`,
encrypted with apps.tenancy.services.secret_box, and are never returned by the API.
"""
from django.conf import settings
from django.db import models


class ChannelAccountStatus(models.TextChoices):
    PENDING_CODE = 'pending_code', 'Waiting for login code'
    PENDING_PASSWORD = 'pending_password', 'Waiting for 2FA password'
    CONNECTED = 'connected', 'Connected'
    ERROR = 'error', 'Needs attention'


class ChannelAccountBase(models.Model):
    status = models.CharField(max_length=20, choices=ChannelAccountStatus.choices, default=ChannelAccountStatus.CONNECTED)
    last_error = models.TextField(blank=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    encrypted_secret = models.TextField(blank=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    @property
    def company_id(self):
        return self.communication_account.company_id


class TelegramAccount(ChannelAccountBase):
    TYPE_USER = 'user'
    TYPE_BOT = 'bot'
    CONNECTION_TYPES = [(TYPE_USER, 'Personal account'), (TYPE_BOT, 'Bot')]

    communication_account = models.OneToOneField(
        'tenancy.CommunicationAccount', on_delete=models.CASCADE, related_name='telegram_account',
    )
    connection_type = models.CharField(max_length=10, choices=CONNECTION_TYPES)
    display_name = models.CharField(max_length=255, blank=True)
    username = models.CharField(max_length=100, blank=True)
    telegram_id = models.BigIntegerField(null=True, blank=True)
    phone_number = models.CharField(max_length=50, blank=True)
    # Personal login only: Telegram's handle for the code it sent, needed to finish sign-in.
    pending_code_hash = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        db_table = 'channel_telegram_account'
        ordering = ['communication_account__name', 'pk']

    def __str__(self):
        return f'{self.communication_account.name} [telegram {self.connection_type}]'


class EmailAccount(ChannelAccountBase):
    AUTH_IMAP = 'imap'
    AUTH_GMAIL = 'gmail_oauth'
    AUTH_MICROSOFT = 'microsoft_oauth'
    AUTH_TYPES = [(AUTH_IMAP, 'IMAP / SMTP'), (AUTH_GMAIL, 'Google'), (AUTH_MICROSOFT, 'Microsoft 365')]
    SECURITY_CHOICES = [('ssl', 'SSL/TLS'), ('starttls', 'STARTTLS'), ('none', 'None')]

    communication_account = models.OneToOneField(
        'tenancy.CommunicationAccount', on_delete=models.CASCADE, related_name='email_account',
    )
    auth_type = models.CharField(max_length=20, choices=AUTH_TYPES)
    email_address = models.EmailField(max_length=254)
    display_name = models.CharField(max_length=255, blank=True)
    imap_host = models.CharField(max_length=255, blank=True)
    imap_port = models.PositiveIntegerField(null=True, blank=True)
    imap_security = models.CharField(max_length=10, choices=SECURITY_CHOICES, blank=True)
    smtp_host = models.CharField(max_length=255, blank=True)
    smtp_port = models.PositiveIntegerField(null=True, blank=True)
    smtp_security = models.CharField(max_length=10, choices=SECURITY_CHOICES, blank=True)
    username = models.CharField(max_length=254, blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'channel_email_account'
        ordering = ['communication_account__name', 'pk']

    def __str__(self):
        return f'{self.email_address} [{self.auth_type}]'
