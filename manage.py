import argparse
import getpass
import secrets
from datetime import timedelta

from dotenv import load_dotenv
load_dotenv()

from werkzeug.security import generate_password_hash

import backup
import config
import database
import timeutil

INVITE_VALID_DAYS = 7


def add_doctor():
    print("Crear cuenta de doctora\n")
    name = input("Nombre completo: ").strip()
    email = input("Correo (lo usará para iniciar sesión): ").strip().lower()
    password = getpass.getpass("Contraseña: ")
    confirm = getpass.getpass("Confirma la contraseña: ")

    if not name or not email:
        print("Nombre y correo son obligatorios.")
        return
    if password != confirm:
        print("Las contraseñas no coinciden.")
        return
    if len(password) < 6:
        print("La contraseña debe tener al menos 6 caracteres.")
        return

    database.init_db()
    with database.get_connection() as conn:
        if database.get_doctor_by_email(conn, email):
            print(f"Ya existe una cuenta con el correo {email}.")
            return
        database.create_doctor(conn, name, email, generate_password_hash(password))

    print(f"\nListo. Cuenta creada para {name} ({email}).")


def invite_doctor():
    database.init_db()
    token = secrets.token_urlsafe(24)
    expires_at = (timeutil.now() + timedelta(days=INVITE_VALID_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    with database.get_connection() as conn:
        database.create_invite(conn, token, expires_at)

    print(f"Invitación creada, válida {INVITE_VALID_DAYS} días y de un solo uso.")
    print("Comparte este link con la doctora (por WhatsApp, correo, etc.):\n")
    print(f"{config.SITE_BASE_URL}/admin/invitacion/{token}")


def list_invites():
    database.init_db()
    with database.get_connection() as conn:
        invites = database.list_pending_invites(conn, timeutil.now_str())
    if not invites:
        print("No hay invitaciones pendientes.")
        return
    for inv in invites:
        print(f"- {config.SITE_BASE_URL}/admin/invitacion/{inv['token']} (expira {inv['expires_at']})")


def make_backup():
    database.init_db()
    path = backup.create_backup()
    print(f"Respaldo creado: {path}")


def show_data_location():
    print(f"Datos (base de datos y PDFs): {config.DATA_DIR}")
    print(f"Respaldos: {config.BACKUP_DIR}")
    backups = backup.list_backups()
    print(f"Respaldos guardados: {len(backups)}" + (f" (último: {backups[-1]})" if backups else ""))


def list_doctors():
    database.init_db()
    with database.get_connection() as conn:
        doctors = database.list_doctors(conn)
    if not doctors:
        print("Todavía no hay doctoras registradas.")
        return
    for d in doctors:
        calendar = d["google_calendar_id"] or "(sin calendario configurado)"
        print(f"- {d['name']} <{d['email']}> — {calendar}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Administrar cuentas de doctoras de la clínica.")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("add-doctor", help="Crear una nueva cuenta de doctora (tú eliges su contraseña)")
    subparsers.add_parser("invite-doctor", help="Generar un link de invitación para que ella cree su propia cuenta")
    subparsers.add_parser("list-invites", help="Ver invitaciones pendientes de usar")
    subparsers.add_parser("list-doctors", help="Ver las doctoras registradas")
    subparsers.add_parser("backup", help="Crear un respaldo ahora (además del automático diario)")
    subparsers.add_parser("where", help="Ver dónde se guardan los datos y los respaldos")

    args = parser.parse_args()

    if args.command == "add-doctor":
        add_doctor()
    elif args.command == "invite-doctor":
        invite_doctor()
    elif args.command == "list-invites":
        list_invites()
    elif args.command == "list-doctors":
        list_doctors()
    elif args.command == "backup":
        make_backup()
    elif args.command == "where":
        show_data_location()
    else:
        parser.print_help()
