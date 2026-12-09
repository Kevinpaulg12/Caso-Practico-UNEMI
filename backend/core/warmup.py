"""Calentamiento del proceso: lo costoso se hace una vez al arrancar, no en la petición de un usuario.

Medido con `measure_report_latency`: sin calentar, la primera petición de un paciente tardaba más de
2 s (importar el PLN, el backend de JWT con `cryptography` y el cliente de Redis); calentado, ~20 ms.
"""
import logging
import time

logger = logging.getLogger('dentalsense.performance')


def warm_up():
    """Carga rutas, vistas, PLN, verificación de tokens y la conexión a la caché."""
    started = time.perf_counter()
    try:
        from django.urls import get_resolver
        get_resolver().url_patterns  # noqa: B018 - importa todas las vistas (y con ellas el PLN)
        from medical_monitor.nlp import extract_entities
        extract_entities('Tengo un poco de dolor desde ayer')
        # Verificar un JWT importa `cryptography` (~0,3 s la primera vez).
        from rest_framework_simplejwt.state import token_backend  # noqa: F401
        from rest_framework_simplejwt.tokens import AccessToken  # noqa: F401
    except Exception:  # pragma: no cover - el arranque nunca debe fallar por el calentamiento
        logger.exception('No se pudo calentar el proceso')
        return
    try:
        # Abre la conexión a la caché (Redis), que usan los límites de uso en cada petición.
        from django.core.cache import cache
        cache.get('dentalsense:warmup')
    except Exception:  # pragma: no cover - una caché caída no impide arrancar
        logger.warning('La caché no respondió al arrancar')
    logger.info('Proceso listo en %.0f ms', (time.perf_counter() - started) * 1000)
