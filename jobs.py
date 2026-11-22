"""Tareas automáticas que corren en segundo plano mientras la app está
encendida: respaldo diario y recordatorios de citas por correo."""
import logging
import threading
import time
from datetime import timedelta

import backup
import config
import database
import email_utils
import timeutil

logger = logging.getLogger("clinica-dental")

_started = False


def send_due_reminders():
    """Manda el recordatorio a las citas que empiezan dentro de las próximas
    config.REMINDER_HOURS_BEFORE horas y que aún no lo recibieron."""
    now = timeutil.now()
    window_start = now.strftime("%Y-%m-%d %H:%M")
    window_end = (now + timedelta(hours=config.REMINDER_HOURS_BEFORE)).strftime("%Y-%m-%d %H:%M")
    with database.get_connection() as conn:
        due = database.get_appointments_needing_reminder(conn, window_start, window_end)

    sent = 0
    for row in due:
        appointment = dict(row)
        ok = email_utils.send_reminder_email(appointment, email_utils.manage_url(appointment["manage_token"]))
        # Sin correo configurado se marca igual, para no repetir el aviso en
        # consola cada 10 minutos. Si el envío real falló, se reintenta.
        if ok or not email_utils.is_email_configured():
            with database.get_connection() as conn:
                database.mark_reminder_sent(conn, appointment["id"], timeutil.now_str())
            sent += ok
    return sent


def run_once():
    try:
        backup.backup_if_due()
    except Exception:
        logger.exception("Fallo al crear el respaldo automático")
    try:
        send_due_reminders()
    except Exception:
        logger.exception("Fallo al enviar recordatorios")


def start(interval_seconds=600):
    global _started
    if _started:
        return
    _started = True

    def loop():
        while True:
            run_once()
            time.sleep(interval_seconds)

    threading.Thread(target=loop, daemon=True, name="clinica-jobs").start()
