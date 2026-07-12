import os
import sqlite3
from contextlib import contextmanager

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    phone TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS clinical_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_clinical_notes_patient ON clinical_notes (patient_id, created_at);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER REFERENCES patients(id),
    patient_name TEXT NOT NULL,
    patient_email TEXT NOT NULL,
    patient_phone TEXT NOT NULL,
    service_id TEXT NOT NULL,
    service_name TEXT NOT NULL,
    appointment_date TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    notes TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'confirmed',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_appointments_date ON appointments (appointment_date, status);
CREATE INDEX IF NOT EXISTS idx_appointments_patient ON appointments (patient_id);
"""


def init_db():
    os.makedirs(os.path.dirname(config.DB_PATH), exist_ok=True)
    with get_connection() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _migrate(conn):
    """Agrega columnas nuevas a bases de datos ya existentes sin borrar datos."""
    cols = [row["name"] for row in conn.execute("PRAGMA table_info(appointments)")]
    if "google_event_id" not in cols:
        conn.execute("ALTER TABLE appointments ADD COLUMN google_event_id TEXT")


@contextmanager
def get_connection():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def get_appointments_for_date(conn, date_str):
    rows = conn.execute(
        "SELECT * FROM appointments WHERE appointment_date = ? AND status = 'confirmed' "
        "ORDER BY start_time",
        (date_str,),
    ).fetchall()
    return rows


def slot_is_taken(conn, date_str, start_time, end_time):
    rows = get_appointments_for_date(conn, date_str)
    for row in rows:
        if start_time < row["end_time"] and end_time > row["start_time"]:
            return True
    return False


def get_or_create_patient(conn, name, email, phone):
    row = conn.execute("SELECT * FROM patients WHERE email = ?", (email,)).fetchone()
    if row:
        if row["name"] != name or row["phone"] != phone:
            conn.execute(
                "UPDATE patients SET name = ?, phone = ? WHERE id = ?",
                (name, phone, row["id"]),
            )
        return row["id"]
    cursor = conn.execute(
        "INSERT INTO patients (name, email, phone) VALUES (?, ?, ?)",
        (name, email, phone),
    )
    return cursor.lastrowid


def get_patient(conn, patient_id):
    return conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()


def list_patients(conn):
    return conn.execute("SELECT * FROM patients ORDER BY name COLLATE NOCASE").fetchall()


def get_appointments_for_patient(conn, patient_id):
    return conn.execute(
        "SELECT * FROM appointments WHERE patient_id = ? "
        "ORDER BY appointment_date DESC, start_time DESC",
        (patient_id,),
    ).fetchall()


def get_clinical_notes(conn, patient_id):
    return conn.execute(
        "SELECT * FROM clinical_notes WHERE patient_id = ? ORDER BY created_at DESC",
        (patient_id,),
    ).fetchall()


def add_clinical_note(conn, patient_id, note):
    conn.execute(
        "INSERT INTO clinical_notes (patient_id, note) VALUES (?, ?)",
        (patient_id, note),
    )


def create_appointment(conn, *, patient_id, patient_name, patient_email, patient_phone,
                        service_id, service_name, appointment_date,
                        start_time, end_time, notes=""):
    cursor = conn.execute(
        """
        INSERT INTO appointments
            (patient_id, patient_name, patient_email, patient_phone, service_id, service_name,
             appointment_date, start_time, end_time, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (patient_id, patient_name, patient_email, patient_phone, service_id, service_name,
         appointment_date, start_time, end_time, notes),
    )
    return cursor.lastrowid


def get_appointment(conn, appointment_id):
    return conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()


def set_google_event_id(conn, appointment_id, event_id):
    conn.execute(
        "UPDATE appointments SET google_event_id = ? WHERE id = ?",
        (event_id, appointment_id),
    )


def get_upcoming_appointments(conn):
    return conn.execute(
        "SELECT * FROM appointments WHERE status = 'confirmed' "
        "AND (appointment_date || ' ' || start_time) >= datetime('now', 'localtime') "
        "ORDER BY appointment_date, start_time"
    ).fetchall()


def get_past_appointments(conn):
    return conn.execute(
        "SELECT * FROM appointments WHERE status = 'confirmed' "
        "AND (appointment_date || ' ' || start_time) < datetime('now', 'localtime') "
        "ORDER BY appointment_date DESC, start_time DESC LIMIT 50"
    ).fetchall()


def cancel_appointment(conn, appointment_id):
    conn.execute(
        "UPDATE appointments SET status = 'cancelled' WHERE id = ?",
        (appointment_id,),
    )
