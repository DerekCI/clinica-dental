"""Cifra las contraseñas de aplicación de Gmail de las doctoras antes de
guardarlas en la base de datos (y en los respaldos).

La llave sale de la clave secreta de la app (DATA_DIR/secret_key o SECRET_KEY).
Si esa clave cambia, las contraseñas guardadas ya no se pueden leer y cada
doctora tiene que volver a conectar su correo en "Mi perfil".
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

import config


def _fernet():
    digest = hashlib.sha256(("smtp:" + config.SECRET_KEY).encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(text):
    return _fernet().encrypt(text.encode("utf-8")).decode("ascii")


def decrypt(token):
    """Devuelve el texto, o None si no se puede descifrar."""
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
