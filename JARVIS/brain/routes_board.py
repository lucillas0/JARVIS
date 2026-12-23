"""La pizarra (/board), el panel Synology y sus APIs.



POR QUE ESTE MODULO

-------------------

Estaba en `main.py`, entre la pagina de modo y la memoria: mas de 400

lineas de servir HTML, proxy Synology y explorador de ficheros del NAS,

mezcladas con el WebSocket y el chat. Como el puente de WhatsApp, el

microfono y la camara antes que el, se monta con su propio router: si

falla, JARVIS sigue sin pizarra pero con todo lo demas.



PIDE TOKEN donde toca: `/api/board/fichero` exige token (lee ficheros

del NAS) y el proxy Synology reenvia al servicio del panel.

"""

from __future__ import annotations

import logging
import os

from config import BRAIN_DIR
from errores import silenciado
from fastapi import APIRouter, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)


def _inyecta_sesion(html: str) -> str:
    """El envoltorio de sesion SIN token dentro (vive en main)."""

    from main import _inyecta_token as _envolver

    return _envolver(html)


log = logging.getLogger("brain.tablero")

router = APIRouter()


def register(app) -> None:

    app.include_router(router)


# La pizarra en el navegador (modo LITE / servidor / Docker)

# ------------------------------------------------------------------ #


def _webboard_dir():

    return os.path.join(str(BRAIN_DIR), "webboard")


@router.get("/board")
async def board_page():
    """La pizarra en el navegador.



    Las rutas del HTML son relativas (así funcionan dentro de Electron, donde

    la página se carga desde su fichero). Por HTTP, abrir '/board' sin barra

    final hacía que 'overlay.css' se pidiera en '/overlay.css' y la pizarra

    salía sin una sola regla de estilo. Por eso aquí se.absolutizan todas.



    En modo servidor (Docker/NAS) la pizarra no se sirve: es de escritorio

    y la sustituye el centro de mando (/live), donde estan las misiones.

    """

    import os as _os_board

    if _os_board.environ.get("JARVIS_SERVER_MODE", "").strip().lower() in (
        "1",
        "true",
        "si",
        "sí",
        "yes",
        "on",
    ):
        from fastapi.responses import RedirectResponse

        return RedirectResponse("/live")

    d = _webboard_dir()

    idx = os.path.join(d, "index.html")

    if not os.path.isfile(idx):
        from fastapi.responses import HTMLResponse

        return HTMLResponse(
            "<h1>La pizarra no está instalada</h1><p>Ejecute el script de "
            "dependencias o vuelva a instalar JARVIS.</p>",
            status_code=503,
        )

    from fastapi.responses import HTMLResponse

    with open(idx, encoding="utf-8") as f:
        html = f.read()

    html = (
        html.replace('"./vendor/three.module.js"', '"/board/vendor/three.module.js"')
        .replace('"./vendor/jsm/"', '"/board/vendor/jsm/"')
        .replace('src="./browser-bridge.js"', 'src="/board/browser-bridge.js"')
        .replace('src="app.js"', 'src="/board/app.js"')
        .replace('src="orb.js"', 'src="/board/orb.js"')
        .replace('href="overlay.css"', 'href="/board/overlay.css"')
    )

    html = _inyecta_sesion(html)

    return HTMLResponse(html)


@router.get("/board/")
async def board_page_slash():

    return await board_page()


@router.get("/board/{ruta:path}")
async def board_static(ruta: str):

    d = os.path.realpath(_webboard_dir())

    destino = os.path.realpath(os.path.join(d, ruta))

    if not destino.startswith(d) or not os.path.isfile(destino):
        from fastapi.responses import HTMLResponse

        return HTMLResponse("No encontrado", status_code=404)

    return FileResponse(destino)


# ------------------------------------------------------------------ #

# Panel Synology (servidor/NAS): se sirve desde aqui para que funcione

# en modo LITE/servidor sin un servicio aparte, y se pueda incrustar en

# la pizarra Win+J y en JARVIS Live. El backend real (recopilacion de

# datos) vive en JARVIS/synology-panel/server.py y se lanza aparte

# (puerto 8099 por defecto); este modulo solo sirve el HTML y hace de

# proxy para /api/synology/*.

# ------------------------------------------------------------------ #

_SYNOLOGY_PANEL_TOKEN = None


def _synology_dir():

    return os.path.join(str(BRAIN_DIR.parent), "synology-panel")


@router.get("/synology")
async def synology_page():

    d = _synology_dir()

    idx = os.path.join(d, "synology.html")

    if not os.path.isfile(idx):
        from fastapi.responses import HTMLResponse

        return HTMLResponse(
            "<h1>El panel Synology no est\u00e1 instalado</h1>"
            "<p>Falta JARVIS/synology-panel/synology.html.</p>",
            status_code=503,
        )

    from fastapi.responses import HTMLResponse

    with open(idx, encoding="utf-8") as f:
        html = f.read()

    # Activa el modo en vivo (datos reales) al servirlo desde JARVIS.

    html = html.replace(
        "<!--SERVER_CONFIG-->", '<script>window.SYNOLOGY_PANEL_MODE="live";</script>'
    )

    html = _inyecta_sesion(html)

    return HTMLResponse(html)


@router.get("/synology.html")
async def synology_page_html():

    return await synology_page()


@router.get("/synology/{ruta:path}")
async def synology_static(ruta: str):

    d = os.path.realpath(_synology_dir())

    destino = os.path.realpath(os.path.join(d, ruta))

    if not destino.startswith(d) or not os.path.isfile(destino):
        from fastapi.responses import HTMLResponse

        return HTMLResponse("No encontrado", status_code=404)

    return FileResponse(destino)


def _synology_panel_url() -> str:

    import os as _os

    return (_os.environ.get("SYNOLOGY_PANEL_URL") or "http://127.0.0.1:8099").rstrip(
        "/"
    )


async def _synology_proxy(request: Request, subpath: str):
    """Proxy transparente hacia el servicio del panel (puerto 8099).



    Si el servicio no esta en marcha, intenta arrancarlo una vez (lazy) y,

    si aun asi no responde, devuelve 503 con instrucciones.

    """

    import httpx

    base = _synology_panel_url()

    # El servicio del panel expone sus endpoints bajo /api/synology/.

    if subpath.strip("/"):
        url = base + "/api/synology/" + subpath.strip("/")

    else:
        url = base + "/api/synology"

    if request.url.query:
        url = url + "?" + request.url.query

    # Cabeceras reenviadas (sin hop-by-hop).

    cabeceras = {}

    for k, v in request.headers.items():
        if k.lower() in ("host", "content-length", "connection", "transfer-encoding"):
            continue

        cabeceras[k] = v

    # El panel valida su propio PANEL_TOKEN. Si esta configurado en el

    # entorno de JARVIS lo usamos; si no, usamos el que se genero al

    # arrancar el servicio (lazy) para que el proxy siga funcionando.

    ptok = (
        os.environ.get("PANEL_TOKEN")
        or os.environ.get("SYNOLOGY_PANEL_TOKEN")
        or _SYNOLOGY_PANEL_TOKEN
    )

    if ptok and "authorization" not in {k.lower() for k in cabeceras}:
        cabeceras["Authorization"] = "Bearer " + ptok

    cuerpo = await request.body()

    metodo = request.method

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.request(metodo, url, headers=cabeceras, content=cuerpo)

    except Exception as e:
        # Lazy start: intenta arrancar el servicio una vez.

        if not getattr(_synology_proxy, "_tried_start", False):
            _synology_proxy._tried_start = True

            _synology_lazy_start()

            ptok2 = (
                os.environ.get("PANEL_TOKEN")
                or os.environ.get("SYNOLOGY_PANEL_TOKEN")
                or _SYNOLOGY_PANEL_TOKEN
            )

            if ptok2 and "authorization" not in {k.lower() for k in cabeceras}:
                cabeceras["Authorization"] = "Bearer " + ptok2

            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    r = await client.request(
                        metodo, url, headers=cabeceras, content=cuerpo
                    )

            except Exception as e2:
                from fastapi.responses import JSONResponse

                return JSONResponse(
                    {
                        "ok": False,
                        "error": "El servicio del panel Synology no responde "
                        f"({str(e2)[:120]}). Arranquelo con: cd JARVIS/synology-panel && "
                        "python server.py",
                    },
                    status_code=503,
                )

        else:
            from fastapi.responses import JSONResponse

            return JSONResponse(
                {
                    "ok": False,
                    "error": "El servicio del panel Synology no responde "
                    f"({str(e)[:120]}). Arranquelo con: cd JARVIS/synology-panel && "
                    "python server.py",
                },
                status_code=503,
            )

    resp_headers = {}

    for k, v in r.headers.items():
        if k.lower() in ("content-length", "transfer-encoding", "connection"):
            continue

        resp_headers[k] = v

    return Response(content=r.content, status_code=r.status_code, headers=resp_headers)


def _synology_lazy_start():
    """Intenta arrancar server.py en segundo plano (una sola vez)."""

    global _SYNOLOGY_PANEL_TOKEN

    import secrets
    import subprocess
    import sys
    import time

    d = _synology_dir()

    sp = os.path.join(d, "server.py")

    if not os.path.isfile(sp):
        return

    # Si no hay token configurado, generamos uno y lo compartimos con el

    # servicio para que el proxy pueda autenticarse contra el.
    if not (
        os.environ.get("PANEL_TOKEN") or os.environ.get("SYNOLOGY_PANEL_TOKEN")
    ) and (_SYNOLOGY_PANEL_TOKEN is None):
        _SYNOLOGY_PANEL_TOKEN = secrets.token_urlsafe(24)

    try:
        env = dict(os.environ)

        env.setdefault("PORT", "8099")

        env.setdefault("BIND", "127.0.0.1")

        if _SYNOLOGY_PANEL_TOKEN:
            env["PANEL_TOKEN"] = _SYNOLOGY_PANEL_TOKEN

        subprocess.Popen(
            [sys.executable, sp],
            cwd=d,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    except Exception as exc:
        log.debug("no se pudo arrancar el panel de Synology: %s", exc)

    # Espera breve a que levante.

    for _ in range(20):
        time.sleep(0.25)

        try:
            import urllib.request

            with urllib.request.urlopen(
                "http://127.0.0.1:8099/healthz", timeout=1
            ) as _r:
                if _r.status == 200:
                    return

        except Exception as _exc:
            silenciado(_exc, "routes_board.py._synology_lazy_start")
            continue


@router.api_route(
    "/api/synology/{subpath:path}", methods=["GET", "POST", "PUT", "DELETE"]
)
async def synology_api(request: Request, subpath: str):

    return await _synology_proxy(request, subpath)


@router.get("/api/synology")
async def synology_api_root(request: Request):

    return await _synology_proxy(request, "")


@router.get("/api/board/apps")
async def board_apps():

    try:
        from webboard_backend import list_apps

        return {"ok": True, "apps": list_apps()}

    except Exception as e:
        return {"ok": False, "apps": [], "reason": str(e)[:160]}


@router.get("/api/board/recent")
async def board_recent():

    try:
        from webboard_backend import recent_files

        return {"ok": True, "files": recent_files()[:200]}

    except Exception as e:
        return {"ok": False, "files": [], "reason": str(e)[:160]}


@router.get("/api/board/webapps")
async def board_webapps():
    """Mapa de webapps de la pizarra, para que el puente del navegador sepa

    cuáles son webs y cuáles son programas. El mismo diccionario que usa la

    versión de escritorio: así no se separan."""

    from main import _WEB_APPS as _apps  # perezoso: evita ciclo

    return {"ok": True, "webapps": _apps}


@router.get("/api/board/instaladas")
async def board_instaladas(q: str = ""):
    """Todas las apps instaladas, para el gestor de la pizarra."""

    try:
        from webboard_backend import list_apps_all

        return {"ok": True, "apps": list_apps_all(q)}

    except Exception as e:
        return {"ok": False, "apps": [], "reason": str(e)[:160]}


@router.post("/api/board/terminal")
async def board_terminal(payload: dict):
    """Abre una terminal de verdad en el equipo donde corre el brain."""

    try:
        from webboard_backend import abrir_terminal

        return abrir_terminal((payload or {}).get("shell", ""))

    except Exception as e:
        return {"ok": False, "error": str(e)[:160]}


@router.get("/api/board/dir")
async def board_dir(path: str = ""):

    try:
        from webboard_backend import list_dir

        return {"ok": True, **list_dir(path or None)}

    except Exception as e:
        return {"ok": False, "reason": str(e)[:160]}


@router.api_route("/api/board/open", methods=["GET", "POST"])
async def board_open(request: Request, path: str = ""):
    """Abre una app o un fichero.



    Acepta GET y POST porque el puente del navegador lo llama con GET y sus

    parametros en la query, y con POST manda un cuerpo JSON: con una sola de

    las dos, el explorador de la pizarra no abria nada y recibia un 405 del

    que no se enteraba nadie.

    """

    payload: dict = {}

    if request.method == "POST":
        try:
            payload = await request.json()

        except Exception:
            payload = {}

    if path:
        payload.setdefault("path", path)

    try:
        from webboard_backend import abrir

        return abrir(payload or {})

    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


@router.get("/api/board/fichero")
async def board_fichero(request: Request, path: str = ""):
    """Sirve un fichero del NAS para verlo o descargarlo desde el navegador.



    En un contenedor no hay escritorio, así que "abrir" un documento no puede

    lanzar una ventana como en Windows. Lo que se puede, y es lo que hace este

    endpoint, es mandarlo al navegador: imágenes, PDF, texto, audio y vídeo se

    ven ahí mismo; el resto se descarga.



    Pide el token como el resto (/api/config/exportar-claves), porque sin el

    cualquiera que lo tenga se baja el .env con todas las claves. Y aunque lo

    tenga, solo se sirve lo que este bajo una raiz permitida: listar carpetas es

    una cosa y leer el contenido de un fichero es otra.

    """

    from main import _exige_token_o_url  # perezoso: evita ciclo

    if not _exige_token_o_url(request):
        return JSONResponse({"ok": False, "error": "sin token"}, status_code=401)

    if not path:
        return JSONResponse({"ok": False, "error": "falta el path"}, status_code=400)

    try:
        from webboard_backend import permitido_leer

        ok, motivo = permitido_leer(path)

    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:160]}, status_code=500)

    if not ok:
        return JSONResponse({"ok": False, "error": motivo}, status_code=403)

    try:
        real = os.path.realpath(os.path.expanduser(path))

        if not os.path.isfile(real):
            return JSONResponse(
                {"ok": False, "error": "no es un fichero"}, status_code=404
            )

        tam = os.path.getsize(real)

    except OSError as e:
        return JSONResponse({"ok": False, "error": str(e)[:160]}, status_code=403)

    # El token va en la query (es una descarga normal del navegador), asi que

    # no se puede poner en la cabecera. FileResponse no lo permite, se hace a

    # mano con un rango para que el navegador pueda ir Positionando el video.

    rango = request.headers.get("range") or ""

    desde, hasta = 0, tam - 1

    parcial = False

    if rango.startswith("bytes="):
        try:
            trozo = rango[6:].split("-")

            desde = int(trozo[0] or 0)

            hasta = int(trozo[1]) if len(trozo) > 1 and trozo[1] else tam - 1

            parcial = True

        except ValueError:
            desde, hasta, parcial = 0, tam - 1, False

    if desde >= tam:
        return JSONResponse(
            {"ok": False, "error": "rango fuera de fichero"}, status_code=416
        )

    hasta = min(hasta, tam - 1)

    longitud = hasta - desde + 1

    def cuerpo():

        with open(real, "rb") as fh:
            fh.seek(desde)

            restante = longitud

            while restante > 0:
                trozo = fh.read(min(65536, restante))

                if not trozo:
                    break

                restante -= len(trozo)

                yield trozo

    # disposition=inline para lo que el navegador sabe mirar y attachment para

    # lo demas: si no, un .exe se descargaria pero un .txt tambien, y al abrir

    # el dashboard te descarga media carpeta.

    # El content-type NO puede ser siempre octet-stream: con eso el navegador

    # descarga la imagen en vez de abrirla, y un PDF te sale como fichero. Se

    # adivina por extension, que es lo que hay, y lo que no se sepa va con

    # octet-stream para que el navegador lo baje en vez de intentar ejecutarlo.

    import mimetypes

    nombre = os.path.basename(real)

    _MIRA = {
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
        ".bmp",
        ".svg",
        ".pdf",
        ".txt",
        ".md",
        ".log",
        ".json",
        ".csv",
        ".mp4",
        ".webm",
        ".mp3",
        ".wav",
        ".ogg",
        ".m4a",
        ".html",
        ".htm",
        ".xml",
    }

    ext = os.path.splitext(nombre)[1].lower()

    # mimetypes en slim a veces no trae los de webp o svg; se ponen a mano.

    _TIPO = {
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
        ".mkv": "video/x-matroska",
        ".m4v": "video/mp4",
        ".flac": "audio/flac",
        ".opus": "audio/opus",
        ".epub": "application/epub+zip",
    }

    tipo = _TIPO.get(ext) or mimetypes.guess_type(nombre)[0]

    if not tipo or ext not in _MIRA:
        tipo = tipo if (tipo and ext in _MIRA) else "application/octet-stream"

    inline = ext in _MIRA

    disposicion = "inline" if inline else "attachment"

    # El nombre va entrecomillado porque los ficheros del NAS tienen espacios,

    # acentos y de todo, y sin eso el navegador los parte por la mitad.

    from urllib.parse import quote

    cabeceras = {
        "Content-Type": tipo,
        "Content-Length": str(longitud),
        "Content-Disposition": f'{disposicion}; filename="{nombre}"; '
        f"filename*=UTF-8''{quote(nombre)}",
        "Cache-Control": "private, max-age=60",
        "Accept-Ranges": "bytes",
        # Sin esto el navegador se fia del tipo que le digamos y un HTML del
        # NAS podria ejecutar script con el origen del servidor.
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "X-Content-Type-Options": "nosniff",
    }

    if parcial:
        cabeceras["Content-Range"] = f"bytes {desde}-{hasta}/{tam}"

    return StreamingResponse(
        cuerpo(), status_code=206 if parcial else 200, headers=cabeceras
    )
