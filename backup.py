"""Respaldos de la base de datos y de los PDFs subidos.

Cada respaldo es un .zip en config.BACKUP_DIR con una copia consistente de
clinic.db (hecha con la API de respaldo de SQLite, segura aunque la app
esté escribiendo) y la carpeta uploads/. Se conservan los últimos
config.BACKUP_KEEP respaldos.

Para restaurar: detén la app, descomprime el .zip y copia clinic.db y
uploads/ a la carpeta de datos (config.DATA_DIR)."""
import glob
import logging
import os
import sqlite3
import time
import zipfile

import config
import timeutil

logger = logging.getLogger("clinica-dental")


def list_backups():
    return sorted(glob.glob(os.path.join(config.BACKUP_DIR, "respaldo_*.zip")))


def create_backup():
    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    stamp = timeutil.now().strftime("%Y-%m-%d_%H%M%S")
    zip_path = os.path.join(config.BACKUP_DIR, f"respaldo_{stamp}.zip")
    tmp_zip = zip_path + ".tmp"
    tmp_db = zip_path + ".db.tmp"

    src = sqlite3.connect(config.DB_PATH)
    dst = sqlite3.connect(tmp_db)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    try:
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, "clinic.db")
            if os.path.isdir(config.UPLOAD_DIR):
                for name in sorted(os.listdir(config.UPLOAD_DIR)):
                    path = os.path.join(config.UPLOAD_DIR, name)
                    if os.path.isfile(path):
                        zf.write(path, f"uploads/{name}")
        os.replace(tmp_zip, zip_path)
    finally:
        for leftover in (tmp_db, tmp_zip):
            if os.path.exists(leftover):
                os.remove(leftover)

    for old in list_backups()[:-config.BACKUP_KEEP]:
        os.remove(old)

    logger.info("Respaldo creado: %s", zip_path)
    return zip_path


def backup_if_due(max_age_hours=24):
    """Crea un respaldo si el más reciente tiene más de max_age_hours."""
    if not os.path.exists(config.DB_PATH):
        return None
    backups = list_backups()
    if backups and time.time() - os.path.getmtime(backups[-1]) < max_age_hours * 3600:
        return None
    return create_backup()
