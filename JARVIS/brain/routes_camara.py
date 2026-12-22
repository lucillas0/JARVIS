"""Las rutas de la camara: estado, foto, video en directo y el cierre.

POR QUE ESTE MODULO
-------------------
`main.py` era un fichero de 6.700 lineas con todo dentro: las rutas de la
camara, las del WhatsApp, las del microfono, las de la memoria, las del
panel... Cada bloque es pequeno, pero estan todos en el mismo sitio y eso
hace imposible tocar uno sin riesgo de romper otro.

Aqui van las de la camara, que son autocontenidas: dependen de
`vision.webcam` y de `auth`, y nada mas.

Lo que NO se ha movido (todavia): la logica de la camara sigue en
`vision/webcam.py`. Aqui solo se mueve el "envoltorio HTTP".
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

log = logging.getLogger("brain.camara")
router = APIRouter()


def _origen_camara(request) -> str:
    """El origen que hay que devolverle a la camara: el suyo si es de los
    nuestros, y cadena vacia si no.

    Antes esto era "*" en los siete sitios, con lo que cualquier pagina de
    internet podia pedir una foto. Ahora solo contesta el propio JARVIS.
    """
    import auth as _auth

    o = request.headers.get("origin") if request is not None else None
    if o and _auth.origen_permitido(o):
        return str(o)
    return ""


@router.get("/api/camara/estado")
async def api_camara_estado(request: Request):
    try:
        from vision.webcam import obtener as _wc

        estado = _wc().estado()
        return JSONResponse(
            content={"ok": True, "estado": estado},
            headers={
                "Access-Control-Allow-Origin": _origen_camara(request),
            },
        )
    except Exception as e:
        return JSONResponse(
            content={"ok": False, "reason": str(e)[:200]},
            headers={
                "Access-Control-Allow-Origin": _origen_camara(request),
            },
        )


@router.options("/api/camara/estado")
@router.options("/api/camara/mjpeg")
async def api_camara_cors_preflight(request: Request):
    return Response(
        status_code=204,
        headers={
            "Access-Control-Allow-Origin": _origen_camara(request),
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Allow-Private-Network": "true",
            "Access-Control-Max-Age": "600",
        },
    )


@router.post("/api/camara/cerrar")
async def api_camara_cerrar(request: Request):
    """Suelta la camara del cerebro.

    El tracker la deja cogida 10 s tras el ultimo uso, y mientras la tenga nadie
    mas puede abrirla (las camaras USB de este equipo no se comparten): Zoom,
    Meet o el propio navegador se quedan sin camara por culpa de JARVIS. Con
    esto se puede liberar al momento.
    """
    try:
        from vision.webcam import obtener as _wc

        wc = _wc()
        wc.cerrar()
        return {"ok": True, "estado": wc.estado()}
    except Exception as e:
        return {"ok": False, "reason": str(e)[:200]}


@router.get("/api/camara/foto.jpg")
async def api_camara_foto(calidad: int = 60, request: Request = None):
    """Foto de la camara capturada por el cerebro (OpenCV), no por el navegador.

    Es la via que funciona en equipos donde Chromium no abre la camara, porque
    no tiene Media Foundation. La consume el tracker de gestos.
    """
    import asyncio

    try:
        from vision.webcam import obtener as _wc

        jpg = await asyncio.to_thread(_wc().jpeg, max(30, min(90, int(calidad))))
    except Exception as e:
        return JSONResponse(
            status_code=503,
            content={"ok": False, "reason": str(e)[:200]},
            headers={"Access-Control-Allow-Origin": _origen_camara(request)},
        )
    # OJO: aqui NO se cierra la camara. Se llego a cerrar tras cada foto para no
    # secuestrarsela al navegador, pero abrir y cerrarla sin parar deja el
    # dispositivo delivering un fotograma y luego ceros, que es peor: mataba
    # la camara entera. Ahora la suelta el hilo de reposo tras 10 s sin uso.
    if not jpg:
        return JSONResponse(
            status_code=503,
            content={"ok": False, "reason": "la camara no entrega imagen"},
            headers={"Access-Control-Allow-Origin": _origen_camara(request)},
        )
    return Response(
        content=jpg,
        media_type="image/jpeg",
        headers={
            "Access-Control-Allow-Origin": _origen_camara(request),
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


# Video en directo de la camara, servido por el cerebro (MJPEG).
#
# Existe por un motivo concreto: en este equipo la camara va bien por DirectShow
# (verificada), pero si el navegador la pide el mismo, el servicio de camara de
# Windows revienta y se lleva por delante el dispositivo. Con esta via la camara
# solo la toca el cerebro, que usa la ruta que si funciona, y el renderer se
# limita a mirar este video. Ademas va a 15 fps de verdad, frente a las 3-5 fps
# que daba antes pedir fotos una a una por HTTP (y por eso no cogia las manos).
@router.get("/api/camara/mjpeg")
async def api_camara_mjpeg(request: Request):
    from fastapi.responses import StreamingResponse

    async def generar():
        import asyncio

        try:
            import cv2  # noqa: F401 (sonda: sin cv2 no hay camara)
            from vision.webcam import obtener as _wc
        except Exception:
            return
        wc = _wc()
        borde = "marcojarvis"
        try:
            # Bucle de fotogramas a ~15 fps mientras haya alguien mirando. Margen amplio:
            # el modelo de manos tarda en descargarse la primera vez, y si el
            # video se acabara a los 5 minutos el panel se quedaria en negro
            # justo mientras el senor esta poniendo la mano.
            for _ in range(15 * 3600):  # hasta 1 hora
                jpg = await asyncio.to_thread(wc.jpeg, 70)
                if not jpg:
                    await asyncio.sleep(0.25)
                    continue
                yield (
                    (
                        f"--{borde}\r\nContent-Type: image/jpeg\r\n"
                        f"Content-Length: {len(jpg)}\r\n\r\n"
                    ).encode()
                    + jpg
                    + b"\r\n"
                )
                await asyncio.sleep(1 / 15)
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "routes_camara.py.modulo")
        finally:
            try:
                wc.cerrar()
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "routes_camara.py.modulo")

    return StreamingResponse(
        generar(),
        media_type="multipart/x-mixed-replace; boundary=marcojarvis",
        headers={
            "Access-Control-Allow-Origin": _origen_camara(request),
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Allow-Private-Network": "true",
            "Cache-Control": "no-store, no-revalidate",
            "Pragma": "no-cache",
            "Connection": "close",
        },
    )


def register(app) -> None:
    """Monta las rutas de la camara en el FastAPI existente."""
    app.include_router(router)
    log.info("Rutas de la camara montadas en /api/camara")
