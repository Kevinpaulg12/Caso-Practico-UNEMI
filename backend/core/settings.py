from pathlib import Path
import environ
from corsheaders.defaults import default_headers
import os

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Inicializar django-environ
env = environ.Env(
    # Establecer valores por defecto y tipos
    DEBUG=(bool, False)
)

# En Docker, las variables ya están en el entorno gracias a docker-compose.yml.
# Sin embargo, esta línea lee un archivo .env si ejecutas el proyecto por fuera de Docker.
for env_file in (BASE_DIR / '.env', BASE_DIR.parent / '.env'):
    if env_file.exists():
        environ.Env.read_env(str(env_file))

# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/6.1/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
# SECURITY WARNING: don't run with debug turned on in production!
# Tomará el valor de la variable de entorno, y si no existe, será False.
DEBUG = env('DEBUG')

# La clave insegura solo se admite en desarrollo; fuera de él, SECRET_KEY es obligatoria.
SECRET_KEY = env('SECRET_KEY', default='django-insecure-solo-desarrollo') if DEBUG else env('SECRET_KEY')

# Cuando DEBUG es False en producción, necesitas definir los dominios permitidos
ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['localhost', '127.0.0.1', '[::1]'])


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Apps locales
    'users',
    'core',
    'medical_monitor',
    'corsheaders',  
    'rest_framework',
]

MIDDLEWARE = [
    # Mide cada petición (cabecera Server-Timing) y registra las lentas.
    'core.middleware.RequestTimingMiddleware',
    'django.middleware.security.SecurityMiddleware',
    # No-caché y CSP estricta en las respuestas de la API (datos de salud).
    'core.middleware.ApiSecurityHeadersMiddleware',
    # Sirve los estáticos del /admin en producción (Render no tiene un servidor web aparte).
    'whitenoise.middleware.WhiteNoiseMiddleware',
    # Comprime las respuestas JSON de más de 200 bytes (listados, historial, catálogo).
    'django.middleware.gzip.GZipMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'


# Database
# https://docs.djangoproject.com/en/6.1/ref/settings/#databases

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': env('DB_NAME', default='mi_base_datos'),
        'USER': env('DB_USER', default='admin'),
        'PASSWORD': env('DB_PASSWORD', default='admin_password'),
        'HOST': env('DB_HOST', default='localhost'), # 'db' en docker, 'localhost' si corres python puro
        'PORT': env('DB_PORT', default='5432'),
        # Reutiliza la conexión entre peticiones en lugar de abrir una nueva cada vez; en producción,
        # detrás de un pool (PgBouncer o el del proveedor), este valor se mantiene.
        'CONN_MAX_AGE': env.int('DB_CONN_MAX_AGE', default=60),
        'CONN_HEALTH_CHECKS': True,
        # Supabase exige SSL: en producción DB_SSLMODE=require. En local, «prefer» funciona con o sin SSL.
        'OPTIONS': {'sslmode': env('DB_SSLMODE', default='prefer')},
    }
}

# Caché: Redis si se define CACHE_URL (compartida entre instancias); si no, la memoria del proceso.
# También la usan los límites de uso (throttling) del inicio de sesión y de la IA.
CACHE_URL = env('CACHE_URL', default='')
if CACHE_URL:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': CACHE_URL,
            'KEY_PREFIX': 'dentalsense',
            # Un Redis lento o caído no debe colgar la petición.
            'OPTIONS': {'socket_connect_timeout': 1, 'socket_timeout': 1},
        }
    }
else:
    CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
# Tiempo de vida de los catálogos en caché (protocolos, guías de medicación, umbrales). 0 = sin caché.
DATA_CACHE_SECONDS = env.int('DATA_CACHE_SECONDS', default=600)
# Las peticiones que tardan más quedan registradas con su ruta y número de consultas.
SLOW_REQUEST_MS = env.int('SLOW_REQUEST_MS', default=800)


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = 'es'

TIME_ZONE = 'America/Guayaquil'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}


# Email
# https://docs.djangoproject.com/en/6.1/topics/email/#topic-email-configuration

# Con EMAIL_HOST se usa el SMTP institucional; sin él, los correos se muestran en la consola (desarrollo).
EMAIL_HOST = env('EMAIL_HOST', default='')
EMAIL_PORT = env.int('EMAIL_PORT', default=587)
EMAIL_HOST_USER = env('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = env('EMAIL_HOST_PASSWORD', default='')
EMAIL_USE_TLS = env.bool('EMAIL_USE_TLS', default=True)
EMAIL_USE_SSL = env.bool('EMAIL_USE_SSL', default=False)
# En Render (plan gratuito) el SMTP está bloqueado: con BREVO_API_KEY los correos salen por la API HTTPS de Brevo.
BREVO_API_KEY = env('BREVO_API_KEY', default='')
EMAIL_BACKEND = env('EMAIL_BACKEND', default=(
    'core.email_brevo.BrevoEmailBackend' if BREVO_API_KEY
    else 'django.core.mail.backends.smtp.EmailBackend' if EMAIL_HOST
    else 'django.core.mail.backends.console.EmailBackend'
))
EMAIL_IN_BACKGROUND = True
# Un servidor de correo que no responde no puede bloquear al sistema.
EMAIL_TIMEOUT = env.int('EMAIL_TIMEOUT', default=10)
DEFAULT_FROM_EMAIL = env('DEFAULT_FROM_EMAIL', default='alertas@dentalsense.example')
# Dirección del portal que se indica en los correos (credenciales, recordatorios).
PORTAL_URL = env('PORTAL_URL', default='http://localhost:5173').rstrip('/')

# IA generativa (asistente, resúmenes y explicaciones). El triaje no depende de ella: sin clave o con
# AI_ENABLED=False el sistema usa sus alternativas locales. Proveedor: Google Gemini (google-genai).
GEMINI_API_KEY = env('GEMINI_API_KEY', default='')
AI_ENABLED = env.bool('AI_ENABLED', default=bool(GEMINI_API_KEY))
# Flash-lite: el más rápido medido con la clave del proyecto (primer texto en ~1,6 s), adecuado para conversar.
AI_MODEL = env('AI_MODEL', default='gemini-3.5-flash-lite')
AI_TIMEOUT_SECONDS = env.float('AI_TIMEOUT_SECONDS', default=20.0)
# Opcional: tokens de razonamiento, solo en los modelos que lo admiten (vacío = lo decide el modelo).
# gemini-4-hydrogen no lo admite.
AI_THINKING_BUDGET = env.int('AI_THINKING_BUDGET', default=None)
# Al llegar una alerta roja se prepara un resumen para el odontólogo en segundo plano.
AI_SUMMARY_ON_ALERT = env.bool('AI_SUMMARY_ON_ALERT', default=True)
AI_IN_BACKGROUND = True

DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'
AUTH_USER_MODEL = 'users.User'
# Permitir que React (Vite) consuma la API
CORS_ALLOW_HEADERS = (*default_headers, 'x-background-request')

# En producción, la URL del frontend (p. ej. https://dentalsense.vercel.app), separadas por comas.
CORS_ALLOWED_ORIGINS = env.list('CORS_ALLOWED_ORIGINS', default=['http://localhost:5173'])
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=[])

# Tareas programadas por HTTP (cron externo): POST /api/internal/run-jobs/ con la cabecera X-Cron-Secret.
CRON_SECRET = env('CRON_SECRET', default='')

# Producción detrás del proxy HTTPS de Render.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = env.bool('SECURE_SSL_REDIRECT', default=True)
    # La comprobación de salud de Render entra por HTTP interno: no se redirige.
    SECURE_REDIRECT_EXEMPT = [r'^api/health/$']
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = env.int('SECURE_HSTS_SECONDS', default=3600)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool('SECURE_HSTS_INCLUDE_SUBDOMAINS', default=False)
    SECURE_CONTENT_TYPE_NOSNIFF = True

# Cabeceras de seguridad (en todos los entornos).
X_FRAME_OPTIONS = 'DENY'
SECURE_REFERRER_POLICY = 'same-origin'
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin'
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
# Ninguna petición de la API necesita cuerpos grandes: se rechazan antes de procesarlos.
DATA_UPLOAD_MAX_MEMORY_SIZE = env.int('DATA_UPLOAD_MAX_MEMORY_SIZE', default=1024 * 1024)
DATA_UPLOAD_MAX_NUMBER_FIELDS = 500

REST_FRAMEWORK = {
    # Todos los listados van paginados; el cliente puede pedir hasta 100 por página (?page_size=).
    'DEFAULT_PAGINATION_CLASS': 'core.pagination.StandardPagination',
    'PAGE_SIZE': 10,
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'users.authentication.IdleAwareJWTAuthentication',
    ),
    # Ahora TODO el sistema está bloqueado por defecto
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
        'users.permissions.TermsAccepted',
        'users.permissions.PasswordChangeCompleted',
    ],
    # Límite general por usuario (o por IP si no ha iniciado sesión): frena el abuso y la extracción masiva.
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.UserRateThrottle',
        'rest_framework.throttling.AnonRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'user': env('THROTTLE_USER', default='600/min'),
        'anon': env('THROTTLE_ANON', default='60/min'),
        'login': '10/min',
        # Acota el gasto en el modelo de lenguaje por usuario.
        'assistant': '30/min',
        'ai': '20/hour',
        # El PDF del informe es la petición más costosa del odontólogo.
        'reports': '30/hour',
    },
    # En producción la API solo responde JSON: sin la interfaz navegable de DRF.
    'DEFAULT_RENDERER_CLASSES': ['rest_framework.renderers.JSONRenderer'] + (
        ['rest_framework.renderers.BrowsableAPIRenderer'] if DEBUG else []
    ),
}

# Configuración de JWT (Opcional pero recomendada)
from datetime import timedelta
# RNF01: la sesión caduca tras este tiempo sin peticiones del usuario.
SESSION_IDLE_TIMEOUT_MINUTES = env.int('SESSION_IDLE_TIMEOUT_MINUTES', default=5)

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=SESSION_IDLE_TIMEOUT_MINUTES),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=1),
    'AUTH_HEADER_TYPES': ('Bearer',),
    # Cambiar la contraseña invalida los tokens emitidos antes.
    'CHECK_REVOKE_TOKEN': True,
}