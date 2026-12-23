"""Maneja los protocolos del señor (automatizaciones con disparador).

Extraído de chat.py (líneas 98-132).
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("brain.chat_handlers.protocols")

_PROTOCOLO_MATUTINO = re.compile(
    r"(?:jarvis[, ]+)?(?:por favor[, ]+)?"
    r"(?:(?:activa|inicia|ejecuta|pon en marcha)\s+(?:el |la )?)?"
    r"(?:buenos d[ií]as|despierta|wake up|"
    r"(?:protocolo|rutina)\s+(?:matutin[oa]|(?:de\s+)?(?:despertar|buenos d[ií]as|la ma[ñn]ana)))"
    r"(?:[, ]+jarvis)?(?:[, ]+por favor)?",
    re.IGNORECASE,
)


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje activa un protocolo, o None."""
    try:
        from memory import protocols as _prot

        _proto = _prot.match(cleaned)
    except Exception:
        _proto = None
    if not _proto:
        if _PROTOCOLO_MATUTINO.fullmatch(cleaned):
            from main import _launch_wake_up

            return _launch_wake_up()
        return None

    _outs = []
    try:
        emit(
            {
                "type": "action_status",
                "label": _proto.get("name", "Protocolo"),
                "state": "running",
            }
        )
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "chat_handlers.protocols.modulo")

    for _a in (_proto.get("actions") or [])[:8]:
        try:
            _tr = _run_tool_sync(_a.get("tool", ""), _a.get("params", {}) or {})
            if _tr.get("status") == "success":
                _outs.append(_tool_result_to_frase(_a.get("tool", ""), _tr))
            else:
                _outs.append(f"{_a.get('tool')}: {_tr.get('message', 'falló')}")
        except Exception as e:
            _outs.append(f"{_a.get('tool', '?')}: {e}")
            break

    try:
        emit(
            {
                "type": "action_status",
                "label": _proto.get("name", "Protocolo"),
                "state": "done",
            }
        )
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "chat_handlers.protocols.modulo")

    _say = (_proto.get("say") or "").strip()
    _body = " ".join(o for o in _outs if o).strip()
    _head = f"Protocolo {_proto.get('name')}, señor. " if _say or _body else ""
    return (
        f"{_head}{_say + ' ' if _say else ''}{_body}".strip()
        or f"Protocolo {_proto.get('name')} ejecutado, señor."
    )


# Estos nombres se importan dentro de la función para evitar ciclos con main.py.
# Se resuelven en cada llamada a _handle.
_run_tool_sync = None
_tool_result_to_frase = None


def _import_dependencias():
    """Carga _run_tool_sync y _tool_result_to_frase desde main.py."""
    global _run_tool_sync, _tool_result_to_frase
    if _run_tool_sync is None or _tool_result_to_frase is None:
        import main

        if _run_tool_sync is None:
            _run_tool_sync = main._run_tool_sync
        if _tool_result_to_frase is None:
            _tool_result_to_frase = main._tool_result_to_frase


# Sobrescribimos handle para importar dependencias en la primera llamada.
_handle_original = handle


def handle(cleaned: str, brain, emit) -> str | None:
    _import_dependencias()
    return _handle_original(cleaned, brain, emit)
