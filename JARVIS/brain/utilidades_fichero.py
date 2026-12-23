"""Que se pueda leer un fichero, y cuales no, sea una decision y no un olvido.

EL PROBLEMA
------------
- `permitido_leer` (webboard) en Windows devolvia lista blanca VACIA, que en
  su codigo significa "sin lista blanca: todo vale". Con la sesion, eso
  servia `keys.env` entero.
- `file_reader.preview` y `file_analysis.analizar` no tenian ninguna raiz:
  cualquier ruta servia.

QUE HAY AHORA
--------------
1. Una lista de raices (la de `JARVIS_RAICES`, con un defecto sensato) que
   se respeta en TODOS los sistemas, Windows incluido.
2. Un filtro de secretos: aunque el fichero este dentro de una raiz
   permitida, `keys.env`, `.env`, `*.db`, `auth.json` o una clave privada no
   se sirven ni se analizan.
"""

from __future__ import annotations

import os
from pathlib import Path

from errores import silenciado

# Ficheros que nunca se sirven ni se analizan, aunque esten en una raiz
# permitida. Son credenciales o la base de datos con lo que se ha dicho.
SECRETOS = (
    "keys.env",
    ".env",
    ".env.bak",
    "jarvis.db",
    "jarvis.db-wal",
    "jarvis.db-shm",
    "auth.json",
    "creds.json",
    "jarvis.token",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    "token.json",
)


def es_secreto(ruta) -> bool:
    """¿Este fichero es un secreto que no debe salir?"""
    try:
        p = Path(ruta)
    except Exception:
        return True
    nombre = p.name.lower()
    if nombre in SECRETOS:
        return True
    if nombre.endswith((".pem", ".key", ".p12", ".pfx")):
        return True
    return p.suffix.lower() in (".db", ".sqlite", ".sqlite3")


def raices_de_lectura() -> list:
    """Las carpetas desde donde se puede servir un fichero."""
    crudo = (os.environ.get("JARVIS_RAICES", "") or "").strip()
    if not crudo:
        # El defecto: la carpeta de datos de JARVIS y la carpeta del usuario.
        crudo = ""
        try:
            from config import DATA_DIR

            crudo = str(DATA_DIR)
        except Exception:
            crudo = os.path.expanduser("~")
        if os.name == "nt":
            crudo += os.pathsep + os.path.expanduser("~")
        else:
            crudo += os.pathsep + "/data"
    return [
        os.path.abspath(os.path.expanduser(r.strip()))
        # docker-compose las separa por comas; la app, por os.pathsep.
        for r in crudo.replace(",", os.pathsep).split(os.pathsep)
        if r.strip()
    ]


def permitido_leer(ruta: str) -> tuple:
    """(ok, motivo)."""
    if not ruta or not str(ruta).strip():
        return False, "ruta vacia"
    if es_secreto(ruta):
        return False, "es un fichero de credenciales, no se sirve"
    try:
        destino = os.path.abspath(os.path.expanduser(str(ruta).strip()))
    except Exception as exc:
        return False, f"ruta no valida: {exc}"
    raices = raices_de_lectura()
    if not raices:
        return False, "no hay ninguna raiz configurada"
    for raiz in raices:
        try:
            if destino == raiz or destino.startswith(raiz + os.sep):
                return True, ""
        except Exception as _exc:
            silenciado(_exc, "utilidades_fichero.py.permitido_leer")
            continue
    return False, "esta fuera de las carpetas permitidas"
