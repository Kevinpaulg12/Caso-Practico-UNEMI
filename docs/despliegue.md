# Despliegue gratuito de DentalSense

DentalSense se publica sin costo en tres servicios:

- **Vercel**, para el portal web: React y Vite, servidos como sitio estático.
- **Render**, para la API: Django, DRF y spaCy.
- **Supabase**, para la base de datos PostgreSQL.

Los correos salen por la API de **Brevo**. Un cron gratuito (**cron-job.org**) ejecuta las tareas programadas.

```
Navegador ──► Vercel (portal) ──HTTPS──► Render (API Django) ──► Supabase (PostgreSQL)
                                              │      ▲
                                              │      └── cron-job.org: POST /api/internal/run-jobs/ cada 15 min
                                              └──► Brevo (correo por HTTPS)
```

## Por qué esta combinación

| Parte | Servicio | Motivo |
|---|---|---|
| Portal | Vercel | Sitio estático con CDN; no se duerme. |
| API | Render | Ejecuta Django como un servidor normal: hilos de fondo para correos y la IA, y spaCy en memoria. En Vercel la API sería serverless: sin procesos de fondo y con límite de tamaño. |
| Base | Supabase | El Postgres gratuito de Render caduca; el de Supabase no. Tiene 500 MB. |
| Correo | Brevo (API) | Render gratis **bloquea SMTP** (puertos 25, 465 y 587). Brevo envía por HTTPS, hasta 300 correos al día. |
| Tareas | cron-job.org | Render gratis no tiene cron. Además, la llamada cada 15 min mantiene despierta la API y activa la base. |

## Lo que necesitas

- El repositorio en GitHub (`Caso-Practico-UNEMI`), con los cambios subidos a `main`.
- Cuentas gratuitas en Supabase, Render, Vercel, Brevo y cron-job.org. Puedes entrar con GitHub donde lo permitan.

---

## 1. Supabase (base de datos)

1. **New project**.
   - Nombre: `dentalsense`.
   - **Database password**: genera una y guárdala.
   - **Region**: `East US (North Virginia)`, la misma zona que Render.
2. Cuando termine de crearse, pulsa **Connect** y luego **Session pooler**. Anota:
   - Host: `aws-0-us-east-1.pooler.supabase.com` (o el que te muestre).
   - Puerto: `5432`.
   - Base: `postgres`.
   - Usuario: `postgres.<referencia-del-proyecto>`.

> Usa el **Session pooler**, no la conexión directa. La directa solo funciona por IPv6, que Render no admite.

## 2. Brevo (correo)

1. Crea la cuenta y entra en **Senders, Domains & Dedicated IPs → Senders → Add a sender**.
2. Verifica el correo remitente; Brevo te envía un código. Si tienes un dominio propio, verifícalo en **Domains**: los correos llegarán mejor que desde una dirección `@gmail.com`.
3. Ve a **SMTP & API → API Keys → Generate a new API key** y copia la clave (`xkeysib-...`).

## 3. Render (API)

1. **New → Blueprint** y conecta el repositorio. Render lee `render.yaml` y propone el servicio `dentalsense-api`.
2. Completa las variables marcadas como pendientes:

| Variable | Valor |
|---|---|
| `DB_HOST` | Host del Session pooler de Supabase |
| `DB_USER` | `postgres.<referencia>` |
| `DB_PASSWORD` | La contraseña de la base de Supabase |
| `ALLOWED_HOSTS` | `dentalsense-api.onrender.com` (el nombre que Render te asigne) |
| `CORS_ALLOWED_ORIGINS` | Por ahora `https://localhost`; lo cambias en el paso 5 |
| `CSRF_TRUSTED_ORIGINS` | Igual que la anterior |
| `PORTAL_URL` | Igual que la anterior |
| `BREVO_API_KEY` | La clave de Brevo |
| `DEFAULT_FROM_EMAIL` | `DentalSense <el-remitente-verificado@...>` |
| `GEMINI_API_KEY` | Tu clave de Google AI Studio (opcional) |
| `CRON_SECRET` | Una clave larga; genera una con `python -c "import secrets;print(secrets.token_urlsafe(32))"` |

`SECRET_KEY` la genera Render y `DEBUG` ya viene en `False`.

3. **Apply**. El primer despliegue tarda unos minutos: instala las dependencias y el modelo de spaCy, y al arrancar aplica todas las migraciones. Las migraciones crean los protocolos clínicos y el vademécum.
4. Comprueba que `https://dentalsense-api.onrender.com/api/health/` responde `{"ok": true}`.
5. Crea el administrador. El plan gratuito de Render no tiene Shell, así que se hace desde tu PC con Docker, apuntando a Supabase. Ejecuta esto en la raíz del repositorio (PowerShell; cambia los valores entre `< >`):
   ```powershell
   $db = @('-e','DB_HOST=<host-del-pooler>','-e','DB_PORT=5432','-e','DB_NAME=postgres','-e','DB_USER=postgres.<ref>','-e','DB_PASSWORD=<clave>','-e','DB_SSLMODE=require')
   docker compose run --rm @db backend python manage.py createsuperuser
   docker compose run --rm @db backend python manage.py shell -c "from users.models import User; User.objects.filter(username='<usuario>').update(role='ADM')"
   ```
   El segundo comando es necesario: `createsuperuser` crea la cuenta con el rol de paciente y el portal la trataría como tal.

> **Nunca ejecutes `seed_demo` en producción:** borra los datos.

## 4. Vercel (portal)

1. **Add New → Project** e importa el mismo repositorio.
2. **Root Directory**: `frontend`. Vercel detecta Vite; `frontend/vercel.json` ya define la compilación y las rutas.
3. **Environment Variables**: `VITE_API_URL` = `https://dentalsense-api.onrender.com/api`.
4. **Deploy** y copia la URL, por ejemplo `https://dentalsense.vercel.app`.

## 5. Enlazar el portal con la API

En Render, en **Environment**, cambia estas variables y guarda; Render vuelve a desplegar:

- `CORS_ALLOWED_ORIGINS` = `https://dentalsense.vercel.app`
- `CSRF_TRUSTED_ORIGINS` = `https://dentalsense.vercel.app`
- `PORTAL_URL` = `https://dentalsense.vercel.app` (es el enlace que aparece en los correos).

## 6. Tareas programadas (cron-job.org)

Crea un cron job con estos datos:

- **URL**: `https://dentalsense-api.onrender.com/api/internal/run-jobs/`
- **Schedule**: cada 15 minutos.
- **Advanced → Request method**: `POST`.
- **Headers**: `X-Cron-Secret` = el mismo valor de `CRON_SECRET`.

Cada llamada ejecuta los recordatorios a los pacientes, la agenda diaria de cada odontólogo (sale a partir de las 06:30 y una sola vez al día) y los resúmenes clínicos. Es lo mismo que hacía el contenedor `scheduler` de Docker. Además, mantiene la API despierta y evita que Supabase pause la base por inactividad.

Para probarla a mano:

```bash
curl -X POST -H "X-Cron-Secret: <tu-clave>" https://dentalsense-api.onrender.com/api/internal/run-jobs/
# {"started": true}
```

## 7. Primer uso

1. Entra al portal de Vercel como administrador y crea los odontólogos, con correo: así reciben las alertas y su agenda.
2. Cada odontólogo entra, cambia su contraseña y publica **Mi horario**.
3. Crea un paciente de prueba y comprueba que le llega el correo con sus credenciales.

---

## Límites del plan gratuito

- **Render** duerme la API tras 15 min sin tráfico y despertarla tarda cerca de un minuto. El cron lo evita casi siempre. Además:
  - tiene 750 horas al mes, suficientes para un servicio encendido todo el mes;
  - puede reiniciar el servicio en cualquier momento.
- **Supabase** ofrece 500 MB y no hace copias de seguridad automáticas en el plan gratuito. Haz una copia de vez en cuando:
  ```bash
  pg_dump "postgresql://postgres.<ref>:<clave>@aws-0-us-east-1.pooler.supabase.com:5432/postgres" -Fc -f dentalsense.dump
  ```
- **Brevo** permite 300 correos al día.
- Es un entorno para la demostración y la evaluación de la tesis, **no para atender pacientes reales**. Con datos clínicos reales haría falta, al menos:
  - un plan pagado con copias de seguridad;
  - un dominio propio;
  - una revisión legal del tratamiento de datos de salud.

## Seguridad

- Las claves solo se escriben en los paneles de Render y Vercel. `.env` no se sube al repositorio.
- Cambia la contraseña de aplicación de Gmail que se usó en desarrollo; en producción el correo sale por Brevo.
- Si una clave se filtra, cámbiala en el servicio correspondiente y en Render.

## Desarrollo local

Docker sigue funcionando igual que antes (`docker compose up`). Las variables nuevas son opcionales y por defecto conservan el comportamiento local.
