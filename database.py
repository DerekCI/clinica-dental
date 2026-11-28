import json
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager

import config

TABLES_SCHEMA = """
CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    google_calendar_id TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS doctor_invites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    expires_at TEXT NOT NULL,
    used_at TEXT
);

CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT UNIQUE,
    phone TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS clinical_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS clinical_histories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL UNIQUE REFERENCES patients(id) ON DELETE CASCADE,
    expediente_number TEXT DEFAULT '',
    age TEXT DEFAULT '',
    occupation TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    emergency_contact TEXT DEFAULT '',
    referred_by TEXT DEFAULT '',
    reason_for_visit TEXT DEFAULT '',
    allergies TEXT DEFAULT '',
    q1_good_health TEXT DEFAULT '',
    q2_hospitalized TEXT DEFAULT '',
    q3_medical_treatment TEXT DEFAULT '',
    family_history TEXT DEFAULT '{}',
    anesthesia_reaction TEXT DEFAULT '',
    pregnancy_status TEXT DEFAULT '',
    pregnancy_weeks TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS treatment_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    entry_date TEXT NOT NULL,
    tooth TEXT DEFAULT '',
    diagnosis TEXT DEFAULT '',
    treatment TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS patient_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    doctor_id INTEGER REFERENCES doctors(id),
    filename TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id INTEGER REFERENCES doctors(id),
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

-- Horario semanal propio de cada doctora. Si una doctora no tiene filas
-- aquí, se usa el horario general de la clínica. open_time NULL = no trabaja ese día.
CREATE TABLE IF NOT EXISTS doctor_hours (
    doctor_id INTEGER NOT NULL REFERENCES doctors(id) ON DELETE CASCADE,
    weekday INTEGER NOT NULL,
    open_time TEXT,
    close_time TEXT,
    PRIMARY KEY (doctor_id, weekday)
);

-- Días libres / vacaciones de cada doctora (rango de fechas inclusivo).
CREATE TABLE IF NOT EXISTS doctor_time_off (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id INTEGER NOT NULL REFERENCES doctors(id) ON DELETE CASCADE,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    reason TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Datos de la clínica editables desde el panel (clave -> JSON). Se llenan la
-- primera vez con lo que hay en config.py.
CREATE TABLE IF NOT EXISTS clinic_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Servicios que se pueden agendar. active = 0: oculto (no se puede agendar,
-- pero las citas viejas lo conservan). price en pesos, NULL = sin precio.
CREATE TABLE IF NOT EXISTS services (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    price INTEGER,
    price_from INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0
);
"""

INDEXES_SCHEMA = """
CREATE INDEX IF NOT EXISTS idx_clinical_notes_patient ON clinical_notes (patient_id, created_at);
CREATE INDEX IF NOT EXISTS idx_appointments_date ON appointments (appointment_date, status);
CREATE INDEX IF NOT EXISTS idx_appointments_patient ON appointments (patient_id);
CREATE INDEX IF NOT EXISTS idx_appointments_doctor ON appointments (doctor_id);
CREATE INDEX IF NOT EXISTS idx_treatment_entries_patient ON treatment_entries (patient_id, entry_date);
CREATE INDEX IF NOT EXISTS idx_patient_documents_patient ON patient_documents (patient_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_appointments_manage_token ON appointments (manage_token);
CREATE INDEX IF NOT EXISTS idx_doctor_time_off_doctor ON doctor_time_off (doctor_id, end_date);
"""


def init_db():
    os.makedirs(os.path.dirname(config.DB_PATH), exist_ok=True)
    with get_connection() as conn:
        conn.executescript(TABLES_SCHEMA)
        _migrate(conn)
        conn.executescript(INDEXES_SCHEMA)
        _seed_clinic_settings(conn)


def _seed_clinic_settings(conn):
    """La primera vez copia los datos de config.py a la base de datos; desde
    entonces se editan en el panel (página "Clínica")."""
    if not conn.execute("SELECT 1 FROM clinic_settings WHERE key = 'clinic'").fetchone():
        conn.execute(
            "INSERT INTO clinic_settings (key, value) VALUES ('clinic', ?)",
            (json.dumps(config.CLINIC, ensure_ascii=False),),
        )
    if not conn.execute("SELECT 1 FROM clinic_settings WHERE key = 'business_hours'").fetchone():
        hours = {str(k): list(v) if v else None for k, v in config.BUSINESS_HOURS.items()}
        conn.execute(
            "INSERT INTO clinic_settings (key, value) VALUES ('business_hours', ?)",
            (json.dumps(hours),),
        )
    if not conn.execute("SELECT 1 FROM services LIMIT 1").fetchone():
        for i, s in enumerate(config.SERVICES):
            conn.execute(
                "INSERT INTO services (id, name, duration_minutes, description, price, price_from, sort_order) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (s["id"], s["name"], s["duration_minutes"], s.get("description", ""),
                 s.get("price"), 1 if s.get("price_from") else 0, i),
            )


def _migrate(conn):
    """Agrega columnas nuevas a bases de datos ya existentes sin borrar datos."""
    cols = [row["name"] for row in conn.execute("PRAGMA table_info(appointments)")]
    if "google_event_id" not in cols:
        conn.execute("ALTER TABLE appointments ADD COLUMN google_event_id TEXT")
    if "doctor_id" not in cols:
        conn.execute("ALTER TABLE appointments ADD COLUMN doctor_id INTEGER REFERENCES doctors(id)")
    if "manage_token" not in cols:
        # Enlace secreto con el que el paciente puede ver, cancelar o
        # reagendar su cita sin tener cuenta.
        conn.execute("ALTER TABLE appointments ADD COLUMN manage_token TEXT")
    if "reminder_sent_at" not in cols:
        conn.execute("ALTER TABLE appointments ADD COLUMN reminder_sent_at TEXT")

    doctor_cols = [row["name"] for row in conn.execute("PRAGMA table_info(doctors)")]
    if "smtp_user" not in doctor_cols:
        # Gmail propio de cada doctora para mandar los correos a sus pacientes.
        conn.execute("ALTER TABLE doctors ADD COLUMN smtp_user TEXT")
    if "smtp_password_enc" not in doctor_cols:
        # Contraseña de aplicación de Gmail, cifrada (ver mail_secrets.py).
        conn.execute("ALTER TABLE doctors ADD COLUMN smtp_password_enc TEXT")

    email_col = next(
        (row for row in conn.execute("PRAGMA table_info(patients)") if row["name"] == "email"),
        None,
    )
    if email_col and email_col["notnull"]:
        # Permite pacientes sin correo (ej. capturados a mano por la doctora).
        # SQLite no soporta quitar NOT NULL con ALTER TABLE, así que se
        # recrea la tabla conservando todos los datos existentes. Se hace en
        # una transacción explícita (BEGIN IMMEDIATE) para que sea atómica:
        # si dos procesos arrancan a la vez (ej. el recargador de Flask),
        # el segundo espera a que termine el primero en vez de correr la
        # migración por separado y perder datos a medias.
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("ALTER TABLE patients RENAME TO patients_old")
            conn.execute(
                """
                CREATE TABLE patients (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT UNIQUE,
                    phone TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
                )
                """
            )
            conn.execute(
                "INSERT INTO patients (id, name, email, phone, created_at) "
                "SELECT id, name, email, phone, created_at FROM patients_old"
            )
            conn.execute("DROP TABLE patients_old")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    _fix_patients_old_references(conn)

    # Citas creadas antes de que existiera el enlace del paciente.
    missing = conn.execute("SELECT id FROM appointments WHERE manage_token IS NULL").fetchall()
    for row in missing:
        conn.execute(
            "UPDATE appointments SET manage_token = ? WHERE id = ?",
            (secrets.token_urlsafe(16), row["id"]),
        )
    conn.commit()


def _fix_patients_old_references(conn):
    """Corrige un efecto secundario de la migración de arriba: al renombrar
    'patients' a 'patients_old' temporalmente, SQLite reescribe solo las
    referencias de llave foránea de OTRAS tablas para apuntar a
    'patients_old' en vez de 'patients'. Si esa tabla temporal ya no existe,
    cualquier INSERT en las tablas afectadas falla con
    "no such table: patients_old". Se reconstruyen esas tablas con la
    referencia corregida, conservando todos los datos."""
    broken = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND sql LIKE '%patients_old%'"
    ).fetchall()
    if not broken:
        return

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        for row in broken:
            table = row["name"]
            tmp_table = f"{table}_fix_tmp"
            fixed_sql = row["sql"].replace("patients_old", "patients")
            fixed_sql = re.sub(rf"\bTABLE\s+{table}\b", f"TABLE {tmp_table}", fixed_sql, count=1)

            conn.execute(fixed_sql)
            cols = ", ".join(c["name"] for c in conn.execute(f"PRAGMA table_info({table})"))
            conn.execute(f"INSERT INTO {tmp_table} ({cols}) SELECT {cols} FROM {table}")
            conn.execute(f"DROP TABLE {table}")
            conn.execute(f"ALTER TABLE {tmp_table} RENAME TO {table}")
            conn.execute(
                "INSERT OR REPLACE INTO sqlite_sequence (name, seq) "
                f"VALUES (?, (SELECT COALESCE(MAX(id), 0) FROM {table}))",
                (table,),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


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


def create_invite(conn, token, expires_at):
    conn.execute(
        "INSERT INTO doctor_invites (token, expires_at) VALUES (?, ?)",
        (token, expires_at),
    )


def get_invite(conn, token):
    return conn.execute(
        "SELECT * FROM doctor_invites WHERE token = ?", (token,)
    ).fetchone()


def mark_invite_used(conn, token):
    conn.execute(
        "UPDATE doctor_invites SET used_at = datetime('now', 'localtime') WHERE token = ?",
        (token,),
    )


def list_pending_invites(conn, now_str):
    return conn.execute(
        "SELECT * FROM doctor_invites WHERE used_at IS NULL "
        "AND expires_at >= ? ORDER BY created_at DESC",
        (now_str,),
    ).fetchall()


def create_doctor(conn, name, email, password_hash, google_calendar_id=None):
    cursor = conn.execute(
        "INSERT INTO doctors (name, email, password_hash, google_calendar_id) VALUES (?, ?, ?, ?)",
        (name, email, password_hash, google_calendar_id),
    )
    return cursor.lastrowid


def get_doctor(conn, doctor_id):
    return conn.execute("SELECT * FROM doctors WHERE id = ?", (doctor_id,)).fetchone()


def set_doctor_smtp(conn, doctor_id, smtp_user, smtp_password_enc):
    """Guarda (o quita, con None) el Gmail con el que la doctora manda correos."""
    conn.execute(
        "UPDATE doctors SET smtp_user = ?, smtp_password_enc = ? WHERE id = ?",
        (smtp_user, smtp_password_enc, doctor_id),
    )


def get_doctor_by_email(conn, email):
    return conn.execute("SELECT * FROM doctors WHERE email = ?", (email,)).fetchone()


def list_doctors(conn):
    return conn.execute("SELECT * FROM doctors ORDER BY name COLLATE NOCASE").fetchall()


def update_doctor_calendar(conn, doctor_id, calendar_id):
    conn.execute(
        "UPDATE doctors SET google_calendar_id = ? WHERE id = ?",
        (calendar_id, doctor_id),
    )


def update_doctor_password(conn, doctor_id, password_hash):
    conn.execute(
        "UPDATE doctors SET password_hash = ? WHERE id = ?",
        (password_hash, doctor_id),
    )


def get_appointments_for_date(conn, date_str, doctor_id):
    rows = conn.execute(
        "SELECT * FROM appointments WHERE appointment_date = ? AND status = 'confirmed' "
        "AND doctor_id = ? ORDER BY start_time",
        (date_str, doctor_id),
    ).fetchall()
    return rows


def slot_is_taken(conn, date_str, start_time, end_time, doctor_id, exclude_id=None):
    rows = get_appointments_for_date(conn, date_str, doctor_id)
    for row in rows:
        if exclude_id is not None and row["id"] == exclude_id:
            continue
        if start_time < row["end_time"] and end_time > row["start_time"]:
            return True
    return False


def get_or_create_patient(conn, name, email, phone):
    """Busca al paciente por correo o lo crea. Si ya existe NO se cambian su
    nombre ni su teléfono: esta función se usa desde el formulario público,
    y cualquiera que conozca el correo de un paciente podría sobrescribir
    sus datos. Solo se completa el teléfono si estaba vacío. (Cada cita
    guarda aparte el nombre y teléfono que se escribieron al agendar.)"""
    row = conn.execute("SELECT * FROM patients WHERE email = ?", (email,)).fetchone()
    if row:
        if not row["phone"] and phone:
            conn.execute("UPDATE patients SET phone = ? WHERE id = ?", (phone, row["id"]))
        return row["id"]
    cursor = conn.execute(
        "INSERT INTO patients (name, email, phone) VALUES (?, ?, ?)",
        (name, email, phone),
    )
    return cursor.lastrowid


def email_in_use(conn, email):
    return conn.execute("SELECT id FROM patients WHERE email = ?", (email,)).fetchone() is not None


def create_manual_patient(conn, name, email, phone):
    cursor = conn.execute(
        "INSERT INTO patients (name, email, phone) VALUES (?, ?, ?)",
        (name, email or None, phone or ""),
    )
    return cursor.lastrowid


def get_patient(conn, patient_id):
    return conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()


def list_patients(conn):
    return conn.execute("SELECT * FROM patients ORDER BY name COLLATE NOCASE").fetchall()


def get_appointments_for_patient(conn, patient_id):
    return conn.execute(
        "SELECT appointments.*, doctors.name AS doctor_name FROM appointments "
        "LEFT JOIN doctors ON doctors.id = appointments.doctor_id "
        "WHERE patient_id = ? "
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


def _begin_immediate(conn):
    """Abre una transacción que bloquea escrituras de otros procesos hasta
    el commit, para que revisar disponibilidad + guardar sea atómico."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")


def create_appointment(conn, *, doctor_id, patient_id, patient_name, patient_email, patient_phone,
                        service_id, service_name, appointment_date,
                        start_time, end_time, notes="", manage_token=None,
                        reminder_sent_at=None, check_overlap=True):
    """Guarda la cita y devuelve su id. Si check_overlap es True y el horario
    ya está ocupado (ej. otro paciente lo tomó un instante antes), no guarda
    nada y devuelve None. La revisión y el guardado ocurren dentro de la
    misma transacción, así que dos reservas simultáneas no pueden quedar
    encimadas."""
    _begin_immediate(conn)
    try:
        if check_overlap and slot_is_taken(conn, appointment_date, start_time, end_time, doctor_id):
            conn.rollback()
            return None
        cursor = conn.execute(
            """
            INSERT INTO appointments
                (doctor_id, patient_id, patient_name, patient_email, patient_phone, service_id,
                 service_name, appointment_date, start_time, end_time, notes,
                 manage_token, reminder_sent_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (doctor_id, patient_id, patient_name, patient_email, patient_phone, service_id,
             service_name, appointment_date, start_time, end_time, notes,
             manage_token or secrets.token_urlsafe(16), reminder_sent_at),
        )
        conn.commit()
        return cursor.lastrowid
    except Exception:
        conn.rollback()
        raise


def reschedule_appointment(conn, appointment_id, doctor_id, appointment_date, start_time,
                           end_time, reminder_sent_at=None):
    """Mueve la cita a otro horario de forma atómica. Devuelve False si el
    nuevo horario ya está ocupado."""
    _begin_immediate(conn)
    try:
        if slot_is_taken(conn, appointment_date, start_time, end_time, doctor_id,
                         exclude_id=appointment_id):
            conn.rollback()
            return False
        conn.execute(
            "UPDATE appointments SET appointment_date = ?, start_time = ?, end_time = ?, "
            "reminder_sent_at = ? WHERE id = ?",
            (appointment_date, start_time, end_time, reminder_sent_at, appointment_id),
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def get_appointment(conn, appointment_id):
    return conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()


def get_appointment_by_token(conn, token):
    return conn.execute(
        "SELECT appointments.*, doctors.name AS doctor_name, doctors.email AS doctor_email, "
        "doctors.google_calendar_id AS doctor_calendar_id FROM appointments "
        "LEFT JOIN doctors ON doctors.id = appointments.doctor_id "
        "WHERE manage_token = ?",
        (token,),
    ).fetchone()


def get_appointments_needing_reminder(conn, from_str, until_str):
    """Citas confirmadas con correo, sin recordatorio enviado, que empiezan
    entre from_str y until_str ('YYYY-MM-DD HH:MM', hora de la clínica)."""
    return conn.execute(
        "SELECT appointments.*, doctors.name AS doctor_name, doctors.email AS doctor_email "
        "FROM appointments "
        "LEFT JOIN doctors ON doctors.id = appointments.doctor_id "
        "WHERE status = 'confirmed' AND reminder_sent_at IS NULL "
        "AND patient_email != '' "
        "AND (appointment_date || ' ' || start_time) > ? "
        "AND (appointment_date || ' ' || start_time) <= ?",
        (from_str, until_str),
    ).fetchall()


def mark_reminder_sent(conn, appointment_id, when_str):
    conn.execute(
        "UPDATE appointments SET reminder_sent_at = ? WHERE id = ?",
        (when_str, appointment_id),
    )


def set_google_event_id(conn, appointment_id, event_id):
    conn.execute(
        "UPDATE appointments SET google_event_id = ? WHERE id = ?",
        (event_id, appointment_id),
    )


def get_appointments_between(conn, doctor_id, start_date, end_date):
    """Citas confirmadas de la doctora entre dos fechas (inclusive)."""
    return conn.execute(
        "SELECT * FROM appointments WHERE status = 'confirmed' AND doctor_id = ? "
        "AND appointment_date BETWEEN ? AND ? ORDER BY appointment_date, start_time",
        (doctor_id, start_date, end_date),
    ).fetchall()


def get_upcoming_appointments(conn, doctor_id, now_str):
    return conn.execute(
        "SELECT * FROM appointments WHERE status = 'confirmed' AND doctor_id = ? "
        "AND (appointment_date || ' ' || start_time) >= ? "
        "ORDER BY appointment_date, start_time",
        (doctor_id, now_str[:16]),
    ).fetchall()


def get_past_appointments(conn, doctor_id, now_str):
    return conn.execute(
        "SELECT * FROM appointments WHERE status = 'confirmed' AND doctor_id = ? "
        "AND (appointment_date || ' ' || start_time) < ? "
        "ORDER BY appointment_date DESC, start_time DESC LIMIT 50",
        (doctor_id, now_str[:16]),
    ).fetchall()


# ---------------------------------------------------------------------------
# Horario y días libres de cada doctora
# ---------------------------------------------------------------------------
def get_doctor_hours(conn, doctor_id):
    """{weekday: (open, close) o None si no trabaja}. Diccionario vacío si la
    doctora todavía no definió su horario (se usa el de la clínica)."""
    rows = conn.execute(
        "SELECT weekday, open_time, close_time FROM doctor_hours WHERE doctor_id = ?",
        (doctor_id,),
    ).fetchall()
    return {
        row["weekday"]: (row["open_time"], row["close_time"]) if row["open_time"] else None
        for row in rows
    }


def set_doctor_hours(conn, doctor_id, hours):
    """hours: {weekday: (open, close) o None} para los 7 días."""
    conn.execute("DELETE FROM doctor_hours WHERE doctor_id = ?", (doctor_id,))
    for weekday in range(7):
        value = hours.get(weekday)
        conn.execute(
            "INSERT INTO doctor_hours (doctor_id, weekday, open_time, close_time) VALUES (?, ?, ?, ?)",
            (doctor_id, weekday, value[0] if value else None, value[1] if value else None),
        )


def list_time_off(conn, doctor_id, from_date):
    return conn.execute(
        "SELECT * FROM doctor_time_off WHERE doctor_id = ? AND end_date >= ? ORDER BY start_date",
        (doctor_id, from_date),
    ).fetchall()


def add_time_off(conn, doctor_id, start_date, end_date, reason=""):
    conn.execute(
        "INSERT INTO doctor_time_off (doctor_id, start_date, end_date, reason) VALUES (?, ?, ?, ?)",
        (doctor_id, start_date, end_date, reason),
    )


def delete_time_off(conn, doctor_id, time_off_id):
    conn.execute(
        "DELETE FROM doctor_time_off WHERE id = ? AND doctor_id = ?",
        (time_off_id, doctor_id),
    )


def is_on_time_off(conn, doctor_id, date_str):
    return conn.execute(
        "SELECT 1 FROM doctor_time_off WHERE doctor_id = ? AND start_date <= ? AND end_date >= ?",
        (doctor_id, date_str, date_str),
    ).fetchone() is not None


def count_appointments_between(conn, doctor_id, start_date, end_date):
    return conn.execute(
        "SELECT COUNT(*) AS c FROM appointments WHERE doctor_id = ? AND status = 'confirmed' "
        "AND appointment_date >= ? AND appointment_date <= ?",
        (doctor_id, start_date, end_date),
    ).fetchone()["c"]


def cancel_appointment(conn, appointment_id):
    conn.execute(
        "UPDATE appointments SET status = 'cancelled' WHERE id = ?",
        (appointment_id,),
    )


# ---------------------------------------------------------------------------
# Historia clínica
# ---------------------------------------------------------------------------
def get_clinical_history(conn, patient_id):
    return conn.execute(
        "SELECT * FROM clinical_histories WHERE patient_id = ?", (patient_id,)
    ).fetchone()


def next_expediente_number(conn):
    count = conn.execute("SELECT COUNT(*) AS c FROM clinical_histories").fetchone()["c"]
    return f"{count + 1:04d}"


def upsert_clinical_history(conn, patient_id, **fields):
    existing = get_clinical_history(conn, patient_id)
    columns = [
        "expediente_number", "age", "occupation", "phone", "emergency_contact",
        "referred_by", "reason_for_visit", "allergies", "q1_good_health",
        "q2_hospitalized", "q3_medical_treatment", "family_history",
        "anesthesia_reaction", "pregnancy_status", "pregnancy_weeks",
    ]
    values = {col: fields.get(col, "") for col in columns}

    if existing:
        assignments = ", ".join(f"{col} = ?" for col in columns)
        conn.execute(
            f"UPDATE clinical_histories SET {assignments}, "
            f"updated_at = datetime('now', 'localtime') WHERE patient_id = ?",
            (*[values[col] for col in columns], patient_id),
        )
    else:
        placeholders = ", ".join("?" for _ in columns)
        conn.execute(
            f"INSERT INTO clinical_histories (patient_id, {', '.join(columns)}) "
            f"VALUES (?, {placeholders})",
            (patient_id, *[values[col] for col in columns]),
        )


def list_treatment_entries(conn, patient_id):
    return conn.execute(
        "SELECT * FROM treatment_entries WHERE patient_id = ? "
        "ORDER BY entry_date, created_at",
        (patient_id,),
    ).fetchall()


def add_treatment_entry(conn, patient_id, entry_date, tooth, diagnosis, treatment):
    conn.execute(
        "INSERT INTO treatment_entries (patient_id, entry_date, tooth, diagnosis, treatment) "
        "VALUES (?, ?, ?, ?, ?)",
        (patient_id, entry_date, tooth, diagnosis, treatment),
    )


def add_patient_document(conn, patient_id, doctor_id, filename, original_filename):
    conn.execute(
        "INSERT INTO patient_documents (patient_id, doctor_id, filename, original_filename) "
        "VALUES (?, ?, ?, ?)",
        (patient_id, doctor_id, filename, original_filename),
    )


def list_patient_documents(conn, patient_id):
    return conn.execute(
        "SELECT * FROM patient_documents WHERE patient_id = ? ORDER BY uploaded_at DESC",
        (patient_id,),
    ).fetchall()


def get_patient_document(conn, document_id):
    return conn.execute(
        "SELECT * FROM patient_documents WHERE id = ?", (document_id,)
    ).fetchone()
