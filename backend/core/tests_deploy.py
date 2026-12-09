"""Piezas del despliegue en Render: correo por la API de Brevo, salud y tareas programadas por HTTP."""
import json
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives, send_mail
from django.test import SimpleTestCase, TestCase, override_settings

from core import views_ops
from core.email_brevo import BrevoEmailBackend, build_payload


def fake_response(status=201):
    response = MagicMock(status=status)
    response.__enter__.return_value = response
    return response


class TestSettingsTests(SimpleTestCase):
    def test_https_redirect_is_disabled_for_test_client(self):
        self.assertFalse(settings.SECURE_SSL_REDIRECT)


@override_settings(EMAIL_BACKEND='core.email_brevo.BrevoEmailBackend', BREVO_API_KEY='clave-de-prueba',
                   DEFAULT_FROM_EMAIL='DentalSense <alertas@clinica.ec>')
class BrevoBackendTests(SimpleTestCase):
    def test_sends_the_message_as_brevo_json(self):
        with patch('core.email_brevo.urllib.request.urlopen', return_value=fake_response()) as urlopen:
            sent = send_mail('Alerta roja', 'Ana reporta dolor 9/10', None, ['Laura <laura@clinica.ec>'])
        self.assertEqual(sent, 1)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, 'https://api.brevo.com/v3/smtp/email')
        self.assertEqual(request.get_header('Api-key'), 'clave-de-prueba')
        self.assertEqual(json.loads(request.data), {
            'sender': {'email': 'alertas@clinica.ec', 'name': 'DentalSense'},
            'to': [{'email': 'laura@clinica.ec', 'name': 'Laura'}],
            'subject': 'Alerta roja',
            'textContent': 'Ana reporta dolor 9/10',
        })

    def test_includes_html_copies_and_reply_to(self):
        message = EmailMultiAlternatives('Agenda', 'Texto', 'x@clinica.ec', ['a@b.ec'], cc=['c@b.ec'],
                                         bcc=['d@b.ec'], reply_to=['r@b.ec'])
        message.attach_alternative('<p>Texto</p>', 'text/html')
        payload = build_payload(message)
        self.assertEqual(payload['htmlContent'], '<p>Texto</p>')
        self.assertEqual((payload['cc'], payload['bcc'], payload['replyTo']),
                         ([{'email': 'c@b.ec'}], [{'email': 'd@b.ec'}], {'email': 'r@b.ec'}))

    def test_errors_raise_unless_fail_silently(self):
        with patch('core.email_brevo.urllib.request.urlopen', side_effect=OSError('sin red')):
            with self.assertRaises(OSError):
                BrevoEmailBackend().send_messages([EmailMultiAlternatives('x', 'y', None, ['a@b.ec'])])
            self.assertEqual(BrevoEmailBackend(fail_silently=True).send_messages([EmailMultiAlternatives('x', 'y', None, ['a@b.ec'])]), 0)


class OpsEndpointTests(TestCase):
    URL = '/api/internal/run-jobs/'

    def setUp(self):
        cache.delete(views_ops.LOCK_KEY)
        patcher = patch.object(views_ops, 'RUN_IN_BACKGROUND', False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_health_needs_no_login(self):
        self.assertEqual(self.client.get('/api/health/').json(), {'ok': True})

    @override_settings(CRON_SECRET='')
    def test_without_a_secret_the_endpoint_does_not_exist(self):
        self.assertEqual(self.client.post(self.URL).status_code, 404)

    @override_settings(CRON_SECRET='s3creto')
    def test_runs_the_scheduled_jobs_with_the_right_secret(self):
        self.assertEqual(self.client.post(self.URL, HTTP_X_CRON_SECRET='otro').status_code, 403)
        with patch.object(views_ops, 'call_command') as command:
            response = self.client.post(self.URL, HTTP_X_CRON_SECRET='s3creto')
        self.assertEqual((response.status_code, response.json()), (202, {'started': True}))
        self.assertEqual([call.args[0] for call in command.call_args_list],
                         ['send_reminders', 'send_daily_agenda', 'generate_daily_summaries'])
        # Una tarea que falla no detiene las demás ni deja el candado puesto.
        with patch.object(views_ops, 'call_command', side_effect=[RuntimeError('x'), None, None]) as command:
            self.client.post(self.URL, HTTP_X_CRON_SECRET='s3creto')
        self.assertEqual(command.call_count, 3)
        self.assertIsNone(cache.get(views_ops.LOCK_KEY))

    @override_settings(CRON_SECRET='s3creto')
    def test_does_not_overlap_a_run_in_progress(self):
        cache.add(views_ops.LOCK_KEY, 1, 60)
        with patch.object(views_ops, 'call_command') as command:
            response = self.client.post(self.URL, HTTP_X_CRON_SECRET='s3creto')
        self.assertEqual(response.json(), {'started': False})
        command.assert_not_called()
