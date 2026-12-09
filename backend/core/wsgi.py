"""Punto de entrada WSGI (gunicorn en producción).

Las rutas se cargan al arrancar el proceso, no en la primera petición: con ellas se importa el PLN
(spaCy + EntityRuler, ~1,3 s). Así el primer paciente que escribe no paga ese tiempo (RNF02).
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

application = get_wsgi_application()

from core.warmup import warm_up  # noqa: E402

warm_up()
