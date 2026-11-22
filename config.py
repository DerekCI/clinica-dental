import os
import secrets
from zoneinfo import ZoneInfo

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Datos de la clínica (genéricos por ahora). Cambia estos valores por los
# reales del consultorio cuando los tengas.
# ---------------------------------------------------------------------------
CLINIC = {
    "name": "Sonrisa Dental",
    "tagline": "Tu sonrisa, nuestra prioridad",
    "phone": "+52 55 1234 5678",
    "whatsapp": "+525512345678",
    "email": "contacto@sonrisadental.com",
    "address": "Av. Reforma 123, Col. Centro, Ciudad de México",
    "instagram": "https://instagram.com/sonrisadental",
}

# Horario por defecto de la clínica. Días de la semana: 0=lunes ... 6=domingo.
# None = cerrado ese día. Cada doctora puede definir su propio horario desde
# "Mi perfil" en el panel; mientras no lo haga, se usa este.
BUSINESS_HOURS = {
    0: ("09:00", "18:00"),
    1: ("09:00", "18:00"),
    2: ("09:00", "18:00"),
    3: ("09:00", "18:00"),
    4: ("09:00", "18:00"),
    5: ("09:00", "14:00"),
    6: None,
}

HOURS_DISPLAY = [
    ("Lunes a viernes", "9:00 am – 6:00 pm"),
    ("Sábado", "9:00 am – 2:00 pm"),
    ("Domingo", "Cerrado"),
]

SERVICES = [
    {
        "id": "revision",
        "name": "Revisión general",
        "duration_minutes": 30,
        "description": "Chequeo y diagnóstico de salud bucal.",
    },
    {
        "id": "limpieza",
        "name": "Limpieza dental",
        "duration_minutes": 45,
        "description": "Eliminación de placa y sarro, pulido dental.",
    },
    {
        "id": "blanqueamiento",
        "name": "Blanqueamiento dental",
        "duration_minutes": 60,
        "description": "Tratamiento estético para aclarar el tono de los dientes.",
    },
    {
        "id": "ortodoncia",
        "name": "Consulta de ortodoncia",
        "duration_minutes": 45,
        "description": "Valoración para brackets o alineadores.",
    },
    {
        "id": "urgencia",
        "name": "Urgencia dental",
        "duration_minutes": 30,
        "description": "Atención prioritaria para dolor o emergencias.",
    },
]

SLOT_INTERVAL_MINUTES = 30
BOOKING_WINDOW_DAYS = 45  # cuántos días a futuro se pueden agendar
MIN_LEAD_MINUTES = 60     # no permitir agendar con menos de 1 hora de anticipación

# Zona horaria de la clínica. Todas las fechas y horas (horarios disponibles,
# "hoy", recordatorios) se calculan en esta zona, sin importar en qué zona
# horaria esté configurado el servidor donde corre la app.
TIMEZONE = os.environ.get("TIMEZONE", "America/Mexico_City")
TZ = ZoneInfo(TIMEZONE)


# ---------------------------------------------------------------------------
# Dónde se guardan los datos (base de datos, PDFs subidos, respaldos).
# Por defecto en la carpeta "data" del proyecto; se recomienda ponerla fuera
# de carpetas sincronizadas (OneDrive, Dropbox, etc.) con DATA_DIR en .env.
# ---------------------------------------------------------------------------
def _resolve_dir(value, default):
    if not value:
        return default
    path = os.path.expanduser(os.path.expandvars(value))
    if not os.path.isabs(path):
        path = os.path.join(BASE_DIR, path)
    return os.path.abspath(path)


DATA_DIR = _resolve_dir(os.environ.get("DATA_DIR"), os.path.join(BASE_DIR, "data"))
DB_PATH = os.path.join(DATA_DIR, "clinic.db")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
BACKUP_DIR = _resolve_dir(os.environ.get("BACKUP_DIR"), os.path.join(DATA_DIR, "backups"))
BACKUP_KEEP = int(os.environ.get("BACKUP_KEEP", "30"))  # cuántos respaldos diarios conservar


def _load_secret_key():
    """Usa SECRET_KEY del entorno si está definida. Si no, genera una clave
    aleatoria la primera vez y la guarda en DATA_DIR/secret_key, para que
    nunca se use una clave conocida y las sesiones sobrevivan reinicios."""
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key and env_key != "cambia-esto-por-algo-aleatorio":
        return env_key
    key_path = os.path.join(DATA_DIR, "secret_key")
    if os.path.exists(key_path):
        with open(key_path, encoding="utf-8") as f:
            stored = f.read().strip()
        if stored:
            return stored
    os.makedirs(DATA_DIR, exist_ok=True)
    key = secrets.token_hex(32)
    with open(key_path, "w", encoding="utf-8") as f:
        f.write(key)
    return key


SECRET_KEY = _load_secret_key()

# --- Servidor --------------------------------------------------------------
# HOST 0.0.0.0 permite abrir el sitio desde otros dispositivos de la misma
# red (ej. el iPad del consultorio). FLASK_DEBUG=1 solo para desarrollo:
# activa el modo de depuración y fuerza HOST=127.0.0.1 por seguridad.
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "5000"))
DEBUG = os.environ.get("FLASK_DEBUG", "").lower() in ("1", "true", "yes")

# Dirección pública del sitio, usada en los enlaces de los correos (ej.
# "https://www.tuclinica.com"). En local se queda en 127.0.0.1.
SITE_BASE_URL = os.environ.get("SITE_BASE_URL", f"http://127.0.0.1:{PORT}").rstrip("/")

# Ponlo en "true" cuando el sitio se sirva por HTTPS.
SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() in ("1", "true", "yes")

# --- Configuración de correo (opcional, ver README) ------------------------
SMTP_HOST = os.environ.get("SMTP_HOST")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD")
SMTP_FROM = os.environ.get("SMTP_FROM", CLINIC["email"])
SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "true").lower() != "false"

# Cuántas horas antes de la cita se manda el correo de recordatorio.
REMINDER_HOURS_BEFORE = int(os.environ.get("REMINDER_HOURS_BEFORE", "24"))

# --- Google Calendar (opcional, ver README) --------------------------------
# Crea las citas automáticamente en el calendario del consultorio para que
# el dentista reciba las notificaciones normales de Google Calendar en su
# celular.
GOOGLE_SERVICE_ACCOUNT_FILE = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
if GOOGLE_SERVICE_ACCOUNT_FILE and not os.path.isabs(GOOGLE_SERVICE_ACCOUNT_FILE):
    # Resuelve rutas relativas contra la carpeta del proyecto, no contra el
    # directorio de trabajo desde el que se haya lanzado el servidor.
    GOOGLE_SERVICE_ACCOUNT_FILE = os.path.join(BASE_DIR, GOOGLE_SERVICE_ACCOUNT_FILE)
GOOGLE_CALENDAR_ID = os.environ.get("GOOGLE_CALENDAR_ID")
GOOGLE_REMINDER_MINUTES = int(os.environ.get("GOOGLE_REMINDER_MINUTES", "60"))
