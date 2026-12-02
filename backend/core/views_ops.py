"""Operación en producción: comprobación de salud y tareas programadas por HTTP.

En Render (plan gratuito) no hay cron ni procesos de fondo. Un cron externo (p. ej. cron-job.org)
llama cada 15 minutos a POST /api/internal/run-jobs/ con la cabecera X-Cron-Secret: hace lo mismo que
el contenedor «scheduler» de Docker y, de paso, mantiene despierto el servicio y activa la base.
"""
import hmac
import logging
import threading

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.db import close_old_connections
from django.http import Http404
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

logger = logging.getLogger(__name__)

JOBS = ('send_reminders', 'send_daily_agenda', 'generate_daily_summaries')
LOCK_KEY = 'run-jobs-lock'
LOCK_SECONDS = 600
# En las pruebas el trabajo corre en el mismo hilo.
RUN_IN_BACKGROUND = True


def run_jobs():
    try:
        for name in JOBS:
            try:
                call_command(name)
            except Exception:
                logger.exception('La tarea programada %s falló.', name)
    finally:
        close_old_connections()
        cache.delete(LOCK_KEY)


class HealthView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({'ok': True})


class RunJobsView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        secret = settings.CRON_SECRET
        if not secret:
            raise Http404
        given = request.headers.get('X-Cron-Secret', '')
        if not hmac.compare_digest(given.encode(), secret.encode()):
            return Response({'detail': 'No autorizado.'}, status=403)
        # Si la ejecución anterior sigue en marcha, no se lanza otra encima.
        if not cache.add(LOCK_KEY, 1, LOCK_SECONDS):
            return Response({'started': False}, status=202)
        if RUN_IN_BACKGROUND:
            threading.Thread(target=run_jobs, daemon=True).start()
        else:
            run_jobs()
        return Response({'started': True}, status=202)
