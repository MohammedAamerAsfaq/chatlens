from django.urls import path

from apps.channel_accounts import views

urlpatterns = [
    path('telegram-accounts/', views.telegram_accounts_view, name='telegram-accounts'),
    path('telegram-accounts/options/', views.telegram_options_view, name='telegram-account-options'),
    path('telegram-accounts/<int:pk>/', views.telegram_account_detail_view, name='telegram-account-detail'),
    path('telegram-accounts/<int:pk>/code/', views.telegram_code_view, name='telegram-account-code'),
    path('telegram-accounts/<int:pk>/resend-code/', views.telegram_resend_code_view, name='telegram-account-resend-code'),
    path('telegram-accounts/<int:pk>/password/', views.telegram_password_view, name='telegram-account-password'),
    path('telegram-accounts/<int:pk>/test/', views.telegram_test_view, name='telegram-account-test'),
    path('email-accounts/', views.email_accounts_view, name='email-accounts'),
    path('email-accounts/options/', views.email_options_view, name='email-account-options'),
    path('email-accounts/oauth/start/', views.email_oauth_start_view, name='email-account-oauth-start'),
    path('email-accounts/oauth/<str:provider_key>/callback/', views.email_oauth_callback_view, name='email-account-oauth-callback'),
    path('email-accounts/<int:pk>/', views.email_account_detail_view, name='email-account-detail'),
    path('email-accounts/<int:pk>/test/', views.email_test_view, name='email-account-test'),
]
