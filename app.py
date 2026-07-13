import json
import logging
import os
import uuid
from datetime import datetime, timedelta, date, time
from functools import wraps

from dotenv import load_dotenv
load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

from flask import (
    Flask, render_template, request, redirect, url_for, session, jsonify, flash,
    Response, send_from_directory,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import config
import database
import email_utils
import calendar_utils
import clinical_history_pdf

app = Flask(__name__)
app.secret_key = config.SECRET_KEY

database.init_db()


# ---------------------------------------------------------------------------
# Helpers de disponibilidad
# ---------------------------------------------------------------------------
def get_service(service_id):
    return next((s for s in config.SERVICES if s["id"] == service_id), None)


def parse_hm(hm_str):
    h, m = hm_str.split(":")
    return time(int(h), int(m))


def add_minutes(t, minutes):
    dt = datetime.combine(date.today(), t) + timedelta(minutes=minutes)
    return dt.time()


def compute_slots(target_date, duration_minutes, doctor_id):
    """Devuelve lista de horas de inicio ('HH:MM') disponibles para ese día,
    esa doctora y esa duración de servicio, respetando horario del negocio,
    huecos ya ocupados en su agenda y el tiempo mínimo de anticipación."""
    weekday = target_date.weekday()
    hours = config.BUSINESS_HOURS.get(weekday)
    if not hours:
        return []

    open_t, close_t = parse_hm(hours[0]), parse_hm(hours[1])
    now = datetime.now()
    earliest_allowed = now + timedelta(minutes=config.MIN_LEAD_MINUTES)

    with database.get_connection() as conn:
        existing = database.get_appointments_for_date(conn, target_date.isoformat(), doctor_id)

    slots = []
    cursor = datetime.combine(target_date, open_t)
    close_dt = datetime.combine(target_date, close_t)
    step = timedelta(minutes=config.SLOT_INTERVAL_MINUTES)

    while cursor + timedelta(minutes=duration_minutes) <= close_dt:
        start_time = cursor.time()
        end_time = (cursor + timedelta(minutes=duration_minutes)).time()
        start_str, end_str = start_time.strftime("%H:%M"), end_time.strftime("%H:%M")

        if target_date == now.date() and cursor < earliest_allowed:
            cursor += step
            continue

        overlaps = any(
            start_str < row["end_time"] and end_str > row["start_time"]
            for row in existing
        )
        if not overlaps:
            slots.append(start_str)
        cursor += step

    return slots


# ---------------------------------------------------------------------------
# Páginas públicas
# ---------------------------------------------------------------------------
@app.route("/")
def home():
    return render_template(
        "index.html",
        clinic=config.CLINIC,
        services=config.SERVICES,
        hours=config.HOURS_DISPLAY,
    )


@app.route("/agendar")
def agendar():
    today = date.today()
    max_date = today + timedelta(days=config.BOOKING_WINDOW_DAYS)
    with database.get_connection() as conn:
        doctors = database.list_doctors(conn)
    return render_template(
        "agendar.html",
        clinic=config.CLINIC,
        services=config.SERVICES,
        doctors=doctors,
        min_date=today.isoformat(),
        max_date=max_date.isoformat(),
    )


@app.route("/api/disponibilidad")
def api_disponibilidad():
    date_str = request.args.get("fecha", "")
    service_id = request.args.get("servicio", "")
    doctor_id_raw = request.args.get("doctora", "")
    service = get_service(service_id)
    if not service:
        return jsonify({"error": "Servicio inválido"}), 400
    if not doctor_id_raw.isdigit():
        return jsonify({"error": "Selecciona una doctora"}), 400
    try:
        target_date = date.fromisoformat(date_str)
    except ValueError:
        return jsonify({"error": "Fecha inválida"}), 400

    today = date.today()
    if target_date < today or target_date > today + timedelta(days=config.BOOKING_WINDOW_DAYS):
        return jsonify({"slots": []})

    slots = compute_slots(target_date, service["duration_minutes"], int(doctor_id_raw))
    return jsonify({"slots": slots})


@app.route("/api/citas", methods=["POST"])
def api_crear_cita():
    data = request.get_json(silent=True) or request.form
    service_id = (data.get("servicio") or "").strip()
    doctor_id_raw = (data.get("doctora") or "").strip()
    date_str = (data.get("fecha") or "").strip()
    start_time_str = (data.get("hora") or "").strip()
    name = (data.get("nombre") or "").strip()
    email = (data.get("email") or "").strip()
    phone = (data.get("telefono") or "").strip()
    notes = (data.get("notas") or "").strip()

    service = get_service(service_id)
    if not service:
        return jsonify({"error": "Selecciona un servicio válido."}), 400
    if not doctor_id_raw.isdigit():
        return jsonify({"error": "Selecciona una doctora."}), 400
    if not name or not email or not phone:
        return jsonify({"error": "Completa nombre, correo y teléfono."}), 400

    with database.get_connection() as conn:
        doctor = database.get_doctor(conn, int(doctor_id_raw))
    if not doctor:
        return jsonify({"error": "Doctora inválida."}), 400

    try:
        target_date = date.fromisoformat(date_str)
        start_time = parse_hm(start_time_str)
    except ValueError:
        return jsonify({"error": "Fecha u hora inválida."}), 400

    today = date.today()
    if target_date < today or target_date > today + timedelta(days=config.BOOKING_WINDOW_DAYS):
        return jsonify({"error": "Fecha fuera del rango permitido."}), 400

    end_time = add_minutes(start_time, service["duration_minutes"])
    start_str, end_str = start_time.strftime("%H:%M"), end_time.strftime("%H:%M")

    valid_slots = compute_slots(target_date, service["duration_minutes"], doctor["id"])
    if start_str not in valid_slots:
        return jsonify({"error": "Ese horario ya no está disponible. Elige otro."}), 409

    appointment = {
        "patient_name": name,
        "patient_email": email,
        "patient_phone": phone,
        "service_name": service["name"],
        "appointment_date": target_date.isoformat(),
        "start_time": start_str,
        "end_time": end_str,
        "notes": notes,
    }

    with database.get_connection() as conn:
        patient_id = database.get_or_create_patient(conn, name, email, phone)
        appointment_id = database.create_appointment(
            conn,
            doctor_id=doctor["id"],
            patient_id=patient_id,
            patient_name=name,
            patient_email=email,
            patient_phone=phone,
            service_id=service["id"],
            service_name=service["name"],
            appointment_date=target_date.isoformat(),
            start_time=start_str,
            end_time=end_str,
            notes=notes,
        )
        event_id = calendar_utils.create_event(appointment, doctor["google_calendar_id"])
        if event_id:
            database.set_google_event_id(conn, appointment_id, event_id)

    email_utils.send_confirmation_email(appointment)

    return jsonify({"ok": True, "id": appointment_id})


@app.route("/confirmacion")
def confirmacion():
    return render_template(
        "confirmacion.html",
        clinic=config.CLINIC,
        servicio=request.args.get("servicio", ""),
        doctora=request.args.get("doctora", ""),
        fecha=request.args.get("fecha", ""),
        hora=request.args.get("hora", ""),
    )


# ---------------------------------------------------------------------------
# Panel de administración
# ---------------------------------------------------------------------------
def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        doctor_id = session.get("doctor_id")
        if not doctor_id:
            return redirect(url_for("admin_login"))
        with database.get_connection() as conn:
            if not database.get_doctor(conn, doctor_id):
                # La cuenta ya no existe (ej. se borró mientras seguía la
                # sesión abierta en otro dispositivo) — cierra sesión en vez
                # de tronar más adelante al intentar usar sus datos.
                session.pop("doctor_id", None)
                return redirect(url_for("admin_login"))
        return view(*args, **kwargs)
    return wrapped


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password", "")
        with database.get_connection() as conn:
            doctor = database.get_doctor_by_email(conn, email)
        if doctor and check_password_hash(doctor["password_hash"], password):
            session["doctor_id"] = doctor["id"]
            return redirect(url_for("admin_dashboard"))
        flash("Correo o contraseña incorrectos.")
    return render_template("admin_login.html", clinic=config.CLINIC)


@app.route("/admin/invitacion/<token>", methods=["GET", "POST"])
def doctor_signup(token):
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with database.get_connection() as conn:
        invite = database.get_invite(conn, token)

    if not invite or invite["used_at"] or invite["expires_at"] < now_str:
        return render_template("invite_invalid.html", clinic=config.CLINIC)

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        error = None
        if not name or not email:
            error = "Nombre y correo son obligatorios."
        elif len(password) < 6:
            error = "La contraseña debe tener al menos 6 caracteres."
        elif password != confirm:
            error = "Las contraseñas no coinciden."

        with database.get_connection() as conn:
            if not error and database.get_doctor_by_email(conn, email):
                error = "Ya existe una cuenta con ese correo."

        if error:
            flash(error)
            return render_template("doctor_signup.html", clinic=config.CLINIC)

        with database.get_connection() as conn:
            doctor_id = database.create_doctor(conn, name, email, generate_password_hash(password))
            database.mark_invite_used(conn, token)

        session["doctor_id"] = doctor_id
        return redirect(url_for("admin_dashboard"))

    return render_template("doctor_signup.html", clinic=config.CLINIC)


@app.route("/admin/logout")
def admin_logout():
    session.pop("doctor_id", None)
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    with database.get_connection() as conn:
        doctor = database.get_doctor(conn, session["doctor_id"])
        upcoming = database.get_upcoming_appointments(conn, doctor["id"])
        past = database.get_past_appointments(conn, doctor["id"])
    return render_template(
        "admin_dashboard.html",
        clinic=config.CLINIC,
        doctor=doctor,
        upcoming=upcoming,
        past=past,
        email_configured=email_utils.is_email_configured(),
        calendar_configured=calendar_utils.is_calendar_configured(doctor["google_calendar_id"]),
    )


@app.route("/admin/citas/<int:appointment_id>/cancelar", methods=["POST"])
@admin_required
def admin_cancel(appointment_id):
    with database.get_connection() as conn:
        appointment = database.get_appointment(conn, appointment_id)
        if not appointment or appointment["doctor_id"] != session["doctor_id"]:
            return redirect(url_for("admin_dashboard"))
        doctor = database.get_doctor(conn, session["doctor_id"])
        database.cancel_appointment(conn, appointment_id)
    if appointment["google_event_id"]:
        calendar_utils.delete_event(appointment["google_event_id"], doctor["google_calendar_id"])
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/perfil", methods=["GET", "POST"])
@admin_required
def admin_profile():
    with database.get_connection() as conn:
        doctor = database.get_doctor(conn, session["doctor_id"])
        if request.method == "POST":
            action = request.form.get("action")
            if action == "calendar":
                calendar_id = (request.form.get("google_calendar_id") or "").strip()
                database.update_doctor_calendar(conn, doctor["id"], calendar_id or None)
                flash("Calendario actualizado.")
            elif action == "password":
                current = request.form.get("current_password", "")
                new = request.form.get("new_password", "")
                confirm = request.form.get("confirm_password", "")
                if not check_password_hash(doctor["password_hash"], current):
                    flash("La contraseña actual no es correcta.")
                elif len(new) < 6:
                    flash("La nueva contraseña debe tener al menos 6 caracteres.")
                elif new != confirm:
                    flash("Las contraseñas nuevas no coinciden.")
                else:
                    database.update_doctor_password(conn, doctor["id"], generate_password_hash(new))
                    flash("Contraseña actualizada.")
            doctor = database.get_doctor(conn, doctor["id"])
    return render_template(
        "admin_profile.html",
        clinic=config.CLINIC,
        doctor=doctor,
        service_account_configured=bool(config.GOOGLE_SERVICE_ACCOUNT_FILE),
    )


@app.route("/admin/pacientes")
@admin_required
def admin_patients():
    with database.get_connection() as conn:
        patients = database.list_patients(conn)
    return render_template("admin_patients.html", clinic=config.CLINIC, patients=patients)


@app.route("/admin/pacientes/nuevo", methods=["GET", "POST"])
@admin_required
def admin_new_patient():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip() or None
        phone = (request.form.get("phone") or "").strip()

        if not name:
            flash("El nombre es obligatorio.")
            return render_template("admin_new_patient.html", clinic=config.CLINIC)

        with database.get_connection() as conn:
            if email and database.email_in_use(conn, email):
                flash("Ya existe un paciente con ese correo.")
                return render_template("admin_new_patient.html", clinic=config.CLINIC)
            patient_id = database.create_manual_patient(conn, name, email, phone)

        return redirect(url_for("admin_patient_profile", patient_id=patient_id))

    return render_template("admin_new_patient.html", clinic=config.CLINIC)


@app.route("/admin/pacientes/<int:patient_id>")
@admin_required
def admin_patient_profile(patient_id):
    with database.get_connection() as conn:
        patient = database.get_patient(conn, patient_id)
        if not patient:
            return redirect(url_for("admin_patients"))
        appointments = database.get_appointments_for_patient(conn, patient_id)
        notes = database.get_clinical_notes(conn, patient_id)
        history = database.get_clinical_history(conn, patient_id)
        documents = database.list_patient_documents(conn, patient_id)
    return render_template(
        "admin_patient_profile.html",
        clinic=config.CLINIC,
        patient=patient,
        appointments=appointments,
        notes=notes,
        history=history,
        documents=documents,
    )


@app.route("/admin/pacientes/<int:patient_id>/notas", methods=["POST"])
@admin_required
def admin_add_note(patient_id):
    note = (request.form.get("note") or "").strip()
    if note:
        with database.get_connection() as conn:
            patient = database.get_patient(conn, patient_id)
            if patient:
                database.add_clinical_note(conn, patient_id, note)
    return redirect(url_for("admin_patient_profile", patient_id=patient_id))


@app.route("/admin/pacientes/<int:patient_id>/citas/nueva", methods=["GET", "POST"])
@admin_required
def admin_new_appointment(patient_id):
    with database.get_connection() as conn:
        patient = database.get_patient(conn, patient_id)
        if not patient:
            return redirect(url_for("admin_patients"))
        doctor = database.get_doctor(conn, session["doctor_id"])

    if request.method == "POST":
        service_id = (request.form.get("servicio") or "").strip()
        date_str = (request.form.get("fecha") or "").strip()
        start_time_str = (request.form.get("hora") or "").strip()
        service = get_service(service_id)

        error = None
        target_date = start_time = None
        if not service:
            error = "Selecciona un servicio válido."
        else:
            try:
                target_date = date.fromisoformat(date_str)
                start_time = parse_hm(start_time_str)
            except ValueError:
                error = "Fecha u hora inválida."

        if not error:
            end_time = add_minutes(start_time, service["duration_minutes"])
            start_str, end_str = start_time.strftime("%H:%M"), end_time.strftime("%H:%M")
            valid_slots = compute_slots(target_date, service["duration_minutes"], doctor["id"])
            if start_str not in valid_slots:
                error = "Ese horario ya no está disponible. Elige otro."

        if error:
            flash(error)
            return redirect(url_for("admin_new_appointment", patient_id=patient_id))

        appointment_data = {
            "patient_name": patient["name"],
            "patient_email": patient["email"] or "",
            "patient_phone": patient["phone"] or "",
            "service_name": service["name"],
            "appointment_date": target_date.isoformat(),
            "start_time": start_str,
            "end_time": end_str,
            "notes": "",
        }
        with database.get_connection() as conn:
            appointment_id = database.create_appointment(
                conn,
                doctor_id=doctor["id"],
                patient_id=patient_id,
                patient_name=patient["name"],
                patient_email=patient["email"] or "",
                patient_phone=patient["phone"] or "",
                service_id=service["id"],
                service_name=service["name"],
                appointment_date=target_date.isoformat(),
                start_time=start_str,
                end_time=end_str,
                notes="",
            )
            event_id = calendar_utils.create_event(appointment_data, doctor["google_calendar_id"])
            if event_id:
                database.set_google_event_id(conn, appointment_id, event_id)

        if appointment_data["patient_email"]:
            email_utils.send_confirmation_email(appointment_data)

        flash("Cita agendada.")
        return redirect(url_for("admin_patient_profile", patient_id=patient_id))

    today = date.today()
    max_date = today + timedelta(days=config.BOOKING_WINDOW_DAYS)
    return render_template(
        "admin_new_appointment.html",
        clinic=config.CLINIC,
        patient=patient,
        doctor=doctor,
        services=config.SERVICES,
        min_date=today.isoformat(),
        max_date=max_date.isoformat(),
    )


# ---------------------------------------------------------------------------
# Registro rápido de paciente nuevo (ej. desde el iPad en el consultorio)
# ---------------------------------------------------------------------------
@app.route("/admin/checkin", methods=["GET", "POST"])
@admin_required
def admin_checkin():
    with database.get_connection() as conn:
        doctor = database.get_doctor(conn, session["doctor_id"])

    if request.method == "POST":
        name = (request.form.get("nombre") or "").strip()
        email = (request.form.get("email") or "").strip() or None
        phone = (request.form.get("telefono") or "").strip()
        service_id = (request.form.get("servicio") or "").strip()
        service = get_service(service_id)

        if not name or not service:
            flash("Completa tu nombre y el servicio.")
            return redirect(url_for("admin_checkin"))

        now = datetime.now()
        start_time = now.time().replace(second=0, microsecond=0)
        end_time = add_minutes(start_time, service["duration_minutes"])
        start_str, end_str = start_time.strftime("%H:%M"), end_time.strftime("%H:%M")

        appointment_data = {
            "patient_name": name,
            "patient_email": email or "",
            "patient_phone": phone or "",
            "service_name": service["name"],
            "appointment_date": now.date().isoformat(),
            "start_time": start_str,
            "end_time": end_str,
            "notes": "",
        }

        with database.get_connection() as conn:
            if email:
                patient_id = database.get_or_create_patient(conn, name, email, phone)
            else:
                patient_id = database.create_manual_patient(conn, name, None, phone)

            appointment_id = database.create_appointment(
                conn,
                doctor_id=doctor["id"],
                patient_id=patient_id,
                patient_name=name,
                patient_email=email or "",
                patient_phone=phone or "",
                service_id=service["id"],
                service_name=service["name"],
                appointment_date=now.date().isoformat(),
                start_time=start_str,
                end_time=end_str,
                notes="",
            )
            event_id = calendar_utils.create_event(appointment_data, doctor["google_calendar_id"])
            if event_id:
                database.set_google_event_id(conn, appointment_id, event_id)

        if email:
            email_utils.send_confirmation_email(appointment_data)

        return render_template(
            "admin_checkin_done.html", clinic=config.CLINIC, patient_name=name,
        )

    return render_template("admin_checkin.html", clinic=config.CLINIC, services=config.SERVICES)


# ---------------------------------------------------------------------------
# Historia clínica
# ---------------------------------------------------------------------------
CLINICAL_HISTORY_FIELDS = [
    "expediente_number", "age", "occupation", "phone", "emergency_contact",
    "referred_by", "reason_for_visit", "allergies", "q1_good_health",
    "q2_hospitalized", "q3_medical_treatment", "anesthesia_reaction",
    "pregnancy_status", "pregnancy_weeks",
]


@app.route("/admin/pacientes/<int:patient_id>/historia", methods=["GET", "POST"])
@admin_required
def admin_clinical_history(patient_id):
    with database.get_connection() as conn:
        patient = database.get_patient(conn, patient_id)
        if not patient:
            return redirect(url_for("admin_patients"))

        if request.method == "POST":
            fields = {
                name: (request.form.get(name, "") or "").strip()
                for name in CLINICAL_HISTORY_FIELDS
            }
            family_history = {
                row_key: {
                    col: (request.form.get(f"fh_{row_key}_{col}", "") or "").strip()
                    for col in ("padre", "madre", "paciente")
                }
                for row_key in clinical_history_pdf.FAMILY_HISTORY_ROWS
            }
            fields["family_history"] = json.dumps(family_history)
            database.upsert_clinical_history(conn, patient_id, **fields)
            flash("Historia clínica guardada.")
            return redirect(url_for("admin_clinical_history", patient_id=patient_id))

        history = database.get_clinical_history(conn, patient_id)
        family_history = json.loads(history["family_history"]) if history else {}
        next_expediente = history["expediente_number"] if history else database.next_expediente_number(conn)
        treatment_entries = database.list_treatment_entries(conn, patient_id)

    return render_template(
        "admin_clinical_history.html",
        clinic=config.CLINIC,
        patient=patient,
        history=history,
        next_expediente=next_expediente,
        family_rows=clinical_history_pdf.FAMILY_HISTORY_ROWS,
        family_labels=clinical_history_pdf.FAMILY_HISTORY_LABELS,
        family_history=family_history,
        treatment_entries=treatment_entries,
        today=date.today().isoformat(),
    )


@app.route("/admin/pacientes/<int:patient_id>/historia.pdf")
@admin_required
def admin_clinical_history_pdf(patient_id):
    with database.get_connection() as conn:
        patient = database.get_patient(conn, patient_id)
        history = database.get_clinical_history(conn, patient_id)
        if not patient or not history:
            flash("Primero guarda la historia clínica para poder generar el PDF.")
            return redirect(url_for("admin_clinical_history", patient_id=patient_id))
        treatment_entries = database.list_treatment_entries(conn, patient_id)

    pdf_bytes = clinical_history_pdf.generate(dict(patient), dict(history), treatment_entries)
    safe_name = secure_filename(patient["name"]) or "paciente"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="historia_{safe_name}.pdf"'},
    )


@app.route("/admin/pacientes/<int:patient_id>/tratamientos", methods=["POST"])
@admin_required
def admin_add_treatment(patient_id):
    entry_date = (request.form.get("entry_date") or "").strip()
    tooth = (request.form.get("tooth") or "").strip()
    diagnosis = (request.form.get("diagnosis") or "").strip()
    treatment = (request.form.get("treatment") or "").strip()
    if entry_date:
        with database.get_connection() as conn:
            patient = database.get_patient(conn, patient_id)
            if patient:
                database.add_treatment_entry(conn, patient_id, entry_date, tooth, diagnosis, treatment)
    return redirect(url_for("admin_clinical_history", patient_id=patient_id))


# ---------------------------------------------------------------------------
# Documentos de pacientes (historias clínicas en PDF ya existentes)
# ---------------------------------------------------------------------------
@app.route("/admin/pacientes/<int:patient_id>/documentos", methods=["POST"])
@admin_required
def admin_upload_document(patient_id):
    file = request.files.get("document")
    if not file or not file.filename:
        flash("Selecciona un archivo PDF.")
        return redirect(url_for("admin_patient_profile", patient_id=patient_id))
    if not file.filename.lower().endswith(".pdf"):
        flash("Solo se permiten archivos PDF.")
        return redirect(url_for("admin_patient_profile", patient_id=patient_id))

    with database.get_connection() as conn:
        patient = database.get_patient(conn, patient_id)
        if not patient:
            return redirect(url_for("admin_patients"))
        os.makedirs(config.UPLOAD_DIR, exist_ok=True)
        stored_name = f"{uuid.uuid4().hex}.pdf"
        file.save(os.path.join(config.UPLOAD_DIR, stored_name))
        database.add_patient_document(
            conn, patient_id, session["doctor_id"], stored_name, file.filename
        )
    flash("Documento subido.")
    return redirect(url_for("admin_patient_profile", patient_id=patient_id))


@app.route("/admin/documentos/<int:document_id>")
@admin_required
def admin_download_document(document_id):
    with database.get_connection() as conn:
        document = database.get_patient_document(conn, document_id)
    if not document:
        return redirect(url_for("admin_patients"))
    return send_from_directory(
        config.UPLOAD_DIR, document["filename"],
        as_attachment=True, download_name=document["original_filename"],
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", debug=True, port=5000)
