import smtplib
import logging
from email.message import EmailMessage
from email.utils import formataddr

import clinic_settings
import config
import database
import mail_secrets
import timeutil

logger = logging.getLogger("clinica-dental")


GMAIL_HOST = "smtp.gmail.com"
GMAIL_PORT = 587


def is_email_configured():
    """Cuenta general de la clínica en .env (opcional, de respaldo)."""
    return bool(config.SMTP_HOST and config.SMTP_USER and config.SMTP_PASSWORD)


def doctor_sender(doctor):
    """Datos para mandar desde el Gmail propio de la doctora, o None si no lo
    ha conectado en "Mi perfil" (o ya no se puede leer su contraseña)."""
    if not doctor or not doctor["smtp_user"]:
        return None
    password = mail_secrets.decrypt(doctor["smtp_password_enc"])
    if not password:
        return None
    return {
        "host": GMAIL_HOST, "port": GMAIL_PORT, "tls": True,
        "user": doctor["smtp_user"], "password": password,
        "from": formataddr((f"{doctor['name']} - {clinic_settings.clinic()['name']}", doctor["smtp_user"])),
        "reply_to": None,
    }


def _clinic_sender(reply_to=None):
    if not is_email_configured():
        return None
    return {
        "host": config.SMTP_HOST, "port": config.SMTP_PORT, "tls": config.SMTP_USE_TLS,
        "user": config.SMTP_USER, "password": config.SMTP_PASSWORD,
        "from": formataddr((clinic_settings.clinic()["name"], config.SMTP_FROM)),
        "reply_to": reply_to,
    }


def sender_for_doctor_email(doctor_email):
    """Cada correo sale del Gmail de la doctora de la cita. Si ella no lo ha
    conectado, se usa la cuenta de la clínica (si hay) con "responder a" ella."""
    doctor = None
    if doctor_email:
        with database.get_connection() as conn:
            doctor = database.get_doctor_by_email(conn, doctor_email)
    return doctor_sender(doctor) or _clinic_sender(reply_to=doctor_email)


def can_send(appointment):
    return sender_for_doctor_email(appointment.get("doctor_email")) is not None


def check_gmail_login(user, password):
    """Prueba la contraseña de aplicación contra Gmail sin mandar nada.
    Devuelve None si funciona, o un mensaje de error para la doctora."""
    try:
        with smtplib.SMTP(GMAIL_HOST, GMAIL_PORT, timeout=15) as server:
            server.starttls()
            server.login(user, password)
        return None
    except smtplib.SMTPAuthenticationError:
        return ("Gmail rechazó el correo o la contraseña. Revisa que sea la contraseña de "
                "aplicación de 16 letras de esa misma cuenta, no tu contraseña normal.")
    except Exception:
        logger.exception("No se pudo conectar con Gmail para %s", user)
        return "No se pudo conectar con Gmail. Revisa tu conexión a internet e inténtalo de nuevo."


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
        f"Dirección: {clinic_settings.clinic()['address']}\n"
        f"Teléfono: {clinic_settings.clinic()['phone']}\n\n"
        f"{clinic_settings.clinic()['name']}"
    )


def _send(to, subject, body, doctor_email=None):
    """Envía el correo desde el Gmail de la doctora (o de la clínica). Si no
    hay ninguno configurado, solo lo registra en consola para no romper el
    flujo de la app. Devuelve True si se envió."""
    if not to:
        return False
    sender = sender_for_doctor_email(doctor_email)
    if not sender:
        logger.info(
            "[email no configurado] Se omitió el envío real. "
            "Contenido que se habría enviado a %s:\n%s",
            to, body,
        )
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender["from"]
    msg["To"] = to
    if sender["reply_to"]:
        msg["Reply-To"] = sender["reply_to"]
    msg.set_content(body)

    try:
        with smtplib.SMTP(sender["host"], sender["port"], timeout=10) as server:
            if sender["tls"]:
                server.starttls()
            server.login(sender["user"], sender["password"])
            server.send_message(msg)
        return True
    except Exception:
        logger.exception("Fallo al enviar el correo a %s desde %s", to, sender["user"])
        return False


def send_confirmation_email(appointment, link=None):
    body = (
        f"Hola {appointment['patient_name']},\n\n"
        f"Tu cita ha sido confirmada:\n{_details(appointment)}\n\n"
        f"{_manage_text(link)}{_footer()}"
    )
    return _send(appointment["patient_email"], f"Cita confirmada en {clinic_settings.clinic()['name']}", body, doctor_email=appointment.get("doctor_email"))


def send_reschedule_email(appointment, link=None):
    body = (
        f"Hola {appointment['patient_name']},\n\n"
        f"Tu cita fue cambiada. Estos son los nuevos datos:\n{_details(appointment)}\n\n"
        f"{_manage_text(link)}{_footer()}"
    )
    return _send(appointment["patient_email"], f"Tu cita en {clinic_settings.clinic()['name']} fue cambiada", body, doctor_email=appointment.get("doctor_email"))


def send_reminder_email(appointment, link=None):
    body = (
        f"Hola {appointment['patient_name']},\n\n"
        f"Te recordamos tu próxima cita:\n{_details(appointment)}\n\n"
        f"{_manage_text(link)}{_footer()}"
    )
    return _send(appointment["patient_email"], f"Recordatorio de tu cita en {clinic_settings.clinic()['name']}", body, doctor_email=appointment.get("doctor_email"))


def send_cancellation_email(appointment):
    body = (
        f"Hola {appointment['patient_name']},\n\n"
        f"Te avisamos que la clínica tuvo que cancelar tu cita:\n{_details(appointment)}\n\n"
        f"Lamentamos el inconveniente. Puedes agendar una nueva cita aquí:\n"
        f"{config.SITE_BASE_URL}/agendar\n"
        f"o llamarnos al {clinic_settings.clinic()['phone']}.\n\n"
        f"{_footer()}"
    )
    return _send(appointment["patient_email"], f"Tu cita en {clinic_settings.clinic()['name']} fue cancelada", body, doctor_email=appointment.get("doctor_email"))
