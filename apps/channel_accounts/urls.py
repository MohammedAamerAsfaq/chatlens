from django.urls import path

from apps.channel_accounts import inbox_views, views

urlpatterns = [
    path('telegram-accounts/', views.telegram_accounts_view, name='telegram-accounts'),
    path('telegram-accounts/options/', views.telegram_options_view, name='telegram-account-options'),
    path('telegram-accounts/<int:pk>/', views.telegram_account_detail_view, name='telegram-account-detail'),
    path('telegram-accounts/<int:pk>/code/', views.telegram_code_view, name='telegram-account-code'),
    path('telegram-accounts/<int:pk>/resend-code/', views.telegram_resend_code_view, name='telegram-account-resend-code'),
    path('telegram-accounts/<int:pk>/password/', views.telegram_password_view, name='telegram-account-password'),
    path('telegram-accounts/<int:pk>/test/', views.telegram_test_view, name='telegram-account-test'),
    path('telegram-inbox/chats/', inbox_views.chats_view, name='telegram-inbox-chats'),
    path('telegram-inbox/chats/<int:pk>/messages/', inbox_views.chat_messages_view, name='telegram-inbox-messages'),
    path('telegram-inbox/chats/<int:pk>/mark-read/', inbox_views.chat_mark_read_view, name='telegram-inbox-mark-read'),
    path('telegram-inbox/chats/<int:pk>/send/', inbox_views.chat_send_view, name='telegram-inbox-send'),
    path('telegram-inbox/messages/<int:pk>/retry/', inbox_views.message_retry_view, name='telegram-inbox-retry'),
    path('email-accounts/', views.email_accounts_view, name='email-accounts'),
    path('email-accounts/options/', views.email_options_view, name='email-account-options'),
    path('email-accounts/oauth/start/', views.email_oauth_start_view, name='email-account-oauth-start'),
    path('email-accounts/oauth/<str:provider_key>/callback/', views.email_oauth_callback_view, name='email-account-oauth-callback'),
    path('email-accounts/<int:pk>/', views.email_account_detail_view, name='email-account-detail'),
    path('email-accounts/<int:pk>/test/', views.email_test_view, name='email-account-test'),
]
