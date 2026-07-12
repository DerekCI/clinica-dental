# Sitio web para dentistas — auto-agendado de citas

Sitio sencillo en Flask + SQLite: página de la clínica, formulario para que los
pacientes se agenden solos, y un panel para que el dentista vea/cancele citas.

## Requisitos

- Python 3.10+ (ya viene con este proyecto un entorno virtual en `venv/`)

## Cómo correrlo

```powershell
cd clinica-dental
.\venv\Scripts\Activate.ps1
python app.py
```

Abre http://127.0.0.1:5000 en el navegador.

- Página principal: `/`
- Agendar cita: `/agendar`
- Panel del dentista: `/admin` (contraseña por defecto: `admin123`)

La base de datos SQLite se crea sola en `data/clinic.db` la primera vez que
corres la app.

## Personalizar la clínica

Todo el contenido (nombre, teléfono, dirección, horarios y servicios) vive en
[`config.py`](config.py). Edita los diccionarios `CLINIC`, `BUSINESS_HOURS`,
`HOURS_DISPLAY` y `SERVICES` — no hay que tocar el resto del código.

- `BUSINESS_HOURS` controla qué días y en qué horario se pueden agendar citas
  (0 = lunes … 6 = domingo, `None` = cerrado).
- `SERVICES` controla el menú de servicios y cuánto dura cada uno (la
  duración se usa para calcular los horarios disponibles).
- `SLOT_INTERVAL_MINUTES`, `BOOKING_WINDOW_DAYS` y `MIN_LEAD_MINUTES` ajustan
  cada cuánto se ofrecen horarios, hasta cuántos días a futuro se puede
  agendar, y el mínimo de anticipación requerido.

## Configurar el correo de confirmación

Por defecto, los correos de confirmación se registran solo en la consola del
servidor (no se envían de verdad) para que puedas probar todo sin necesitar
credenciales. El sitio y el guardado de citas funcionan igual sin esto.

Para activar el envío real:

1. Copia `.env.example` a `.env`.
2. Rellena `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, etc. Con Gmail, crea una
   ["contraseña de aplicación"](https://myaccount.google.com/apppasswords) en
   vez de usar tu contraseña normal, y usa `smtp.gmail.com` puerto `587`.
3. Reinicia el servidor (`python app.py`).

El panel `/admin` muestra un aviso mientras el correo no esté configurado.

## Conectar Google Calendar

Cuando esto está activado, cada cita que se agenda se crea automáticamente
como evento en el Google Calendar del consultorio, con un recordatorio
("popup") configurable — así el dentista recibe las notificaciones normales
de Google Calendar en su celular (a través de la app de Calendar), sin
necesitar ningún servicio adicional. Si se cancela una cita desde el panel,
el evento también se borra del calendario. Sin esto configurado, el sitio
funciona igual, solo que las citas no aparecen en ningún calendario.

Pasos para activarlo (se hacen una sola vez):

1. **Crea un proyecto en Google Cloud**: entra a
   [console.cloud.google.com](https://console.cloud.google.com/), crea un
   proyecto nuevo (o usa uno existente).
2. **Activa la API de Calendar**: en el buscador del proyecto escribe
   "Google Calendar API" y presiona "Habilitar".
3. **Crea una cuenta de servicio**: ve a "APIs y servicios" → "Credenciales"
   → "Crear credenciales" → "Cuenta de servicio". Dale cualquier nombre
   (ej. "clinica-dental-calendar") y termina el asistente sin agregar roles
   adicionales.
4. **Genera la llave**: dentro de la cuenta de servicio que creaste, ve a la
   pestaña "Claves" → "Agregar clave" → "Crear clave nueva" → tipo **JSON**.
   Se descarga un archivo `.json` — guárdalo dentro de la carpeta
   `clinica-dental` (por ejemplo como `service-account.json`). Este archivo
   es sensible, no lo compartas ni lo subas a ningún repositorio público
   (ya está excluido en `.gitignore`).
5. **Comparte tu calendario con la cuenta de servicio**: abre el archivo
   `.json` y copia el valor de `"client_email"` (algo como
   `clinica-dental-calendar@tu-proyecto.iam.gserviceaccount.com`). Luego en
   [Google Calendar](https://calendar.google.com/) ve a la configuración del
   calendario que quieras usar (el tuyo o uno nuevo dedicado a la clínica) →
   "Compartir con determinadas personas" → agrega ese correo con el permiso
   **"Hacer cambios en los eventos"**.
6. **Configura las variables de entorno**: copia `.env.example` a `.env` si
   no lo has hecho, y llena:
   - `GOOGLE_SERVICE_ACCOUNT_FILE`: la ruta al archivo `.json` (ej.
     `./service-account.json`).
   - `GOOGLE_CALENDAR_ID`: el correo del calendario que compartiste (tu
     Gmail, o el del calendario dedicado).
   - `TIMEZONE`: la zona horaria de la clínica (por defecto
     `America/Mexico_City`).
7. Reinicia el servidor (`python app.py`).

El panel `/admin` muestra un aviso mientras esto no esté configurado.

## Panel del dentista

En `/admin` el dentista puede ver las próximas citas (con datos de contacto y
notas del paciente) y cancelarlas. La contraseña se controla con la variable
de entorno `ADMIN_PASSWORD` en `.env` — cámbiala antes de usar el sitio con
pacientes reales.

Cada paciente que se agenda queda registrado automáticamente (identificado
por su correo). Desde "Pacientes" en el menú del panel, o haciendo clic en el
nombre de un paciente en cualquier cita, se llega a su ficha con:

- Datos de contacto
- Notas clínicas (diagnósticos, tratamientos, observaciones) que el dentista
  va agregando; cada una queda con fecha y hora, formando un historial
- Historial completo de citas (pasadas, próximas y canceladas)

## Publicar el sitio en internet

Este proyecto corre en tu máquina para desarrollo. Para que los pacientes
puedan agendarse desde fuera de tu red, hay que desplegarlo en un servidor
(por ejemplo Render, Railway o un VPS) con un servidor WSGI de producción
(`gunicorn` o `waitress`) en vez de `python app.py`. Avísame cuando quieras
dar ese paso y te ayudo a configurarlo.

## Estructura del proyecto

```
clinica-dental/
  app.py              # rutas y lógica de la app
  config.py           # datos de la clínica, servicios y horarios
  database.py         # acceso a SQLite
  email_utils.py       # envío de correo de confirmación
  templates/           # páginas HTML (Jinja2)
  static/               # CSS y JS
  data/clinic.db        # base de datos (se crea sola)
  .env.example          # plantilla de variables de entorno
```
