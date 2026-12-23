"""Complemento de Gmail: conectar la cuenta sin navegador en el servidor.

python test_gmail_conexion.py

Sin Google de verdad: el flujo OAuth se finge (URL, código y perfil) y el
token se guarda en una carpeta temporal. Lo que se comprueba es el
complemento: estados claros, guardar/canjear/borrar el permiso y que las
rutas existen.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-gmail-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


class _CredFalsas:
    def to_json(self):
        return '{"access_token": "falso"}'


class _FlowFalso:
    def __init__(self):
        self.codigo = None
        self.credentials = _CredFalsas()

    def authorization_url(self, **kw):
        return ("https://accounts.google.com/o/oauth2/auth?falso=1", "estado-1")

    def fetch_token(self, code=""):
        if code != "codigo-bueno":
            raise ValueError("Code, client_id and client_secret must be set")
        self.codigo = code


class _ServicioFalso:
    def users(self):
        return self

    def getProfile(self, userId="me"):
        return self

    def execute(self):
        return {"emailAddress": "jefe@example.com"}


def main_() -> int:
    print("GMAIL · conectar la cuenta sin pelearse con OAuth")
    from integrations import gmail as gm

    tmp = Path(tempfile.mkdtemp(prefix="jarvis-gmail-cred-"))
    faltante = tmp / "no-existe.json"
    secreto = tmp / "google_calendar.json"
    secreto.write_text("{}", encoding="utf-8")

    _orig_ruta = gm._ruta_client_secrets
    _orig_flow = gm._nuevo_flow
    _orig_load = gm._load_service
    gm._ruta_client_secrets = lambda: str(faltante)
    try:
        r = gm.estado_conexion()
        comprobar(
            r.get("conectado") is False and "JSON" in r.get("detalle", ""),
            "sin JSON dice que falta el fichero, no revienta",
        )

        r = gm.url_de_conexion()
        comprobar(
            r.get("ok") is False and "JSON" in r.get("error", ""),
            "conectar sin JSON explica qué falta",
        )

        r = gm.terminar_conexion("   ")
        comprobar(
            r.get("ok") is False and "código" in r.get("error", ""),
            "código vacío se rechaza con explicación",
        )

        r = gm.terminar_conexion("codigo-bueno")
        comprobar(
            r.get("ok") is False and "caducó" in r.get("error", ""),
            "sin paso 1 previo pide empezar de nuevo",
        )
    finally:
        gm._ruta_client_secrets = _orig_ruta

    # Flujo completo con Google fingido.
    gm._ruta_client_secrets = lambda: str(secreto)
    gm._nuevo_flow = lambda ruta: _FlowFalso()
    try:
        r = gm.url_de_conexion()
        comprobar(
            r.get("ok") is True
            and r.get("url", "").startswith("https://accounts.google"),
            "el paso 1 devuelve la URL de Google",
        )
        comprobar(bool(r.get("instrucciones")), "y dice qué hacer con ella")

        r = gm.terminar_conexion("codigo-malo")
        comprobar(r.get("ok") is False, "un código malo no cuela")

        gm.url_de_conexion()
        r = gm.terminar_conexion("codigo-bueno")
        token = Path(str(secreto.with_suffix(".gmail.token.json")))
        comprobar(r.get("ok") is True, "el código bueno se canjea")
        comprobar(token.is_file(), "y el permiso queda guardado en disco")

        gm._load_service = lambda: _ServicioFalso()
        try:
            info = gm.estado_conexion()
            comprobar(
                info.get("conectado") is True
                and info.get("cuenta") == "jefe@example.com",
                "conectado dice la cuenta de verdad",
            )
        finally:
            gm._load_service = _orig_load

        r = gm.desconectar()
        comprobar(
            r.get("ok") is True and not token.exists(), "desconectar borra el permiso"
        )
        info = gm.estado_conexion()
        comprobar(
            info.get("conectado") is False, "y vuelve a decir que no hay conexión"
        )
    finally:
        gm._ruta_client_secrets = _orig_ruta
        gm._nuevo_flow = _orig_flow
        gm._load_service = _orig_load

    # Las rutas del complemento existen.
    import routes_gmail as rg

    rutas = sorted({getattr(r, "path", "") for r in rg.router.routes})
    for esperada in (
        "/api/gmail/estado",
        "/api/gmail/conectar",
        "/api/gmail/codigo",
        "/api/gmail/desconectar",
    ):
        comprobar(esperada in rutas, f"existe la ruta {esperada}")
    comprobar(callable(rg.register), "y se monta con register(app)")

    # El atajo de chat guía sin credenciales.
    from chat_handlers import communications as _com

    gm._ruta_client_secrets = lambda: str(faltante)
    try:
        resp = _com.handle("conecta mi gmail por favor", None, None)
    finally:
        gm._ruta_client_secrets = _orig_ruta
    comprobar(
        bool(resp) and "Live" in resp,
        "«conecta gmail» explica cómo conectarlo desde el Live",
    )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("GMAIL SE CONECTA SIN NAVEGADOR EN EL SERVIDOR.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
