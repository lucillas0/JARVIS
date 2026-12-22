"""El complemento de Gmail: conectar la cuenta sin pelearse con OAuth.

POR QUE EXISTE
--------------
`integrations/gmail.py` leía el correo, pero conectarlo pedía
`flow.run_local_server()`: abre un navegador EN EL SERVIDOR. En un NAS o
en un PC sin pantalla eso es imposible y el correo se quedaba sin
conectar para siempre.

QUE HACE
--------
El flujo en dos pasos, pensado para hacerse desde el Live (Sistema):

1. `POST /api/gmail/conectar` → devuelve la URL de Google. Se abre en
   cualquier aparato (el móvil vale), se entra y se Acepta.
2. Google enseña un código: `POST /api/gmail/codigo {"code": "..."}` lo
   canjea y guarda el permiso. A partir de ahí el correo se lee solo y
   el permiso se renueva solo.

`GET /api/gmail/estado` dice si hay conexión y con qué cuenta, y
`POST /api/gmail/desconectar` borra el permiso guardado (no toca el
JSON de Google Cloud).

PIDE TOKEN, como el resto de `/api/*`: sin sesión no se toca.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("brain.gmail")
router = APIRouter()


def _con_credencial(request) -> bool:
    """La petición trae credencial: token, token en la URL o cookie."""
    from main import _exige_token, _exige_token_o_url, _sesion_valida

    return bool(
        _exige_token(request) or _exige_token_o_url(request) or _sesion_valida(request)
    )


@router.get("/api/gmail/estado")
async def gmail_estado(request: Request):
    if not _con_credencial(request):
        return JSONResponse(
            {"ok": False, "error": "Falta el token de sesión."}, status_code=401
        )
    try:
        from integrations import gmail as _gmail

        info = _gmail.estado_conexion()
    except Exception as exc:
        log.warning("estado de Gmail: %s", exc)
        info = {"conectado": False, "cuenta": "", "detalle": "No se pudo mirar."}
    return JSONResponse({"ok": True, **info}, headers={"Cache-Control": "no-store"})


@router.post("/api/gmail/conectar")
async def gmail_conectar(request: Request):
    if not _con_credencial(request):
        return JSONResponse(
            {"ok": False, "error": "Falta el token de sesión."}, status_code=401
        )
    try:
        from integrations import gmail as _gmail

        res = _gmail.url_de_conexion()
    except Exception as exc:
        log.warning("conectar Gmail: %s", exc)
        res = {"ok": False, "error": "No se pudo preparar la conexión."}
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/gmail/codigo")
async def gmail_codigo(request: Request, cuerpo: dict | None = None):
    if not _con_credencial(request):
        return JSONResponse(
            {"ok": False, "error": "Falta el token de sesión."}, status_code=401
        )
    try:
        codigo = str((cuerpo or {}).get("code") or "")[:500]
    except Exception:
        codigo = ""
    try:
        from integrations import gmail as _gmail

        res = _gmail.terminar_conexion(codigo)
    except Exception as exc:
        log.warning("código de Gmail: %s", exc)
        res = {"ok": False, "error": "No se pudo guardar el permiso."}
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/gmail/desconectar")
async def gmail_desconectar(request: Request):
    if not _con_credencial(request):
        return JSONResponse(
            {"ok": False, "error": "Falta el token de sesión."}, status_code=401
        )
    try:
        from integrations import gmail as _gmail

        res = _gmail.desconectar()
    except Exception as exc:
        log.warning("desconectar Gmail: %s", exc)
        res = {"ok": False, "error": "No se pudo desconectar."}
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


def register(app) -> None:
    """Monta el complemento de Gmail en el FastAPI existente."""
    app.include_router(router)
    log.info("Complemento de Gmail montado en /api/gmail/*")
