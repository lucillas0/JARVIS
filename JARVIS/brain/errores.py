"""Los fallos que se tragan sin dejar rastro.

    python -m errores

QUE HACE
--------
Un `except Exception: pass` se come el fallo sin decir nada. Con eso, un
error se convierte en "no funciona" y no hay forma de saber por que.

Por eso, en vez de `pass` a secas, ahora se llama a `silenciado()`: que
registra el fallo (con la funcion y el modulo) en el log de depuracion, y
no rompe nada. El fallo sigue tragandose, que es lo que se quiere en
esos puntos (son "si esto falla, sigue adelante"), pero ahora se sabe.

Con `JARVIS_VER_ERRORES=1` en el entorno, ademas se avisa por el bus de
eventos, para verlo en JARVIS Live sin tener que abrir los logs.

POR QUE NO SE CAMBIA EL COMPORTAMIENTO
--------------------------------------
Porque en esos 226 puntos, tragarse el fallo es lo correcto: son
comprobaciones opcionales (un icono que no se puede leer, una cache que
no se puede invalidar, un permiso que no se puede pedir). Cambiar eso
seria una reescritura de 226 sitios, con el riesgo de que un fallo
menor pare el cerebro. Lo que se hace es que NO SEA INVISIBLE.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger("brain.errores")


def silenciado(exc: BaseException, donde: str = "") -> None:
    """Registra un fallo que se ha tragado a proposito.

    `donde` es el sitio: "modulo.funcion". Con solo el modulo, menos
    informacion, pero nunca equivoca.
    """
    try:
        log.debug(
            "fallo silenciado en %s: %s: %s",
            donde or "?",
            type(exc).__name__,
            str(exc)[:200],
            exc_info=exc,
        )
    except Exception:  # noqa: S110 (silenciado() no puede fallar: si el log falla no hay a donde informar)
        pass  # pragma: no cover
    if (os.environ.get("JARVIS_VER_ERRORES") or "").strip() in ("1", "true", "si"):
        try:
            from main import brain

            brain.emit(
                {
                    "type": "action_status",
                    "label": f"Error silenciado en {donde or '?'}",
                    "state": "failed",
                }
            )
        except Exception as _exc:
            log.debug("no se pudo avisar por el bus: %s", _exc)


def raises(exc: BaseException, donde: str = "") -> None:
    """Igual que `silenciado`, pero lo devuelve para usar en una expression."""
    silenciado(exc, donde)
