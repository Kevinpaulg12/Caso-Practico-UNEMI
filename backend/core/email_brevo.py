"""Envío de correo por la API HTTPS de Brevo.

El plan gratuito de Render bloquea el SMTP (puertos 25, 465 y 587), pero permite HTTPS. Este backend
sustituye al SMTP sin tocar el resto del sistema: todo sigue usando send_mail / EmailMessage.
Se activa con la variable BREVO_API_KEY (ver core/settings.py).
"""
import json
import logging
import urllib.error
import urllib.request
from email.utils import parseaddr

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

API_URL = 'https://api.brevo.com/v3/smtp/email'


def _contact(address):
    name, email = parseaddr(address)
    return {'email': email, **({'name': name} if name else {})}


def build_payload(message):
    """El cuerpo JSON que espera Brevo para un EmailMessage de Django."""
    payload = {
        'sender': _contact(message.from_email or settings.DEFAULT_FROM_EMAIL),
        'to': [_contact(address) for address in message.to],
        'subject': message.subject,
        'textContent': message.body or ' ',
    }
    if message.cc:
        payload['cc'] = [_contact(address) for address in message.cc]
    if message.bcc:
        payload['bcc'] = [_contact(address) for address in message.bcc]
    if message.reply_to:
        payload['replyTo'] = _contact(message.reply_to[0])
    html = next((content for content, mimetype in getattr(message, 'alternatives', []) if mimetype == 'text/html'), None)
    if html:
        payload['htmlContent'] = html
    return payload


class BrevoEmailBackend(BaseEmailBackend):
    def __init__(self, api_key=None, timeout=None, **kwargs):
        super().__init__(**kwargs)
        self.api_key = api_key or getattr(settings, 'BREVO_API_KEY', '')
        self.timeout = timeout or getattr(settings, 'EMAIL_TIMEOUT', 10)

    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            if not message.recipients():
                continue
            try:
                self._send(message)
                sent += 1
            except Exception:
                logger.exception('Brevo no pudo enviar el correo «%s».', message.subject)
                if not self.fail_silently:
                    raise
        return sent

    def _send(self, message):
        request = urllib.request.Request(
            API_URL,
            data=json.dumps(build_payload(message)).encode('utf-8'),
            headers={'api-key': self.api_key, 'Content-Type': 'application/json', 'Accept': 'application/json'},
            method='POST',
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                if response.status >= 300:
                    raise RuntimeError(f'Brevo respondió {response.status}')
        except urllib.error.HTTPError as error:
            detail = error.read().decode('utf-8', 'replace')[:300]
            raise RuntimeError(f'Brevo respondió {error.code}: {detail}') from error
