import smtplib
import logging
from email.message import EmailMessage

import config

logger = logging.getLogger("clinica-dental")


def is_email_configured():
    return bool(config.SMTP_HOST and config.SMTP_USER and config.SMTP_PASSWORD)


def send_confirmation_email(appointment):
    """Envía el correo de confirmación. Si no hay SMTP configurado,
    solo lo registra en consola para no romper el flujo de agendado."""
    subject = f"Cita confirmada en {config.CLINIC['name']}"
    body = (
        f"Hola {appointment['patient_name']},\n\n"
        f"Tu cita ha sido confirmada:\n"
        f"  Servicio: {appointment['service_name']}\n"
        f"  Fecha: {appointment['appointment_date']}\n"
        f"  Hora: {appointment['start_time']}\n\n"
        f"Dirección: {config.CLINIC['address']}\n"
        f"Teléfono: {config.CLINIC['phone']}\n\n"
        f"Si necesitas reagendar o cancelar, contáctanos respondiendo este correo "
        f"o llamando a la clínica.\n\n"
        f"{config.CLINIC['name']}"
    )

    if not is_email_configured():
        logger.info(
            "[email no configurado] Se omitió el envío real. "
            "Contenido que se habría enviado a %s:\n%s",
            appointment["patient_email"], body,
        )
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.SMTP_FROM
    msg["To"] = appointment["patient_email"]
    msg.set_content(body)

    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=10) as server:
            if config.SMTP_USE_TLS:
                server.starttls()
            server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception:
        logger.exception("Fallo al enviar el correo de confirmación")
        return False
