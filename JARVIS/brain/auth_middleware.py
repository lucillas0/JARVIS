"""Middleware y helpers de autenticación y token.

Extraído de `brain/main.py` y UNIFICADO aquí: durante un tiempo main.py
mantuvo copias propias (más nuevas y endurecidas) que hacían sombra a la
importación, y las de aquí se quedaron viejas — con un agujero real:
`_inyecta_token` metía el token en el HTML (`window.JARVIS_TOKEN`), que
es justo lo que main.py ya no hace. Ahora hay una sola versión: la de
main.py, que es la que pasa `test_seguridad.py`.

Aquí viven:
- `_FiltroToken`: tacha el token en los logs de acceso.
- `_exige_token`, `_exige_token_o_url`, `_sesion_valida`: comprobación.
- `RUTAS_SIN_TOKEN`, `PREFIJOS_SIN_TOKEN`: lo que se sirve sin token.
- `_token_en_las_api`: middleware que protege todo (+ `register`).
- `_ws_autorizado`: autorización de WebSocket.
- `_inyecta_token`, `_token_en_url`: utilidades de sesión en HTML/URL.

`entrar` y `entrar_page` viven en main.py: son rutas, no helpers.
"""

from __future__ import annotations

import logging
import re
import urllib.parse

from auth import (
    COOKIE_SESION,
    acceso_libre,
    autenticado,
    coincide,
    origen_permitido,
    token,
    token_por_cabecera,
)
from fastapi import Request, WebSocket
from fastapi.responses import JSONResponse

# --------------------------------------------------------------------------- #
# Filtro de token en logs
# --------------------------------------------------------------------------- #


class _FiltroToken(logging.Filter):
    """Tacha el token en los logs: viaja en la query del WebSocket (?token=)
    y uvicorn lo escribe tal cual en cada linea de acceso. Quien lea los logs
    no deberia llevarse la llave del cerebro puesta.

    Solo actua sobre el texto ya formateado; no toca args ni niveles.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            texto = record.getMessage()
            if "token=" in texto:
                record.msg = re.sub(r"(token=)[^&\s\"']+", r"\1***", texto)
                record.args = ()
        except Exception:
            from errores import silenciado

            silenciado(Exception("filtro token"), "auth_middleware.py.modulo")
        return True


def _tapar_token_en_logs() -> None:
    """El filtro sobrevive a la reconfiguracion de uvicorn si se aplica en el
    arranque ademas de aqui: dictConfig no toca los filtros del logger."""
    try:
        _f = _FiltroToken()
        for nombre in ("", "uvicorn", "uvicorn.access", "uvicorn.error"):
            logging.getLogger(nombre).addFilter(_f)
    except Exception:
        from errores import silenciado

        silenciado(Exception("tapar token"), "auth_middleware.py.modulo")


# --------------------------------------------------------------------------- #
# Comprobación de credencial
# --------------------------------------------------------------------------- #


def _exige_token(req) -> bool:
    """True si la peticion viene con el token bueno.

    El request se pasa como parametro y no se coge de un global: en FastAPI
    solo existe si el endpoint lo declara, asi que leerlo de fuera es un
    NameError esperando a ocurrir.
    """

    if acceso_libre():
        return True
    if req is None:
        return False
    return coincide(token_por_cabecera(req.headers))


def _exige_token_o_url(req) -> bool:
    """Como _exige_token, pero además acepta el token en la query.

    Existe solo para las descargas. Un <a download> o un window.open() no
    mandan cabeceras, asi que no hay otra forma de que el token llegue; y sin
    esto, pinchar en un fichero del NAS daria 401 siempre.

    No se aplica al resto de endpoints a proposito: un token en la URL se queda
    en el historial del navegador y en los logs del servidor, mientras que en
    una cabecera no. Aqui se acepta porque es la unica via que tiene, y porque
    el token ya viaja en la URL del WebSocket desde antes.
    """

    if acceso_libre():
        return True
    if req is None:
        return False
    if coincide(token_por_cabecera(req.headers)):
        return True
    try:
        return coincide(req.query_params.get("token"))
    except Exception:
        return False


def _sesion_valida(request) -> bool:
    """¿La peticion viene con una sesion buena (cookie, cabecera o query)?"""

    return autenticado(request)


# Rutas que se sirven SIN token, y por que:
#   - paginas HTML: no devuelven datos, y llevan el token inyectado para que
#     sus propios fetch si lo manden;
#   - /health: la usan Docker y el orquestador para saber si el proceso vive;
#   - assets estaticos.
# Todo lo demas que empieza por /api/ o /automatizaciones/ PIDE token.
RUTAS_SIN_TOKEN = {
    # La puerta de entrada y las paginas que no tocan el cerebro.
    "/",
    "/health",
    "/healthz",
    "/entrar",
    "/mic",
    # Los documentos de la API: describen las rutas, no dan acceso a nada.
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon.ico",
}
PREFIJOS_SIN_TOKEN = ("/assets", "/static", "/favicon")


# Lo que antes estaba abierto y ahora pide sesion. El motivo de cada uno:
#
#   /live  /ui  /board  Las tres pantallas principales. Se servian a
#                      cualquiera y llevaba dentro el token de sesion, con lo
#                      que un `curl` en la LAN se llevaba TODAS las claves.
#   /config          Guarda ajustes, importa y exporta claves.
#   /setup           Importa claves.
#   /modo            Cambia el modo de funcionamiento.
#
# Y estas dos dan control del CEREBRO (133 herramientas), sin credencial:
#
#   /wa              El puente de WhatsApp.
#   /mic_audio       La entrada por microfono.
#
# Para entrar hay una pagina: /entrar. Y si vienes con el token en la query
# (`?token=...`), se guarda la cookie y a partir de ahi ya no hace falta.


async def _token_en_las_api(request: Request, call_next):
    """Ninguna ruta de la API se sirve sin token. Ni una.

    Antes cada endpoint se protegia por su cuenta y se passo de largo media
    docena: `/api/board/terminal` abria una shell de verdad, `/api/dev/tasks/.../
    approve` lanzaba la mision y `/api/config` escribia la configuracion, todo
    eso sin pedir nada. Con el puerto publicado en la LAN (docker-compose) eso
    era reachable por cualquiera de la red.

    Aqui se cierra de una vez y en un solo sitio. Se acepta el token en la
    cabecera o en la query, porque hay descargas y <img> que no pueden mandar
    cabeceras; y OPTIONS pasa siempre, que es el previo de CORS y no lleva
    token. Un 401 claro tambien es mejor que un fallo raro dentro del endpoint.
    """
    ruta = request.url.path
    if request.method == "OPTIONS":
        return await call_next(request)
    if ruta in RUTAS_SIN_TOKEN or any(ruta.startswith(p) for p in PREFIJOS_SIN_TOKEN):
        return await call_next(request)
    # Las paginas que se sirven a un humano: si no hay sesion, se le manda a
    # la puerta de entrada en vez de darle un 401 que no entiende.
    if not ruta.startswith(("/api/", "/automatizaciones/")):
        if (
            _exige_token(request)
            or _exige_token_o_url(request)
            or _sesion_valida(request)
        ):
            return await call_next(request)
        # Un GET redirige a la puerta de entrada: es una pagina y el senor
        # puede entrar con el token. Pero un POST (`/wa`, `/mic_audio`) NO:
        # su cliente es un programa, no una persona, y un 303 con HTML no le
        # sirve de nada. Esos reciben un 401 con un error claro.
        if request.method != "GET":
            return JSONResponse(
                {"ok": False, "error": "Falta el token de sesion."}, status_code=401
            )
        from fastapi.responses import RedirectResponse

        destino = "/entrar"
        if ruta not in ("/",):
            destino += "?destino=" + urllib.parse.quote(ruta, safe="")
        return RedirectResponse(destino, status_code=303)
    if _exige_token(request) or _exige_token_o_url(request) or _sesion_valida(request):
        return await call_next(request)
    return JSONResponse(
        {"ok": False, "error": "Falta el token de sesion."}, status_code=401
    )


# --------------------------------------------------------------------------- #
# WebSocket
# --------------------------------------------------------------------------- #


def _ws_autorizado(ws: WebSocket) -> bool:
    """Token + origen. Ambos, y en ese orden: el origen solo se mira si el
    cliente lo manda, y un cliente que no lo manda puede ser Electron.

    El token puede llegar de tres maneras: la query, la cabecera o la COOKIE
    DE SESION. La cookie es la que usa el navegador (y el Electron) cuando
    ha entrado por la puerta de entrada, asi que sin esto el panel se
    quedaria sin WebSocket despues de entrar.
    """

    if acceso_libre():
        return True
    origen = ws.headers.get("origin") if ws.headers else None
    if not origen_permitido(origen):
        return False
    candidato = ws.query_params.get("token") or token_por_cabecera(ws.headers)
    if not candidato:
        # La cookie viaja sola en el handshake del WebSocket.
        try:
            candidato = ws.cookies.get(COOKIE_SESION) or ""
        except Exception:
            candidato = ""
    return coincide(candidato)


# --------------------------------------------------------------------------- #
# Sesión en HTML / URL (sin meter el token en el HTML: va en cookie HttpOnly)
# --------------------------------------------------------------------------- #


def _inyecta_token(html: str) -> str:
    """Prepara la pagina para que sus peticiones lleven la sesion.

    ANTES: aqui se metia el token de sesion dentro del HTML, en
    `window.JARVIS_TOKEN`. Eso, en paginas que se servian SIN autenticar,
    era un agujero: un `curl` en la LAN se llevaba el token, y con el se
    podia pedir `POST /api/config/exportar-claves`, que devuelve todas las
    claves de API en claro.

    AHORA: el token NO va en el HTML. Va en una cookie `HttpOnly` (que el
    JavaScript no puede leer) y el navegador la manda solo en cada peticion.
    Aqui solo se envuelve `window.fetch` para ensurear `credentials:
    'same-origin'` y para que las descargas y el WebSocket lleven la sesion.

    Se mantiene el envoltorio de fetch porque estas paginas tienen el JS
    escrito en linea y llamaban a la API sin cabeceras; cuando paso a pedir
    token, sin esto se rompian el guardado de ajustes, la importacion de
    claves y el cambio de modo. Ponerlo aqui y no en cada llamada es lo que
    evita que la proxima pagina nueva vuelva a olvidarlo.
    """
    envuelve = (
        "(function(f){if(!f)return;window.fetch=function(u,o){try{"
        "o=o||{};o.credentials=o.credentials||'same-origin';"
        "o.headers=new Headers(o.headers||{});"
        "}catch(e){}return f.call(window,u,o);};})(window.fetch);"
    )
    frag = f"<script>{envuelve}</script>"
    # Justo despues de <head>, para que este disponible antes que el resto.
    for ancla in ("</head>", "<body"):
        i = html.find(ancla)
        if i >= 0:
            return html[:i] + frag + html[i:]
    return frag + html


def _token_en_url(url: str) -> str:
    """Anade el token a una URL de WebSocket que venga del renderer."""

    try:
        u = str(url or "")
        if not u or "token=" in u:
            return u
        sep = "&" if "?" in u else "?"
        return u + sep + "token=" + token()
    except Exception:
        return url


def register(app) -> None:
    """Monta el middleware de token en la app (llamar una vez al arrancar)."""
    app.middleware("http")(_token_en_las_api)
