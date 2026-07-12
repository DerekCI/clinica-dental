import logging
from datetime import datetime, timedelta, date, time
from functools import wraps

from dotenv import load_dotenv
load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

from flask import Flask, render_template, request, redirect, url_for, session, jsonify, flash

import config
import database
import email_utils
import calendar_utils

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


def compute_slots(target_date, duration_minutes):
    """Devuelve lista de horas de inicio ('HH:MM') disponibles para ese día
    y esa duración de servicio, respetando horario del negocio, huecos ya
    ocupados y el tiempo mínimo de anticipación."""
    weekday = target_date.weekday()
    hours = config.BUSINESS_HOURS.get(weekday)
    if not hours:
        return []

    open_t, close_t = parse_hm(hours[0]), parse_hm(hours[1])
    now = datetime.now()
    earliest_allowed = now + timedelta(minutes=config.MIN_LEAD_MINUTES)

    with database.get_connection() as conn:
        existing = database.get_appointments_for_date(conn, target_date.isoformat())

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
    return render_template(
        "agendar.html",
        clinic=config.CLINIC,
        services=config.SERVICES,
        min_date=today.isoformat(),
        max_date=max_date.isoformat(),
    )


@app.route("/api/disponibilidad")
def api_disponibilidad():
    date_str = request.args.get("fecha", "")
    service_id = request.args.get("servicio", "")
    service = get_service(service_id)
    if not service:
        return jsonify({"error": "Servicio inválido"}), 400
    try:
        target_date = date.fromisoformat(date_str)
    except ValueError:
        return jsonify({"error": "Fecha inválida"}), 400

    today = date.today()
    if target_date < today or target_date > today + timedelta(days=config.BOOKING_WINDOW_DAYS):
        return jsonify({"slots": []})

    slots = compute_slots(target_date, service["duration_minutes"])
    return jsonify({"slots": slots})


@app.route("/api/citas", methods=["POST"])
def api_crear_cita():
    data = request.get_json(silent=True) or request.form
    service_id = (data.get("servicio") or "").strip()
    date_str = (data.get("fecha") or "").strip()
    start_time_str = (data.get("hora") or "").strip()
    name = (data.get("nombre") or "").strip()
    email = (data.get("email") or "").strip()
    phone = (data.get("telefono") or "").strip()
    notes = (data.get("notas") or "").strip()

    service = get_service(service_id)
    if not service:
        return jsonify({"error": "Selecciona un servicio válido."}), 400
    if not name or not email or not phone:
        return jsonify({"error": "Completa nombre, correo y teléfono."}), 400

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

    valid_slots = compute_slots(target_date, service["duration_minutes"])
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
        event_id = calendar_utils.create_event(appointment)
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
        fecha=request.args.get("fecha", ""),
        hora=request.args.get("hora", ""),
    )


# ---------------------------------------------------------------------------
# Panel de administración
# ---------------------------------------------------------------------------
def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)
    return wrapped


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        password = request.form.get("password", "")
        if password == config.ADMIN_PASSWORD:
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))
        flash("Contraseña incorrecta.")
    return render_template("admin_login.html", clinic=config.CLINIC)


@app.route("/admin/logout")
def admin_logout():
    session.pop("is_admin", None)
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    with database.get_connection() as conn:
        upcoming = database.get_upcoming_appointments(conn)
        past = database.get_past_appointments(conn)
    return render_template(
        "admin_dashboard.html",
        clinic=config.CLINIC,
        upcoming=upcoming,
        past=past,
        email_configured=email_utils.is_email_configured(),
        calendar_configured=calendar_utils.is_calendar_configured(),
    )


@app.route("/admin/citas/<int:appointment_id>/cancelar", methods=["POST"])
@admin_required
def admin_cancel(appointment_id):
    with database.get_connection() as conn:
        appointment = database.get_appointment(conn, appointment_id)
        database.cancel_appointment(conn, appointment_id)
    if appointment and appointment["google_event_id"]:
        calendar_utils.delete_event(appointment["google_event_id"])
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/pacientes")
@admin_required
def admin_patients():
    with database.get_connection() as conn:
        patients = database.list_patients(conn)
    return render_template("admin_patients.html", clinic=config.CLINIC, patients=patients)


@app.route("/admin/pacientes/<int:patient_id>")
@admin_required
def admin_patient_profile(patient_id):
    with database.get_connection() as conn:
        patient = database.get_patient(conn, patient_id)
        if not patient:
            return redirect(url_for("admin_patients"))
        appointments = database.get_appointments_for_patient(conn, patient_id)
        notes = database.get_clinical_notes(conn, patient_id)
    return render_template(
        "admin_patient_profile.html",
        clinic=config.CLINIC,
        patient=patient,
        appointments=appointments,
        notes=notes,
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


if __name__ == "__main__":
    app.run(debug=True, port=5000)
