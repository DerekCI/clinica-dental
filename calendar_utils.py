import logging
from datetime import datetime

import config

logger = logging.getLogger("clinica-dental")

_service = None


def is_calendar_configured(calendar_id=None):
    calendar_id = calendar_id or config.GOOGLE_CALENDAR_ID
    return bool(config.GOOGLE_SERVICE_ACCOUNT_FILE and calendar_id)


def _get_service():
    global _service
    if _service is not None:
        return _service

    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    creds = service_account.Credentials.from_service_account_file(
        config.GOOGLE_SERVICE_ACCOUNT_FILE,
        scopes=["https://www.googleapis.com/auth/calendar"],
    )
    _service = build("calendar", "v3", credentials=creds, cache_discovery=False)
    return _service


def _short_service_name(service_name):
    """Quita el prefijo 'Consulta de ' para que el título del evento sea más
    corto, ej. 'Consulta de ortodoncia' -> 'Ortodoncia'."""
    prefix = "consulta de "
    if service_name.lower().startswith(prefix):
        rest = service_name[len(prefix):]
        return rest[:1].upper() + rest[1:]
    return service_name


def create_event(appointment, calendar_id=None):
    """Crea el evento en el Google Calendar de la doctora y devuelve su id.
    Si no está configurado (ni el servicio en general, ni un calendario para
    esta doctora en particular), solo lo registra en consola para no romper
    el flujo de agendado."""
    calendar_id = calendar_id or config.GOOGLE_CALENDAR_ID
    if not is_calendar_configured(calendar_id):
        logger.info(
            "[Google Calendar no configurado] Se omitió la creación del evento para %s",
            appointment["patient_name"],
        )
        return None

    try:
        service = _get_service()
        start_dt = datetime.strptime(
            f"{appointment['appointment_date']} {appointment['start_time']}", "%Y-%m-%d %H:%M"
        )
        end_dt = datetime.strptime(
            f"{appointment['appointment_date']} {appointment['end_time']}", "%Y-%m-%d %H:%M"
        )
        event = {
            "summary": f"{appointment['patient_name']} - {_short_service_name(appointment['service_name'])}",
            "description": (
                f"Paciente: {appointment['patient_name']}\n"
                f"Tel: {appointment['patient_phone']}\n"
                f"Correo: {appointment['patient_email']}\n"
                f"Notas: {appointment.get('notes') or '-'}"
            ),
            "start": {"dateTime": start_dt.isoformat(), "timeZone": config.TIMEZONE},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": config.TIMEZONE},
            "reminders": {
                "useDefault": False,
                "overrides": [{"method": "popup", "minutes": config.GOOGLE_REMINDER_MINUTES}],
            },
        }
        created = service.events().insert(calendarId=calendar_id, body=event).execute()
        return created.get("id")
    except Exception:
        logger.exception("Fallo al crear el evento en Google Calendar")
        return None


def delete_event(event_id, calendar_id=None):
    calendar_id = calendar_id or config.GOOGLE_CALENDAR_ID
    if not is_calendar_configured(calendar_id) or not event_id:
        return
    try:
        service = _get_service()
        service.events().delete(calendarId=calendar_id, eventId=event_id).execute()
    except Exception:
        logger.exception("Fallo al eliminar el evento de Google Calendar")
