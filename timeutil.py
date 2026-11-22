"""Fecha y hora en la zona horaria de la clínica (config.TIMEZONE).

Se devuelven datetimes "naive" (sin tzinfo) en hora local de la clínica,
que es el mismo formato en que se guardan las citas en la base de datos.
Así los cálculos son correctos aunque el servidor esté en otra zona
horaria (ej. UTC en Render o Railway)."""
from datetime import datetime

import config

WEEKDAYS_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def now():
    return datetime.now(config.TZ).replace(tzinfo=None)


def today():
    return now().date()


def now_str():
    return now().strftime("%Y-%m-%d %H:%M:%S")


def format_date_es(value):
    """'2026-11-24' -> 'martes 24/11/2026'."""
    try:
        d = datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return value or ""
    return f"{WEEKDAYS_ES[d.weekday()]} {d.strftime('%d/%m/%Y')}"
