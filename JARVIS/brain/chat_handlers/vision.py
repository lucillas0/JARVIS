"""Maneja intenciones de visión (pantalla, cámara, gestos).

Extraído de chat.py (líneas 137-193).
"""

from __future__ import annotations

import logging
import re
import threading

log = logging.getLogger("brain.chat_handlers.vision")


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es una petición de visión, o None."""
    # Importaciones perezosas para evitar ciclos con main.py.
    from patrones import (
        _CAM_ANALYZE_RE,
        _CAM_OFF_RE,
        _CAM_ON_RE,
        _CAM_WORD_RE,
        _GEST_OFF_RE,
        _GEST_ON_RE,
        _SCREEN_NEW_RE,
        _SCREEN_OFF_RE,
        _SCREEN_ON_RE,
    )
    from vision.analyzer import analyze_screen, analyze_window

    # --- Visión de ventana concreta ---
    win_target = _window_target(cleaned)
    if win_target is not None:
        return analyze_window(win_target)

    # --- Visión de pantalla ---
    if _SCREEN_OFF_RE.search(cleaned):
        try:
            brain.proactive.pause_screen_analysis()
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "chat_handlers.vision.pausar")
        if brain.screen_watcher:
            brain.screen_watcher.stop()
        return "Entendido, señor. Dejo de observar su pantalla."
    if _SCREEN_ON_RE.search(cleaned):
        try:
            brain.proactive.resume_screen_analysis()
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "chat_handlers.vision.reanudar")
        if brain.screen_watcher:
            brain.screen_watcher.start()
        return "De acuerdo. Vuelvo a vigilar su pantalla, señor."
    if _SCREEN_NEW_RE.search(cleaned) and not _CAM_WORD_RE.search(cleaned):
        return analyze_screen(router=brain.router, force_capture=True)

    # --- Cámara web (solo alterna la vista en el overlay Win+J) ---
    if _CAM_OFF_RE.search(cleaned):
        emit({"type": "camera_mode", "state": "off"})
        return "Cámara desactivada. Vuelvo a la pizarra completa, señor."

    # --- Protocolo cámara: mirar, identificar el objeto y proponer acciones ---
    _m_camobj = re.search(
        r"\b(mira por la c[áa]mara|activa la c[áa]mara y mira|dime qu[ée] es "
        r"(esto|eso|lo que ves|lo que se ve)|qu[ée] objeto es|identifica "
        r"(esto|eso|lo que ves)|qu[ée] cosa (es|tengo) +(aqu[íi]|delante|"
        r"a la vista))\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_camobj:
        _CAMOBJ_PROMPT = (
            "Analiza esta imagen de la cámara web. 1) Identifica el objeto o "
            "cosa principal a la vista y dilo claro en una frase. 2) Propón "
            "2-3 acciones útiles con este análisis (leer su texto, buscar "
            "información, guardar nota, comparar precios, lo que encaje). En "
            "español, breve, con tu ironía habitual."
        )

        def _camobj_run():
            _request_camera_frame(_CAMOBJ_PROMPT, warmup_sec=5.0)

        threading.Thread(target=_camobj_run, daemon=True, name="cam-obj").start()
        return (
            "Abro la cámara y miro, señor. Enseguida le digo qué objeto "
            "tiene a la vista y qué hacemos con ello. Paciencia de mayordomo."
        )
    if _CAM_ANALYZE_RE.search(cleaned):
        _request_camera_frame(cleaned, warmup_sec=4.0)
        return "Analizando, señor…"
    if _CAM_ON_RE.search(cleaned):
        emit({"type": "camera_mode", "state": "on"})
        return "Cámara activada, señor. Muéstreme lo que desee que analice."
    if _GEST_OFF_RE.search(cleaned):
        emit({"type": "gestures", "state": "off"})
        return "Apago el control de gestos, señor."
    if _GEST_ON_RE.search(cleaned):
        emit({"type": "gestures", "state": "on"})
        return "Enciendo el control de gestos, señor. Si la cámara no abre, se lo digo."

    return None


# Estos nombres se importan desde main.py en cada llamada.
_window_target = None
_request_camera_frame = None


def _import_dependencias():
    global _window_target, _request_camera_frame
    if _window_target is None or _request_camera_frame is None:
        import main

        if _window_target is None:
            _window_target = main._window_target
        if _request_camera_frame is None:
            _request_camera_frame = main._request_camera_frame


_handle_original = handle


def handle(cleaned: str, brain, emit) -> str | None:
    _import_dependencias()
    return _handle_original(cleaned, brain, emit)
