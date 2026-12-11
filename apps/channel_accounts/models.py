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


class TelegramSyncState(models.TextChoices):
    IDLE = 'idle', 'Not started'
    IMPORTING = 'importing', 'Importing recent history'
    LIVE = 'live', 'Live'
    ERROR = 'error', 'Listener error'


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
    # Written only by the Telegram listener service (run_telegram_listener), which owns the
    # live connection for personal accounts.
    sync_state = models.CharField(max_length=20, choices=TelegramSyncState.choices, default=TelegramSyncState.IDLE)
    history_imported_at = models.DateTimeField(null=True, blank=True)
    listener_heartbeat_at = models.DateTimeField(null=True, blank=True)
    listener_error = models.TextField(blank=True)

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


class TelegramChat(models.Model):
    """A private chat or group of a personal Telegram account. Broadcast channels are not synced."""
    TYPE_PRIVATE = 'private'
    TYPE_GROUP = 'group'
    CHAT_TYPES = [(TYPE_PRIVATE, 'Private'), (TYPE_GROUP, 'Group')]

    account = models.ForeignKey(TelegramAccount, on_delete=models.CASCADE, related_name='chats')
    # Telethon's "marked" peer id: users positive, basic groups -id, supergroups -100id.
    peer_id = models.BigIntegerField()
    # Needed to address users and supergroups without Telethon's in-memory entity cache
    # (the session is a StringSession, which keeps no entities across listener restarts).
    access_hash = models.BigIntegerField(null=True, blank=True)
    chat_type = models.CharField(max_length=10, choices=CHAT_TYPES)
    title = models.CharField(max_length=255, blank=True)
    username = models.CharField(max_length=100, blank=True)
    last_message_at = models.DateTimeField(null=True, blank=True)
    last_message_preview = models.CharField(max_length=255, blank=True)
    unread_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'channel_telegram_chat'
        ordering = ['-last_message_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['account', 'peer_id'], name='unique_telegram_chat_peer')]
        indexes = [models.Index(fields=['account', '-last_message_at'], name='tgchat_account_last_idx')]

    def __str__(self):
        return self.title or str(self.peer_id)


class TelegramMessage(models.Model):
    DIRECTION_INBOUND = 'inbound'
    DIRECTION_OUTBOUND = 'outbound'
    DIRECTIONS = [(DIRECTION_INBOUND, 'Inbound'), (DIRECTION_OUTBOUND, 'Outbound')]
    MESSAGE_TYPES = [(value, value.title()) for value in (
        'text', 'photo', 'video', 'voice', 'audio', 'document', 'sticker', 'location', 'contact', 'other',
    )]
    SEND_PENDING = 'pending'
    SEND_SENT = 'sent'
    SEND_FAILED = 'failed'
    SEND_STATUSES = [('', 'Not sent from ChatLens'), (SEND_PENDING, 'Sending'), (SEND_SENT, 'Sent'), (SEND_FAILED, 'Failed')]

    account = models.ForeignKey(TelegramAccount, on_delete=models.CASCADE, related_name='messages')
    chat = models.ForeignKey(TelegramChat, on_delete=models.CASCADE, related_name='messages')
    # Null only while a reply typed in ChatLens is still waiting to be sent.
    telegram_message_id = models.BigIntegerField(null=True, blank=True)
    direction = models.CharField(max_length=10, choices=DIRECTIONS)
    sender_id = models.BigIntegerField(null=True, blank=True)
    sender_name = models.CharField(max_length=255, blank=True)
    sender_username = models.CharField(max_length=100, blank=True)
    text = models.TextField(blank=True)
    message_type = models.CharField(max_length=20, choices=MESSAGE_TYPES, default='text')
    media_file_name = models.CharField(max_length=255, blank=True)
    reply_to_message_id = models.BigIntegerField(null=True, blank=True)
    message_time = models.DateTimeField()
    edited_at = models.DateTimeField(null=True, blank=True)
    is_deleted = models.BooleanField(default=False)
    send_status = models.CharField(max_length=10, choices=SEND_STATUSES, blank=True, default='')
    send_error = models.TextField(blank=True)
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'channel_telegram_message'
        ordering = ['message_time', 'pk']
        constraints = [
            models.UniqueConstraint(
                fields=['chat', 'telegram_message_id'], name='unique_telegram_message_id',
                condition=models.Q(telegram_message_id__isnull=False),
            ),
        ]
        indexes = [
            models.Index(fields=['chat', 'message_time'], name='tgmsg_chat_time_idx'),
            models.Index(fields=['account', 'send_status'], name='tgmsg_account_send_idx'),
        ]

    def __str__(self):
        return f'{self.chat_id}:{self.telegram_message_id} {self.direction}'
