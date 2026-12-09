"""Configuración para ejecutar las pruebas sin PostgreSQL ni datos reales.

Uso: python manage.py test --settings=core.settings_test
"""
import os

os.environ.setdefault('SECRET_KEY', 'solo-para-pruebas')

from .settings import *  # noqa: E402,F401,F403

SECURE_SSL_REDIRECT = False

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}
PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
REST_FRAMEWORK = {
    **REST_FRAMEWORK,  # noqa: F405
    'DEFAULT_THROTTLE_RATES': {
        'user': '100000/min', 'anon': '100000/min', 'login': '10000/min', 'assistant': '10000/min',
        'ai': '10000/min', 'reports': '10000/min',
    },
}
EMAIL_IN_BACKGROUND = False
# Sin caché de catálogos: cada prueba ve exactamente los datos que crea.
DATA_CACHE_SECONDS = 0
# Las pruebas nunca llaman al modelo real: las que prueban la IA simulan el cliente.
AI_ENABLED = False
AI_IN_BACKGROUND = False
# Sin collectstatic en las pruebas: los estáticos se sirven sin manifiesto.
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
