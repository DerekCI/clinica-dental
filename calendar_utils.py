import logging
from datetime import datetime

import config

logger = logging.getLogger("clinica-dental")

_service = None


def is_calendar_configured():
    return bool(config.GOOGLE_SERVICE_ACCOUNT_FILE and config.GOOGLE_CALENDAR_ID)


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


def create_event(appointment):
    """Crea el evento en el Google Calendar del consultorio y devuelve su id.
    Si Google Calendar no está configurado, solo lo registra en consola para
    no romper el flujo de agendado."""
    if not is_calendar_configured():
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
            "summary": f"{appointment['service_name']} — {appointment['patient_name']}",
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
        created = service.events().insert(
            calendarId=config.GOOGLE_CALENDAR_ID, body=event
        ).execute()
        return created.get("id")
    except Exception:
        logger.exception("Fallo al crear el evento en Google Calendar")
        return None


def delete_event(event_id):
    if not is_calendar_configured() or not event_id:
        return
    try:
        service = _get_service()
        service.events().delete(
            calendarId=config.GOOGLE_CALENDAR_ID, eventId=event_id
        ).execute()
    except Exception:
        logger.exception("Fallo al eliminar el evento de Google Calendar")
