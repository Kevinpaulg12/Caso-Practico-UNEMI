"""Punto de entrada ASGI. Igual que en WSGI, las rutas y el PLN se cargan al arrancar."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

application = get_asgi_application()

from core.warmup import warm_up  # noqa: E402

warm_up()
