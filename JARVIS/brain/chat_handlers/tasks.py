"""Maneja tareas programadas.

Extraído de chat.py (líneas 459-482).
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("brain.chat_handlers.tasks")


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es sobre tareas programadas, o None."""

    _m_task_match = re.search(
        r"\b(recu[ée]rdame|programa|crea una tarea)\b\s+(.+?)\s+"
        r"(a las\s+\d{1,2}:\d{2}|en\s+\d+\s*(?:h|m\b|minutos?|horas?)|"
        r"cada\s+\d+\s*(?:h|m\b|minutos?|horas?))\s*$",
        cleaned,
        re.IGNORECASE,
    )
    if _m_task_match:
        try:
            from tools.auto_tools import schedule_task_handler as _st

            _r = _st(
                {
                    "name": _m_task_match.group(2).strip()[:50],
                    "message": _m_task_match.group(2).strip(),
                    "when": _m_task_match.group(3).strip(),
                }
            )
            return (
                f"Tarea programada para las {_r.get('at', '?')}"
                f"{_r.get('repeat', '')}, señor. No se me olvida. Casi nunca."
            )
        except Exception as e:
            return f"No pude programarla, señor: {e}. Formatos: HH:MM, en 2h, cada 1h."
    if re.search(
        r"\b(qu[ée] tareas|tareas pendientes|mis tareas)\b", cleaned, re.IGNORECASE
    ):
        try:
            from tools.auto_tools import list_tasks_handler as _lt

            _t = _lt({}).get("tasks", [])
            if not _t:
                return "Sin tareas pendientes, señor. Agenda despejada."
            return "Tareas, señor: " + "; ".join(_t[:6]) + "."
        except Exception as e:
            return f"No pude mirar la agenda, señor: {e}"

    return None
