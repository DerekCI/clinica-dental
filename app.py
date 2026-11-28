import hmac
import json
import logging
import os
import secrets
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
import clinic_settings
import clinical_history_pdf
import jobs
import mail_secrets
import timeutil

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=config.SESSION_COOKIE_SECURE,
    MAX_CONTENT_LENGTH=20 * 1024 * 1024,  # PDFs de hasta 20 MB
)

database.init_db()

WEEKDAY_LABELS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


# ---------------------------------------------------------------------------
# Protección CSRF: cada formulario (y cada llamada a /api/) debe incluir un
# token secreto ligado a la sesión, para que otra página web no pueda
# enviar formularios en nombre de una doctora con sesión abierta.
# ---------------------------------------------------------------------------
def csrf_token():
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


app.jinja_env.globals["csrf_token"] = csrf_token


def _csrf_fallback_target():
    """A dónde regresar si el token no es válido: la misma página si se
    puede abrir con GET, o el inicio correspondiente."""
    try:
        app.url_map.bind("").match(request.path, method="GET")
        return request.path
    except Exception:
        return url_for("admin_dashboard") if request.path.startswith("/admin") else url_for("home")


@app.before_request
def csrf_protect():
    if request.method != "POST":
        return None
    expected = session.get("_csrf")
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if expected and sent and hmac.compare_digest(sent, expected):
        return None
    message = "La página expiró por seguridad. Recarga la página e intenta de nuevo."
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), 400
    flash(message)
    return redirect(_csrf_fallback_target())


# ---------------------------------------------------------------------------
# Helpers de disponibilidad
# ---------------------------------------------------------------------------
def get_service(service_id, include_hidden=False):
    return clinic_settings.get_service(service_id, include_hidden)


def parse_hm(hm_str):
    h, m = hm_str.split(":")
    return time(int(h), int(m))


def add_minutes(t, minutes):
    dt = datetime.combine(date.today(), t) + timedelta(minutes=minutes)
    return dt.time()


def booking_window():
    today = timeutil.today()
    return today, today + timedelta(days=config.BOOKING_WINDOW_DAYS)


def hours_for(conn, doctor_id, weekday):
    """Horario (open, close) de la doctora ese día de la semana, o None si
    no trabaja. Si no ha definido su horario, se usa el de la clínica."""
    custom = database.get_doctor_hours(conn, doctor_id)
    if custom:
        return custom.get(weekday)
    return clinic_settings.business_hours(conn).get(weekday)


def compute_slots(target_date, duration_minutes, doctor_id, exclude_appointment_id=None):
    """Devuelve lista de horas de inicio ('HH:MM') disponibles para ese día,
    esa doctora y esa duración de servicio, respetando su horario, sus días
    libres, huecos ya ocupados en su agenda y el tiempo mínimo de
    anticipación. exclude_appointment_id permite ignorar la propia cita al
    reagendarla."""
    with database.get_connection() as conn:
        hours = hours_for(conn, doctor_id, target_date.weekday())
        if not hours:
            return []
        if database.is_on_time_off(conn, doctor_id, target_date.isoformat()):
            return []
        existing = [
            row for row in database.get_appointments_for_date(conn, target_date.isoformat(), doctor_id)
            if row["id"] != exclude_appointment_id
        ]

    open_t, close_t = parse_hm(hours[0]), parse_hm(hours[1])
    now = timeutil.now()
    earliest_allowed = now + timedelta(minutes=config.MIN_LEAD_MINUTES)

    slots = []
    cursor = datetime.combine(target_date, open_t)
    close_dt = datetime.combine(target_date, close_t)
    step = timedelta(minutes=config.SLOT_INTERVAL_MINUTES)

    while cursor + timedelta(minutes=duration_minutes) <= close_dt:
        start_time = cursor.time()
        end_time = (cursor + timedelta(minutes=duration_minutes)).time()
        start_str, end_str = start_time.strftime("%H:%M"), end_time.strftime("%H:%M")

        if cursor < earliest_allowed:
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


def reminder_mark(target_date, start_str):
    """Si la cita empieza antes de que tocara mandar el recordatorio, el
    correo de confirmación ya cumple esa función: se marca como enviado
    para no mandar dos correos seguidos."""
    start_dt = datetime.combine(target_date, parse_hm(start_str))
    if start_dt - timeutil.now() <= timedelta(hours=config.REMINDER_HOURS_BEFORE):
        return timeutil.now_str()
    return None


def appointment_start(appointment):
    return datetime.strptime(
        f"{appointment['appointment_date']} {appointment['start_time']}", "%Y-%m-%d %H:%M"
    )


# ---------------------------------------------------------------------------
# Páginas públicas
# ---------------------------------------------------------------------------
@app.route("/")
def home():
    return render_template(
        "index.html",
        clinic=clinic_settings.clinic(),
        services=clinic_settings.services(),
        hours=clinic_settings.hours_display(),
    )


@app.route("/agendar")
def agendar():
    min_date, max_date = booking_window()
    with database.get_connection() as conn:
        doctors = database.list_doctors(conn)
    return render_template(
        "agendar.html",
        clinic=clinic_settings.clinic(),
        services=clinic_settings.services(),
        doctors=doctors,
        min_date=min_date.isoformat(),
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

    min_date, max_date = booking_window()
    if target_date < min_date or target_date > max_date:
        return jsonify({"slots": []})

    # Al reagendar, la propia cita del paciente no debe contar como ocupada.
    exclude_id = None
    token = request.args.get("cita")
    if token:
        with database.get_connection() as conn:
            own = database.get_appointment_by_token(conn, token)
        if own and own["doctor_id"] == int(doctor_id_raw):
            exclude_id = own["id"]

    slots = compute_slots(target_date, service["duration_minutes"], int(doctor_id_raw), exclude_id)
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

    min_date, max_date = booking_window()
    if target_date < min_date or target_date > max_date:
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
        "doctor_name": doctor["name"],
        "doctor_email": doctor["email"],
        "appointment_date": target_date.isoformat(),
        "start_time": start_str,
        "end_time": end_str,
        "notes": notes,
    }
    token = secrets.token_urlsafe(16)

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
            manage_token=token,
            reminder_sent_at=reminder_mark(target_date, start_str),
        )
        if appointment_id is None:
            return jsonify({"error": "Ese horario se acaba de ocupar. Elige otro."}), 409
        event_id = calendar_utils.create_event(appointment, doctor["google_calendar_id"])
        if event_id:
            database.set_google_event_id(conn, appointment_id, event_id)

    email_utils.send_confirmation_email(appointment, email_utils.manage_url(token))

    return jsonify({
        "ok": True,
        "id": appointment_id,
        "manage_url": url_for("cita", token=token, nueva=1),
    })


# ---------------------------------------------------------------------------
# Página del paciente para ver, cancelar o reagendar su cita (enlace secreto
# que recibe en su correo y al terminar de agendar)
# ---------------------------------------------------------------------------
def _load_cita(token):
    with database.get_connection() as conn:
        return database.get_appointment_by_token(conn, token)


def _is_changeable(appointment):
    return appointment["status"] == "confirmed" and appointment_start(appointment) > timeutil.now()


@app.route("/cita/<token>")
def cita(token):
    appointment = _load_cita(token)
    context = {"clinic": clinic_settings.clinic(), "appointment": appointment, "token": token}
    if appointment:
        min_date, max_date = booking_window()
        context.update(
            nueva=request.args.get("nueva") == "1",
            fecha_texto=timeutil.format_date_es(appointment["appointment_date"]),
            cancelled=appointment["status"] == "cancelled",
            past=appointment_start(appointment) <= timeutil.now(),
            changeable=_is_changeable(appointment),
            service=get_service(appointment["service_id"], include_hidden=True),
            min_date=min_date.isoformat(),
            max_date=max_date.isoformat(),
        )
    return render_template("cita.html", **context), (200 if appointment else 404)


@app.route("/cita/<token>/cancelar", methods=["POST"])
def cita_cancelar(token):
    appointment = _load_cita(token)
    if not appointment:
        return redirect(url_for("cita", token=token))
    if not _is_changeable(appointment):
        flash("Esta cita ya no se puede cancelar.")
        return redirect(url_for("cita", token=token))

    with database.get_connection() as conn:
        database.cancel_appointment(conn, appointment["id"])
    if appointment["google_event_id"]:
        calendar_utils.delete_event(appointment["google_event_id"], appointment["doctor_calendar_id"])
    flash("Tu cita fue cancelada.")
    return redirect(url_for("cita", token=token))


@app.route("/cita/<token>/reagendar", methods=["POST"])
def cita_reagendar(token):
    appointment = _load_cita(token)
    if not appointment:
        return redirect(url_for("cita", token=token))
    if not _is_changeable(appointment):
        flash("Esta cita ya no se puede cambiar.")
        return redirect(url_for("cita", token=token))

    service = get_service(appointment["service_id"], include_hidden=True)
    try:
        target_date = date.fromisoformat((request.form.get("fecha") or "").strip())
        start_time = parse_hm((request.form.get("hora") or "").strip())
    except ValueError:
        flash("Elige una fecha y un horario válidos.")
        return redirect(url_for("cita", token=token))

    min_date, max_date = booking_window()
    if not service or target_date < min_date or target_date > max_date:
        flash("Elige una fecha y un horario válidos.")
        return redirect(url_for("cita", token=token))

    end_time = add_minutes(start_time, service["duration_minutes"])
    start_str, end_str = start_time.strftime("%H:%M"), end_time.strftime("%H:%M")
    valid_slots = compute_slots(
        target_date, service["duration_minutes"], appointment["doctor_id"], appointment["id"]
    )
    if start_str not in valid_slots:
        flash("Ese horario ya no está disponible. Elige otro.")
        return redirect(url_for("cita", token=token))

    with database.get_connection() as conn:
        moved = database.reschedule_appointment(
            conn, appointment["id"], appointment["doctor_id"], target_date.isoformat(),
            start_str, end_str, reminder_sent_at=reminder_mark(target_date, start_str),
        )
    if not moved:
        flash("Ese horario se acaba de ocupar. Elige otro.")
        return redirect(url_for("cita", token=token))

    updated = dict(appointment)
    updated.update(appointment_date=target_date.isoformat(), start_time=start_str, end_time=end_str)

    # En Google Calendar se reemplaza el evento por uno con el nuevo horario.
    if appointment["google_event_id"]:
        calendar_utils.delete_event(appointment["google_event_id"], appointment["doctor_calendar_id"])
    event_id = calendar_utils.create_event(updated, appointment["doctor_calendar_id"])
    with database.get_connection() as conn:
        database.set_google_event_id(conn, appointment["id"], event_id)

    email_utils.send_reschedule_email(updated, email_utils.manage_url(token))
    flash("¡Listo! Tu cita fue cambiada.")
    return redirect(url_for("cita", token=token))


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


def _start_doctor_session(doctor_id):
    # Sesión nueva al iniciar sesión (evita reutilizar una sesión previa).
    session.clear()
    session["doctor_id"] = doctor_id


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password", "")
        with database.get_connection() as conn:
            doctor = database.get_doctor_by_email(conn, email)
        if doctor and check_password_hash(doctor["password_hash"], password):
            _start_doctor_session(doctor["id"])
            return redirect(url_for("admin_dashboard"))
        flash("Correo o contraseña incorrectos.")
    return render_template("admin_login.html", clinic=clinic_settings.clinic())


@app.route("/admin/invitacion/<token>", methods=["GET", "POST"])
def doctor_signup(token):
    now_str = timeutil.now_str()
    with database.get_connection() as conn:
        invite = database.get_invite(conn, token)

    if not invite or invite["used_at"] or invite["expires_at"] < now_str:
        return render_template("invite_invalid.html", clinic=clinic_settings.clinic())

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
            return render_template("doctor_signup.html", clinic=clinic_settings.clinic())

        with database.get_connection() as conn:
            doctor_id = database.create_doctor(conn, name, email, generate_password_hash(password))
            database.mark_invite_used(conn, token)

        _start_doctor_session(doctor_id)
        return redirect(url_for("admin_dashboard"))

    return render_template("doctor_signup.html", clinic=clinic_settings.clinic())


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    now_str = timeutil.now_str()
    with database.get_connection() as conn:
        doctor = database.get_doctor(conn, session["doctor_id"])
        upcoming = database.get_upcoming_appointments(conn, doctor["id"], now_str)
        past = database.get_past_appointments(conn, doctor["id"], now_str)
    return render_template(
        "admin_dashboard.html",
        clinic=clinic_settings.clinic(),
        doctor=doctor,
        upcoming=upcoming,
        past=past,
        email_configured=bool(email_utils.doctor_sender(doctor) or email_utils.is_email_configured()),
        calendar_configured=calendar_utils.is_calendar_configured(doctor["google_calendar_id"]),
    )


AGENDA_PX_PER_MIN = 1.4


def _to_min(hm):
    h, m = hm.split(":")
    return int(h) * 60 + int(m)


@app.route("/admin/agenda")
@admin_required
def admin_agenda():
    """Agenda de la doctora en cuadrícula: una semana (lunes a domingo)."""
    today = timeutil.today()
    try:
        ref = date.fromisoformat(request.args.get("fecha") or "")
    except ValueError:
        ref = today
    monday = ref - timedelta(days=ref.weekday())
    days = [monday + timedelta(days=i) for i in range(7)]

    with database.get_connection() as conn:
        doctor = database.get_doctor(conn, session["doctor_id"])
        appts = database.get_appointments_between(
            conn, doctor["id"], days[0].isoformat(), days[-1].isoformat()
        )
        time_off = {
            d.isoformat(): r for d in days
            for r in database.list_time_off(conn, doctor["id"], d.isoformat())
            if r["start_date"] <= d.isoformat() <= r["end_date"]
        }
        hours = {d: hours_for(conn, doctor["id"], d.weekday()) for d in days}

    by_day = {d.isoformat(): [] for d in days}
    for a in appts:
        by_day[a["appointment_date"]].append(a)

    # Rango de horas a dibujar: del horario más temprano al más tarde de la
    # semana, ampliado si hay citas fuera de horario (ej. registro en consultorio).
    starts = [_to_min(h[0]) for h in hours.values() if h] + [_to_min(a["start_time"]) for a in appts]
    ends = [_to_min(h[1]) for h in hours.values() if h] + [_to_min(a["end_time"]) for a in appts]
    grid_start = (min(starts) // 60) * 60 if starts else 9 * 60
    grid_end = -(-max(ends) // 60) * 60 if ends else 18 * 60
    px = AGENDA_PX_PER_MIN

    def box(start_min, end_min):
        top = max(start_min, grid_start) - grid_start
        bottom = min(end_min, grid_end) - grid_start
        return f"top:{top * px:.0f}px;height:{max(bottom - top, 0) * px:.0f}px"

    all_services = clinic_settings.services(include_hidden=True)
    service_index = {s["id"]: i for i, s in enumerate(all_services)}
    now = timeutil.now()
    columns = []
    for d in days:
        iso = d.isoformat()
        h = hours[d]
        off = time_off.get(iso)
        closed_blocks = []
        if off or not h:
            closed_blocks.append(box(grid_start, grid_end))
        else:
            if _to_min(h[0]) > grid_start:
                closed_blocks.append(box(grid_start, _to_min(h[0])))
            if _to_min(h[1]) < grid_end:
                closed_blocks.append(box(_to_min(h[1]), grid_end))
        items = []
        for a in by_day[iso]:
            s_min, e_min = _to_min(a["start_time"]), _to_min(a["end_time"])
            items.append({
                "a": a,
                "style": box(s_min, e_min),
                "short": e_min - s_min < 40,
                "color": service_index.get(a["service_id"], len(all_services)) % 6,
                "past": (iso, a["end_time"]) < (now.date().isoformat(), now.strftime("%H:%M")),
            })
        now_style = None
        if d == now.date():
            n = now.hour * 60 + now.minute
            if grid_start <= n <= grid_end:
                now_style = f"top:{(n - grid_start) * px:.0f}px"
        columns.append({
            "date": d,
            "label": timeutil.WEEKDAYS_ES[d.weekday()].capitalize(),
            "is_today": d == today,
            "hours": h,
            "off": off,
            "closed_blocks": closed_blocks,
            "appts": items,
            "count": len(items),
            "now_style": now_style,
        })
    # El domingo solo se muestra si ese día se trabaja o tiene citas.
    sunday = columns[6]
    if not sunday["hours"] and not sunday["count"]:
        columns = columns[:6]

    months = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
    first, last = days[0], days[-1]
    if first.month == last.month:
        title = f"{first.day} al {last.day} de {months[last.month - 1]} {last.year}"
    else:
        title = f"{first.day} {months[first.month - 1]} al {last.day} {months[last.month - 1]} {last.year}"

    return render_template(
        "admin_agenda.html",
        clinic=clinic_settings.clinic(),
        doctor=doctor,
        columns=columns,
        title=title,
        total=len(appts),
        hour_labels=[
            (f"{m // 60:02d}:00", f"top:{(m - grid_start) * px:.0f}px")
            for m in range(grid_start, grid_end, 60)
        ],
        grid_height=f"{(grid_end - grid_start) * px:.0f}px",
        hour_px=f"{60 * px:.0f}px",
        prev_week=(monday - timedelta(days=7)).isoformat(),
        next_week=(monday + timedelta(days=7)).isoformat(),
        this_week=monday == today - timedelta(days=today.weekday()),
        services=all_services,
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
    if appointment["status"] == "confirmed" and appointment["patient_email"]:
        notice = dict(appointment)
        notice["doctor_name"] = doctor["name"]
        notice["doctor_email"] = doctor["email"]
        email_utils.send_cancellation_email(notice)
        flash(f"Cita cancelada. Se le avisó por correo a {appointment['patient_name']}.")
    else:
        flash("Cita cancelada.")
    return redirect(url_for("admin_dashboard"))


def _weekly_hours_rows(conn, doctor_id):
    rows = []
    for weekday, label in enumerate(WEEKDAY_LABELS):
        hours = hours_for(conn, doctor_id, weekday)
        rows.append({
            "weekday": weekday,
            "label": label,
            "enabled": bool(hours),
            "open": hours[0] if hours else "09:00",
            "close": hours[1] if hours else "18:00",
        })
    return rows


def _parse_weekly_hours(form):
    """Lee la tabla de horario (dia_N, desde_N, hasta_N). Devuelve
    (horario, None) o (None, mensaje de error)."""
    hours = {}
    for weekday, label in enumerate(WEEKDAY_LABELS):
        if not form.get(f"dia_{weekday}"):
            hours[weekday] = None
            continue
        open_str = (form.get(f"desde_{weekday}") or "").strip()
        close_str = (form.get(f"hasta_{weekday}") or "").strip()
        try:
            open_t, close_t = parse_hm(open_str), parse_hm(close_str)
        except ValueError:
            return None, f"Revisa el horario del {label.lower()}."
        if open_t >= close_t:
            return None, f"El {label.lower()} la hora de salida debe ser después de la de entrada."
        hours[weekday] = (open_t.strftime("%H:%M"), close_t.strftime("%H:%M"))
    return hours, None


def _save_weekly_hours(conn, doctor_id, form):
    hours, error = _parse_weekly_hours(form)
    if not error:
        database.set_doctor_hours(conn, doctor_id, hours)
    return error


SERVICE_DURATIONS = list(range(15, 181, 15))


def _parse_service_form(form):
    """Devuelve (datos, None) o (None, mensaje de error)."""
    name = (form.get("name") or "").strip()
    description = (form.get("description") or "").strip()
    if not name:
        return None, "El servicio necesita un nombre."
    try:
        duration = int(form.get("duration_minutes") or 0)
    except ValueError:
        duration = 0
    if duration not in SERVICE_DURATIONS:
        return None, "Elige una duración válida."
    price_raw = (form.get("price") or "").replace("$", "").replace(",", "").strip()
    price = None
    if price_raw:
        try:
            price = int(float(price_raw))
        except ValueError:
            return None, f"El precio de \"{name}\" debe ser un número (ej. 500)."
        if price < 0:
            return None, "El precio no puede ser negativo."
    return {
        "name": name,
        "duration": duration,
        "description": description,
        "price": price,
        "price_from": bool(form.get("price_from")) and price is not None,
    }, None


@app.route("/admin/clinica", methods=["GET", "POST"])
@admin_required
def admin_clinic():
    """Datos de la clínica, servicios y horario general. Cualquier doctora
    puede editarlos; los cambios se ven al instante en el sitio."""
    with database.get_connection() as conn:
        doctor = database.get_doctor(conn, session["doctor_id"])
        if request.method == "POST":
            action = request.form.get("action")
            anchor = ""
            if action == "info":
                if not (request.form.get("name") or "").strip():
                    flash("La clínica necesita un nombre.")
                else:
                    clinic_settings.save_clinic(conn, request.form)
                    flash("Datos de la clínica guardados.")
                anchor = "#datos"
            elif action == "hours":
                hours, error = _parse_weekly_hours(request.form)
                if error:
                    flash(error)
                else:
                    clinic_settings.save_business_hours(conn, hours)
                    flash("Horario de la clínica guardado.")
                anchor = "#horario"
            elif action in ("service_add", "service_save"):
                data, error = _parse_service_form(request.form)
                service_id = request.form.get("service_id")
                if error:
                    flash(error)
                elif action == "service_add":
                    service_id = clinic_settings.add_service(conn, **data)
                    flash(f"Servicio \"{data['name']}\" agregado. Ya se puede agendar.")
                else:
                    clinic_settings.update_service(conn, service_id, **data)
                    flash(f"Servicio \"{data['name']}\" guardado.")
                anchor = f"#servicio-{service_id}" if service_id else "#servicios"
            elif action in ("service_hide", "service_show"):
                service_id = request.form.get("service_id")
                active = action == "service_show"
                if not active and len(clinic_settings.services(conn)) <= 1:
                    flash("Debe quedar al menos un servicio visible para que los pacientes puedan agendar.")
                else:
                    clinic_settings.set_service_active(conn, service_id, active)
                    flash("Servicio visible otra vez." if active else
                          "Servicio oculto: ya no se puede agendar, pero las citas que ya tenía se conservan.")
                anchor = f"#servicio-{service_id}"
            elif action in ("service_up", "service_down"):
                service_id = request.form.get("service_id")
                clinic_settings.move_service(conn, service_id, -1 if action == "service_up" else 1)
                anchor = f"#servicio-{service_id}"
            return redirect(url_for("admin_clinic") + anchor)

        clinic = clinic_settings.clinic(conn)
        services = clinic_settings.services(conn, include_hidden=True)
        hours = clinic_settings.business_hours(conn)
    hours_rows = [
        {
            "weekday": wd,
            "label": label,
            "enabled": bool(hours.get(wd)),
            "open": hours[wd][0] if hours.get(wd) else "09:00",
            "close": hours[wd][1] if hours.get(wd) else "18:00",
        }
        for wd, label in enumerate(WEEKDAY_LABELS)
    ]
    return render_template(
        "admin_clinic.html",
        clinic=clinic,
        doctor=doctor,
        services=services,
        durations=SERVICE_DURATIONS,
        hours_rows=hours_rows,
    )


@app.route("/admin/perfil", methods=["GET", "POST"])
@admin_required
def admin_profile():
    today = timeutil.today()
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
            elif action == "email":
                smtp_user = (request.form.get("smtp_user") or "").strip().lower()
                app_password = "".join((request.form.get("smtp_password") or "").split())
                if not smtp_user or "@" not in smtp_user:
                    flash("Escribe tu correo de Gmail.")
                elif len(app_password) != 16:
                    flash("La contraseña de aplicación debe tener 16 letras (Google la muestra en 4 grupos de 4).")
                else:
                    error = email_utils.check_gmail_login(smtp_user, app_password)
                    if error:
                        flash(error)
                    else:
                        database.set_doctor_smtp(conn, doctor["id"], smtp_user, mail_secrets.encrypt(app_password))
                        flash(f"¡Listo! Los correos a tus pacientes ahora salen de {smtp_user}.")
                return redirect(url_for("admin_profile") + "#correo")
            elif action == "email_remove":
                database.set_doctor_smtp(conn, doctor["id"], None, None)
                flash("Se desconectó tu correo.")
                return redirect(url_for("admin_profile") + "#correo")
            elif action == "hours":
                error = _save_weekly_hours(conn, doctor["id"], request.form)
                flash(error or "Horario guardado. Los pacientes ya solo pueden agendar en estos horarios.")
            elif action == "time_off":
                start_str = (request.form.get("start_date") or "").strip()
                end_str = (request.form.get("end_date") or "").strip() or start_str
                reason = (request.form.get("reason") or "").strip()
                try:
                    start_d, end_d = date.fromisoformat(start_str), date.fromisoformat(end_str)
                except ValueError:
                    start_d = end_d = None
                if not start_d or end_d < start_d:
                    flash("Revisa las fechas del día libre.")
                else:
                    database.add_time_off(conn, doctor["id"], start_d.isoformat(), end_d.isoformat(), reason)
                    pending = database.count_appointments_between(
                        conn, doctor["id"], start_d.isoformat(), end_d.isoformat()
                    )
                    if pending:
                        flash(
                            f"Día libre guardado. Ojo: ya tienes {pending} cita(s) confirmada(s) en esas "
                            f"fechas; cancélalas desde \"Citas\" si no las vas a atender."
                        )
                    else:
                        flash("Día libre guardado. Nadie podrá agendar contigo en esas fechas.")
            return redirect(url_for("admin_profile"))

        weekly_hours = _weekly_hours_rows(conn, doctor["id"])
        has_custom_hours = bool(database.get_doctor_hours(conn, doctor["id"]))
        time_off = database.list_time_off(conn, doctor["id"], today.isoformat())
    return render_template(
        "admin_profile.html",
        clinic=clinic_settings.clinic(),
        doctor=doctor,
        service_account_configured=bool(config.GOOGLE_SERVICE_ACCOUNT_FILE),
        email_connected=email_utils.doctor_sender(doctor) is not None,
        email_broken=bool(doctor["smtp_user"]) and email_utils.doctor_sender(doctor) is None,
        clinic_email_configured=email_utils.is_email_configured(),
        weekly_hours=weekly_hours,
        has_custom_hours=has_custom_hours,
        time_off=time_off,
        today=today.isoformat(),
        format_date=timeutil.format_date_es,
    )


@app.route("/admin/perfil/dias-libres/<int:time_off_id>/borrar", methods=["POST"])
@admin_required
def admin_delete_time_off(time_off_id):
    with database.get_connection() as conn:
        database.delete_time_off(conn, session["doctor_id"], time_off_id)
    flash("Día libre eliminado.")
    return redirect(url_for("admin_profile"))


@app.route("/admin/pacientes")
@admin_required
def admin_patients():
    with database.get_connection() as conn:
        patients = database.list_patients(conn)
    return render_template("admin_patients.html", clinic=clinic_settings.clinic(), patients=patients)


@app.route("/admin/pacientes/nuevo", methods=["GET", "POST"])
@admin_required
def admin_new_patient():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip() or None
        phone = (request.form.get("phone") or "").strip()

        if not name:
            flash("El nombre es obligatorio.")
            return render_template("admin_new_patient.html", clinic=clinic_settings.clinic())

        with database.get_connection() as conn:
            if email and database.email_in_use(conn, email):
                flash("Ya existe un paciente con ese correo.")
                return render_template("admin_new_patient.html", clinic=clinic_settings.clinic())
            patient_id = database.create_manual_patient(conn, name, email, phone)

        return redirect(url_for("admin_patient_profile", patient_id=patient_id))

    return render_template("admin_new_patient.html", clinic=clinic_settings.clinic())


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
        clinic=clinic_settings.clinic(),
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
            "doctor_name": doctor["name"],
            "doctor_email": doctor["email"],
            "appointment_date": target_date.isoformat(),
            "start_time": start_str,
            "end_time": end_str,
            "notes": "",
        }
        token = secrets.token_urlsafe(16)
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
                manage_token=token,
                reminder_sent_at=reminder_mark(target_date, start_str),
            )
            if appointment_id is None:
                flash("Ese horario se acaba de ocupar. Elige otro.")
                return redirect(url_for("admin_new_appointment", patient_id=patient_id))
            event_id = calendar_utils.create_event(appointment_data, doctor["google_calendar_id"])
            if event_id:
                database.set_google_event_id(conn, appointment_id, event_id)

        if appointment_data["patient_email"]:
            email_utils.send_confirmation_email(appointment_data, email_utils.manage_url(token))

        flash("Cita agendada.")
        return redirect(url_for("admin_patient_profile", patient_id=patient_id))

    min_date, max_date = booking_window()
    return render_template(
        "admin_new_appointment.html",
        clinic=clinic_settings.clinic(),
        patient=patient,
        doctor=doctor,
        services=clinic_settings.services(),
        min_date=min_date.isoformat(),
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

        now = timeutil.now()
        start_time = now.time().replace(second=0, microsecond=0)
        end_time = add_minutes(start_time, service["duration_minutes"])
        start_str, end_str = start_time.strftime("%H:%M"), end_time.strftime("%H:%M")

        appointment_data = {
            "patient_name": name,
            "patient_email": email or "",
            "patient_phone": phone or "",
            "service_name": service["name"],
            "doctor_name": doctor["name"],
            "doctor_email": doctor["email"],
            "appointment_date": now.date().isoformat(),
            "start_time": start_str,
            "end_time": end_str,
            "notes": "",
        }
        token = secrets.token_urlsafe(16)

        with database.get_connection() as conn:
            if email:
                patient_id = database.get_or_create_patient(conn, name, email, phone)
            else:
                patient_id = database.create_manual_patient(conn, name, None, phone)

            # El paciente ya está en el consultorio: se registra la visita
            # aunque se encime con otra cita.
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
                manage_token=token,
                reminder_sent_at=timeutil.now_str(),
                check_overlap=False,
            )
            event_id = calendar_utils.create_event(appointment_data, doctor["google_calendar_id"])
            if event_id:
                database.set_google_event_id(conn, appointment_id, event_id)

        if email:
            email_utils.send_confirmation_email(appointment_data)

        return render_template(
            "admin_checkin_done.html", clinic=clinic_settings.clinic(), patient_name=name,
        )

    return render_template("admin_checkin.html", clinic=clinic_settings.clinic(), services=clinic_settings.services())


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
        clinic=clinic_settings.clinic(),
        patient=patient,
        history=history,
        next_expediente=next_expediente,
        family_rows=clinical_history_pdf.FAMILY_HISTORY_ROWS,
        family_labels=clinical_history_pdf.FAMILY_HISTORY_LABELS,
        family_history=family_history,
        treatment_entries=treatment_entries,
        today=timeutil.today().isoformat(),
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
    jobs.start()
    if config.DEBUG:
        # El depurador de Flask permite ejecutar código desde el navegador:
        # en modo debug solo se escucha en esta computadora, nunca en la red.
        app.run(host="127.0.0.1", port=config.PORT, debug=True, use_reloader=False)
    else:
        from waitress import serve
        logging.info("Sitio disponible en http://127.0.0.1:%s (datos en %s)", config.PORT, config.DATA_DIR)
        serve(app, host=config.HOST, port=config.PORT, threads=8)
