from pathlib import Path
import os
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Load env file
CHATLENS_ENV_FILE = os.getenv('CHATLENS_ENV_FILE')
if CHATLENS_ENV_FILE:
    load_dotenv(CHATLENS_ENV_FILE)
elif (BASE_DIR / '.env.local_dev').exists():
    load_dotenv(BASE_DIR / '.env.local_dev')
else:
    load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.getenv('SECRET_KEY', 'django-insecure-change-me-in-production')

DEBUG = os.getenv('DEBUG', 'True').lower() == 'true'

ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')

CSRF_TRUSTED_ORIGINS = ['https://legendme.yourconnectivity.com:6789/', 'https://chatlens.yourconnectivity.com:6789/']

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    'rest_framework',

    'apps.tenancy',
    'apps.chatlens_core',
    'apps.whatsapp_bridge',
    'apps.message_intelligence',
    'apps.api',
    'apps.ai_providers',
    'apps.trading',
    'apps.real_estate',
    'apps.task_management',
    'apps.queue_management',
    'apps.clientpulse',
    'apps.integrations',
    'apps.apiconsumer',
    'apps.channel_accounts',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'apps.tenancy.middleware.ActiveCompanyMiddleware',
    'apps.tenancy.middleware.TenantRoleMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'

# --- Database ---
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.getenv('DB_NAME', 'chatlens'),
        'USER': os.getenv('DB_USER', 'postgres'),
        'PASSWORD': os.getenv('DB_PASSWORD', ''),
        'HOST': os.getenv('DB_HOST', 'localhost'),
        'PORT': os.getenv('DB_PORT', '5432'),
        'OPTIONS': {
            'options': '-c search_path=public',
        },
    }
}

# --- Password Validation ---
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# --- Internationalisation ---
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# --- Static / Media ---
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
FRONTEND_DEV_SERVER_URL = os.getenv('FRONTEND_DEV_SERVER_URL', '').rstrip('/')

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# --- Django REST Framework ---
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
}

# --- API consumer (external parties) ---
APICONSUMER_DEFAULT_RATE = os.getenv('APICONSUMER_DEFAULT_RATE', '60/min')

# --- Redis ---
REDIS_URL = os.getenv('REDIS_URL', 'redis://127.0.0.1:6379')

# --- Celery ---
CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL', REDIS_URL + '/0')
CELERY_RESULT_BACKEND = os.getenv('CELERY_RESULT_BACKEND', REDIS_URL + '/1')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE

# --- Cache ---
CACHE_ENABLED = os.getenv('CACHE_ENABLED', 'False').lower() == 'true'

if CACHE_ENABLED:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': REDIS_URL + '/2',
            'KEY_PREFIX': os.getenv('CACHE_KEY_PREFIX', 'chatlens:dev'),
            'TIMEOUT': int(os.getenv('CACHE_DEFAULT_TIMEOUT', '300')),
        }
    }
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        }
    }

# --- WhatsApp Node.js worker ---
WORKER_BASE_URL = os.getenv('WORKER_BASE_URL', 'http://localhost:3001')
# Path where the worker saves downloaded media files: whatsapp-worker/media/{session_id}/
WORKER_MEDIA_PATH = os.getenv('WORKER_MEDIA_PATH', str(BASE_DIR / 'whatsapp-worker' / 'media'))

# --- Internal API Token (Node.js worker authentication) ---
INTERNAL_API_TOKEN = os.getenv('INTERNAL_API_TOKEN', 'change-me-internal-token')
WHATSAPP_CAPACITY_MAX_AGE_SECONDS = int(os.getenv('WHATSAPP_CAPACITY_MAX_AGE_SECONDS', '300'))

# --- Telegram / email account connections (apps/channel_accounts) ---
# Fernet key that encrypts stored channel secrets (mailbox passwords, OAuth refresh tokens,
# Telegram sessions and bot tokens). Generate with:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Without it, connecting a Telegram or email account fails loudly instead of storing plaintext.
CHANNEL_SECRETS_KEY = os.getenv('CHANNEL_SECRETS_KEY', '')
# Telegram app credentials from my.telegram.org - needed only for personal-account logins.
TELEGRAM_API_ID = os.getenv('TELEGRAM_API_ID', '')
TELEGRAM_API_HASH = os.getenv('TELEGRAM_API_HASH', '')
# OAuth apps for "Sign in with Google / Microsoft" mailboxes. Redirect URIs to register:
#   <PUBLIC_BASE_URL>/api/email-accounts/oauth/gmail/callback/
#   <PUBLIC_BASE_URL>/api/email-accounts/oauth/microsoft/callback/
GOOGLE_OAUTH_CLIENT_ID = os.getenv('GOOGLE_OAUTH_CLIENT_ID', '')
GOOGLE_OAUTH_CLIENT_SECRET = os.getenv('GOOGLE_OAUTH_CLIENT_SECRET', '')
MS_OAUTH_CLIENT_ID = os.getenv('MS_OAUTH_CLIENT_ID', '')
MS_OAUTH_CLIENT_SECRET = os.getenv('MS_OAUTH_CLIENT_SECRET', '')
MS_OAUTH_TENANT = os.getenv('MS_OAUTH_TENANT', 'common')
# Public origin of this server, used to build OAuth redirect URIs (e.g. https://app.example.com).
# Empty means "use the host of the incoming request".
PUBLIC_BASE_URL = os.getenv('PUBLIC_BASE_URL', '').rstrip('/')

# --- Embeddings ---
EMBEDDING_DIMENSIONS = 512  # voyage-3-lite fixed output size
EMBEDDING_BATCH_SIZE = int(os.getenv('EMBEDDING_BATCH_SIZE', '128'))  # max texts per Voyage request

# --- BackgroundTask retention (apps/task_management maintenance.prune_background_tasks) ---
# Terminal rows older than these windows are deleted. Failed tasks get a longer window
# since they're worth keeping around for debugging; succeeded/cancelled ones are just
# routine noise (e.g. interval-scheduled scans that found nothing to do every run).
BACKGROUND_TASK_RETENTION_DAYS_SUCCEEDED = int(os.getenv('BACKGROUND_TASK_RETENTION_DAYS_SUCCEEDED', '7'))
BACKGROUND_TASK_RETENTION_DAYS_FAILED = int(os.getenv('BACKGROUND_TASK_RETENTION_DAYS_FAILED', '30'))

# --- Read-first controls (Phase 1: no sending) ---
SEND_MESSAGE_ENABLED = False
AUTO_REPLY_ENABLED = False
BULK_SEND_ENABLED = False

# --- Logging ---
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'level': 'DEBUG',
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'apps': {
            'handlers': ['console'],
            'level': 'DEBUG',
            'propagate': False,
        },
    },
}
