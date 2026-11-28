"""Datos de la clínica, servicios y horario general.

Se guardan en la base de datos y se editan desde el panel (página "Clínica").
La primera vez se copian de config.py (ver database._seed_clinic_settings).
"""
import json
import re
import unicodedata

import config
import database

CLINIC_FIELDS = ["name", "tagline", "phone", "whatsapp", "email", "address", "instagram"]
WEEKDAY_NAMES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


def _get(conn, key):
    row = conn.execute("SELECT value FROM clinic_settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else None


def _put(conn, key, value):
    conn.execute(
        "INSERT INTO clinic_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )


# ---------------------------------------------------------------------------
# Datos de contacto
# ---------------------------------------------------------------------------
def clinic(conn=None):
    if conn is None:
        with database.get_connection() as conn:
            return clinic(conn)
    data = {k: "" for k in CLINIC_FIELDS}
    data.update(config.CLINIC)
    data.update(_get(conn, "clinic") or {})
    return data


def save_clinic(conn, data):
    _put(conn, "clinic", {k: (data.get(k) or "").strip() for k in CLINIC_FIELDS})


# ---------------------------------------------------------------------------
# Horario general
# ---------------------------------------------------------------------------
def business_hours(conn=None):
    """{weekday: (open, close) o None si la clínica cierra ese día}."""
    if conn is None:
        with database.get_connection() as conn:
            return business_hours(conn)
    stored = _get(conn, "business_hours")
    if stored is None:
        return dict(config.BUSINESS_HOURS)
    return {int(k): tuple(v) if v else None for k, v in stored.items()}


def save_business_hours(conn, hours):
    _put(conn, "business_hours", {str(k): list(v) if v else None for k, v in hours.items()})


def _fmt_12h(hm):
    h, m = map(int, hm.split(":"))
    suffix = "am" if h < 12 else "pm"
    return f"{(h % 12) or 12}:{m:02d} {suffix}"


def hours_display(conn=None):
    """Texto del horario para la página de inicio, agrupando días seguidos
    con el mismo horario: [("Lunes a viernes", "9:00 am – 6:00 pm"), ...]."""
    hours = business_hours(conn)
    groups = []
    for wd in range(7):
        value = hours.get(wd)
        if groups and groups[-1][2] == value:
            groups[-1][1] = wd
        else:
            groups.append([wd, wd, value])
    rows = []
    for start, end, value in groups:
        if start == end:
            label = WEEKDAY_NAMES[start]
        elif end == start + 1:
            label = f"{WEEKDAY_NAMES[start]} y {WEEKDAY_NAMES[end].lower()}"
        else:
            label = f"{WEEKDAY_NAMES[start]} a {WEEKDAY_NAMES[end].lower()}"
        text = f"{_fmt_12h(value[0])} – {_fmt_12h(value[1])}" if value else "Cerrado"
        rows.append((label, text))
    return rows


# ---------------------------------------------------------------------------
# Servicios
# ---------------------------------------------------------------------------
def price_label(service):
    if service.get("price") is None:
        return ""
    amount = f"${service['price']:,}"
    return f"Desde {amount}" if service.get("price_from") else amount


def _row_to_service(row):
    s = dict(row)
    s["active"] = bool(s["active"])
    s["price_from"] = bool(s["price_from"])
    s["price_label"] = price_label(s)
    return s


def services(conn=None, include_hidden=False):
    if conn is None:
        with database.get_connection() as conn:
            return services(conn, include_hidden)
    sql = "SELECT * FROM services"
    if not include_hidden:
        sql += " WHERE active = 1"
    sql += " ORDER BY sort_order, name"
    return [_row_to_service(r) for r in conn.execute(sql).fetchall()]


def get_service(service_id, include_hidden=False):
    if not service_id:
        return None
    with database.get_connection() as conn:
        row = conn.execute("SELECT * FROM services WHERE id = ?", (service_id,)).fetchone()
    if not row or (not row["active"] and not include_hidden):
        return None
    return _row_to_service(row)


def _slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "servicio"


def add_service(conn, name, duration, description, price, price_from):
    base = _slugify(name)
    service_id, n = base, 2
    while conn.execute("SELECT 1 FROM services WHERE id = ?", (service_id,)).fetchone():
        service_id, n = f"{base}-{n}", n + 1
    order = conn.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM services").fetchone()[0]
    conn.execute(
        "INSERT INTO services (id, name, duration_minutes, description, price, price_from, sort_order) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (service_id, name, duration, description, price, 1 if price_from else 0, order),
    )
    return service_id


def update_service(conn, service_id, name, duration, description, price, price_from):
    conn.execute(
        "UPDATE services SET name = ?, duration_minutes = ?, description = ?, price = ?, price_from = ? "
        "WHERE id = ?",
        (name, duration, description, price, 1 if price_from else 0, service_id),
    )


def set_service_active(conn, service_id, active):
    conn.execute("UPDATE services SET active = ? WHERE id = ?", (1 if active else 0, service_id))


def move_service(conn, service_id, direction):
    """Sube (direction=-1) o baja (+1) un servicio en la lista."""
    ids = [r["id"] for r in conn.execute("SELECT id FROM services ORDER BY sort_order, name")]
    if service_id not in ids:
        return
    i = ids.index(service_id)
    j = i + direction
    if 0 <= j < len(ids):
        ids[i], ids[j] = ids[j], ids[i]
    for order, sid in enumerate(ids):
        conn.execute("UPDATE services SET sort_order = ? WHERE id = ?", (order, sid))
