import os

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

# Días de la semana: 0=lunes ... 6=domingo. None = cerrado ese día.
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

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "clinic.db")
UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "data", "uploads")

SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")

# --- Configuración de correo (opcional, ver README) ------------------------
SMTP_HOST = os.environ.get("SMTP_HOST")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD")
SMTP_FROM = os.environ.get("SMTP_FROM", CLINIC["email"])
SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "true").lower() != "false"

# --- Google Calendar (opcional, ver README) --------------------------------
# Crea las citas automáticamente en el calendario del consultorio para que
# el dentista reciba las notificaciones normales de Google Calendar en su
# celular.
GOOGLE_SERVICE_ACCOUNT_FILE = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
if GOOGLE_SERVICE_ACCOUNT_FILE and not os.path.isabs(GOOGLE_SERVICE_ACCOUNT_FILE):
    # Resuelve rutas relativas contra la carpeta del proyecto, no contra el
    # directorio de trabajo desde el que se haya lanzado el servidor.
    GOOGLE_SERVICE_ACCOUNT_FILE = os.path.join(os.path.dirname(__file__), GOOGLE_SERVICE_ACCOUNT_FILE)
GOOGLE_CALENDAR_ID = os.environ.get("GOOGLE_CALENDAR_ID")
GOOGLE_REMINDER_MINUTES = int(os.environ.get("GOOGLE_REMINDER_MINUTES", "60"))
TIMEZONE = os.environ.get("TIMEZONE", "America/Mexico_City")
