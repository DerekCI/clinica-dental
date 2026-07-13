import os
import re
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
"""

INDEXES_SCHEMA = """
CREATE INDEX IF NOT EXISTS idx_clinical_notes_patient ON clinical_notes (patient_id, created_at);
CREATE INDEX IF NOT EXISTS idx_appointments_date ON appointments (appointment_date, status);
CREATE INDEX IF NOT EXISTS idx_appointments_patient ON appointments (patient_id);
CREATE INDEX IF NOT EXISTS idx_appointments_doctor ON appointments (doctor_id);
CREATE INDEX IF NOT EXISTS idx_treatment_entries_patient ON treatment_entries (patient_id, entry_date);
CREATE INDEX IF NOT EXISTS idx_patient_documents_patient ON patient_documents (patient_id);
"""


def init_db():
    os.makedirs(os.path.dirname(config.DB_PATH), exist_ok=True)
    with get_connection() as conn:
        conn.executescript(TABLES_SCHEMA)
        _migrate(conn)
        conn.executescript(INDEXES_SCHEMA)


def _migrate(conn):
    """Agrega columnas nuevas a bases de datos ya existentes sin borrar datos."""
    cols = [row["name"] for row in conn.execute("PRAGMA table_info(appointments)")]
    if "google_event_id" not in cols:
        conn.execute("ALTER TABLE appointments ADD COLUMN google_event_id TEXT")
    if "doctor_id" not in cols:
        conn.execute("ALTER TABLE appointments ADD COLUMN doctor_id INTEGER REFERENCES doctors(id)")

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


def list_pending_invites(conn):
    return conn.execute(
        "SELECT * FROM doctor_invites WHERE used_at IS NULL "
        "AND expires_at >= datetime('now', 'localtime') ORDER BY created_at DESC"
    ).fetchall()


def create_doctor(conn, name, email, password_hash, google_calendar_id=None):
    cursor = conn.execute(
        "INSERT INTO doctors (name, email, password_hash, google_calendar_id) VALUES (?, ?, ?, ?)",
        (name, email, password_hash, google_calendar_id),
    )
    return cursor.lastrowid


def get_doctor(conn, doctor_id):
    return conn.execute("SELECT * FROM doctors WHERE id = ?", (doctor_id,)).fetchone()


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


def slot_is_taken(conn, date_str, start_time, end_time, doctor_id):
    rows = get_appointments_for_date(conn, date_str, doctor_id)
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


def create_appointment(conn, *, doctor_id, patient_id, patient_name, patient_email, patient_phone,
                        service_id, service_name, appointment_date,
                        start_time, end_time, notes=""):
    cursor = conn.execute(
        """
        INSERT INTO appointments
            (doctor_id, patient_id, patient_name, patient_email, patient_phone, service_id,
             service_name, appointment_date, start_time, end_time, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (doctor_id, patient_id, patient_name, patient_email, patient_phone, service_id,
         service_name, appointment_date, start_time, end_time, notes),
    )
    return cursor.lastrowid


def get_appointment(conn, appointment_id):
    return conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()


def set_google_event_id(conn, appointment_id, event_id):
    conn.execute(
        "UPDATE appointments SET google_event_id = ? WHERE id = ?",
        (event_id, appointment_id),
    )


def get_upcoming_appointments(conn, doctor_id):
    return conn.execute(
        "SELECT * FROM appointments WHERE status = 'confirmed' AND doctor_id = ? "
        "AND (appointment_date || ' ' || start_time) >= datetime('now', 'localtime') "
        "ORDER BY appointment_date, start_time",
        (doctor_id,),
    ).fetchall()


def get_past_appointments(conn, doctor_id):
    return conn.execute(
        "SELECT * FROM appointments WHERE status = 'confirmed' AND doctor_id = ? "
        "AND (appointment_date || ' ' || start_time) < datetime('now', 'localtime') "
        "ORDER BY appointment_date DESC, start_time DESC LIMIT 50",
        (doctor_id,),
    ).fetchall()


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
