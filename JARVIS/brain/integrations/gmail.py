"""Gmail — lectura de correos (resumen de remitente y contenido) (sección 9).

Sin capacidad de enviar. Requiere credenciales OAuth en la misma carpeta que
Calendar (GOOGLE_CALENDAR_CREDENTIALS_PATH) con scope gmail.readonly. Si no hay
credenciales, devuelve vacío sin romper.

CONEXIÓN FÁCIL (complemento): en vez de pelearse con `run_local_server`
—que necesita navegador en el propio servidor y por eso falla en un NAS—,
la conexión se hace en dos pasos desde el Live (Sistema → Gmail):
`url_de_conexion()` da la URL de Google para abrir en cualquier aparato y
`terminar_conexion(codigo)` canjea el código que Google muestra. Rutas en
`routes_gmail.py` (`/api/gmail/...`).
"""

import base64
import logging
import os
from pathlib import Path

from config import Config

log = logging.getLogger("integrations.gmail")

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

_service = None
# Flujos OAuth a medias: {state: flow}. Se quedan en memoria porque el
# usuario abre la URL en otro aparato y pega el código después.
_flujos: dict = {}


def _load_service():
    global _service
    if _service is not None:
        return _service
    creds_path = Config.GOOGLE_CALENDAR_CREDENTIALS_PATH
    if not creds_path or not os.path.exists(creds_path):
        log.info("Sin credenciales de Google para Gmail.")
        return None
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        scopes = SCOPES
        token_path = str(Path(creds_path).with_suffix(".gmail.token.json"))
        creds = None
        if os.path.exists(token_path):
            creds = Credentials.from_authorized_user_file(token_path, scopes)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(creds_path, scopes)
                creds = flow.run_local_server(port=0)
            with open(token_path, "w") as f:
                f.write(creds.to_json())
        _service = build("gmail", "v1", credentials=creds)
        return _service
    except Exception as e:
        log.warning("Gmail auth falló: %s", e)
        return None


def available() -> bool:
    return _load_service() is not None


def _ruta_client_secrets() -> str:
    """El JSON descargado de Google Cloud (OAuth tipo Escritorio)."""
    try:
        ruta = str(Config.GOOGLE_CALENDAR_CREDENTIALS_PATH or "")
    except Exception:
        ruta = ""
    if not ruta:
        try:
            from config import BRAIN_DIR as _bd

            ruta = str(Path(str(_bd)) / "credentials" / "google_calendar.json")
        except Exception:
            ruta = ""
    return ruta


def _ruta_token() -> str:
    return str(Path(_ruta_client_secrets()).with_suffix(".gmail.token.json"))


def _guardar_credenciales(creds) -> None:
    with open(_ruta_token(), "w") as f:
        f.write(creds.to_json())


def estado_conexion() -> dict:
    """¿Gmail conectado? Nunca revienta: sin credenciales dice que no."""
    if not os.path.exists(_ruta_client_secrets()):
        return {
            "conectado": False,
            "cuenta": "",
            "detalle": "Falta el JSON de Google (GOOGLE_CALENDAR_CREDENTIALS_PATH).",
        }
    srv = _load_service()
    if srv is None:
        return {
            "conectado": False,
            "cuenta": "",
            "detalle": "Sin permiso: pulsa Conectar y pega el código.",
        }
    try:
        perfil = srv.users().getProfile(userId="me").execute() or {}
        cuenta = str(perfil.get("emailAddress", ""))
    except Exception:
        cuenta = ""
    return {
        "conectado": True,
        "cuenta": cuenta,
        "detalle": f"Conectado{f' como {cuenta}' if cuenta else ''}.",
    }


def _nuevo_flow(client_secrets: str):
    """Factoría separada para poder probarla sin Google de verdad."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    return InstalledAppFlow.from_client_secrets_file(client_secrets, SCOPES)


def url_de_conexion() -> dict:
    """Paso 1: URL de Google para abrir en cualquier aparato."""
    ruta = _ruta_client_secrets()
    if not os.path.exists(ruta):
        return {
            "ok": False,
            "error": (
                "Falta el JSON de Google Cloud (tipo Escritorio) en "
                f"{ruta or 'GOOGLE_CALENDAR_CREDENTIALS_PATH'}. Se descarga en "
                "Google Cloud → APIs y servicios → Credenciales."
            ),
        }
    try:
        flow = _nuevo_flow(ruta)
        url, state = flow.authorization_url(access_type="offline", prompt="consent")
    except Exception as exc:
        log.warning("no pude preparar la conexión de Gmail: %s", exc)
        return {"ok": False, "error": f"No pude preparar la conexión: {exc}"[:200]}
    _flujos[state] = flow
    if len(_flujos) > 5:
        for vieja in list(_flujos)[:-5]:
            _flujos.pop(vieja, None)
    return {
        "ok": True,
        "url": url,
        "instrucciones": ("Ábrela, entra con tu cuenta, Acepta y pega aquí el código."),
    }


def terminar_conexion(codigo: str) -> dict:
    """Paso 2: canjea el código pegado y guarda el permiso."""
    global _service
    codigo = (codigo or "").strip()
    if not codigo:
        return {"ok": False, "error": "Pega el código que muestra Google."}
    if not _flujos:
        return {
            "ok": False,
            "error": "El permiso caducó (se reinició el cerebro): pulsa Conectar otra vez.",
        }
    ultimo_error = ""
    for state in list(_flujos):
        flow = _flujos.get(state)
        try:
            flow.fetch_token(code=codigo)
            _guardar_credenciales(flow.credentials)
            _service = None
            _flujos.pop(state, None)
            info = estado_conexion()
            return {
                "ok": True,
                "cuenta": info.get("cuenta", ""),
                "detalle": info.get("detalle", "Gmail conectado."),
            }
        except Exception as exc:
            ultimo_error = str(exc)[:160]
            continue
    _flujos.clear()
    log.warning("el código de Gmail no valió: %s", ultimo_error)
    return {
        "ok": False,
        "error": f"Google no aceptó ese código ({ultimo_error or 'código inválido'}). Pide uno nuevo con Conectar.",
    }


def desconectar() -> dict:
    """Borra el permiso guardado. No toca el JSON de Google Cloud."""
    global _service
    _service = None
    try:
        if os.path.exists(_ruta_token()):
            os.remove(_ruta_token())
    except Exception as exc:
        return {"ok": False, "error": f"No pude borrar el permiso: {exc}"[:160]}
    return {"ok": True, "detalle": "Gmail desconectado."}


def _snippet(message: dict) -> str:
    try:
        payload = message.get("payload", {})
        body = payload.get("body", {})
        if body.get("data"):
            return base64.urlsafe_b64decode(body["data"]).decode("utf-8", "ignore")
        parts = payload.get("parts", [])
        for p in parts:
            m = p.get("mimeType", "")
            if m in ("text/plain", "text/html") and p.get("body", {}).get("data"):
                text = base64.urlsafe_b64decode(p["body"]["data"]).decode(
                    "utf-8", "ignore"
                )
                return text[:800]
    except Exception as e:
        log.debug("snippet falló: %s", e)
    return message.get("snippet", "") or ""


def unread_summary(limit: int = 10) -> list[dict]:
    srv = _load_service()
    if not srv:
        return []
    res = (
        srv.users()
        .messages()
        .list(userId="me", q="is:unread in:inbox", maxResults=limit)
        .execute()
    )
    out = []
    from email import utils

    for m in res.get("messages", []):
        meta = (
            srv.users()
            .messages()
            .get(
                userId="me",
                id=m["id"],
                format="metadata",
                metadataHeaders=["From", "Subject", "Date"],
            )
            .execute()
        )
        headers = {
            h["name"].lower(): h["value"]
            for h in meta.get("payload", {}).get("headers", [])
        }
        from_hdr = headers.get("from", "?")
        parsed = utils.parseaddr(from_hdr) if from_hdr else ("", from_hdr)
        out.append(
            {
                "from": parsed[1] or from_hdr,
                "name": parsed[0],
                "subject": headers.get("subject", ""),
                "date": headers.get("date", ""),
                "snippet": meta.get("snippet", ""),
            }
        )
    return out
