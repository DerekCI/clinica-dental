import smtplib
import logging
from email.message import EmailMessage

import config
import timeutil

logger = logging.getLogger("clinica-dental")


def is_email_configured():
    return bool(config.SMTP_HOST and config.SMTP_USER and config.SMTP_PASSWORD)


def manage_url(token):
    """Enlace con el que el paciente ve, cancela o reagenda su cita."""
    return f"{config.SITE_BASE_URL}/cita/{token}" if token else None


def _details(appointment):
    lines = [f"  Servicio: {appointment['service_name']}"]
    if appointment.get("doctor_name"):
        lines.append(f"  Doctora: {appointment['doctor_name']}")
    lines.append(f"  Fecha: {timeutil.format_date_es(appointment['appointment_date'])}")
    lines.append(f"  Hora: {appointment['start_time']}")
    return "\n".join(lines)


def _manage_text(link):
    if link:
        return f"Si necesitas cancelar o cambiar tu cita, puedes hacerlo aquí:\n{link}\n\n"
    return "Si necesitas reagendar o cancelar, llama a la clínica.\n\n"


def _footer():
    return (
        f"Dirección: {config.CLINIC['address']}\n"
        f"Teléfono: {config.CLINIC['phone']}\n\n"
        f"{config.CLINIC['name']}"
    )


def _send(to, subject, body):
    """Envía el correo. Si no hay SMTP configurado, solo lo registra en
    consola para no romper el flujo de la app. Devuelve True si se envió."""
    if not to:
        return False
    if not is_email_configured():
        logger.info(
            "[email no configurado] Se omitió el envío real. "
            "Contenido que se habría enviado a %s:\n%s",
            to, body,
        )
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.SMTP_FROM
    msg["To"] = to
    msg.set_content(body)

    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=10) as server:
            if config.SMTP_USE_TLS:
                server.starttls()
            server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception:
        logger.exception("Fallo al enviar el correo a %s", to)
        return False


def send_confirmation_email(appointment, link=None):
    body = (
        f"Hola {appointment['patient_name']},\n\n"
        f"Tu cita ha sido confirmada:\n{_details(appointment)}\n\n"
        f"{_manage_text(link)}{_footer()}"
    )
    return _send(appointment["patient_email"], f"Cita confirmada en {config.CLINIC['name']}", body)


def send_reschedule_email(appointment, link=None):
    body = (
        f"Hola {appointment['patient_name']},\n\n"
        f"Tu cita fue cambiada. Estos son los nuevos datos:\n{_details(appointment)}\n\n"
        f"{_manage_text(link)}{_footer()}"
    )
    return _send(appointment["patient_email"], f"Tu cita en {config.CLINIC['name']} fue cambiada", body)


def send_reminder_email(appointment, link=None):
    body = (
        f"Hola {appointment['patient_name']},\n\n"
        f"Te recordamos tu próxima cita:\n{_details(appointment)}\n\n"
        f"{_manage_text(link)}{_footer()}"
    )
    return _send(appointment["patient_email"], f"Recordatorio de tu cita en {config.CLINIC['name']}", body)


def send_cancellation_email(appointment):
    body = (
        f"Hola {appointment['patient_name']},\n\n"
        f"Te avisamos que la clínica tuvo que cancelar tu cita:\n{_details(appointment)}\n\n"
        f"Lamentamos el inconveniente. Puedes agendar una nueva cita aquí:\n"
        f"{config.SITE_BASE_URL}/agendar\n"
        f"o llamarnos al {config.CLINIC['phone']}.\n\n"
        f"{_footer()}"
    )
    return _send(appointment["patient_email"], f"Tu cita en {config.CLINIC['name']} fue cancelada", body)
