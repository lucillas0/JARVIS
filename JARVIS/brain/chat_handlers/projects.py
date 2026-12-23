"""Maneja recordar y continuar proyectos.

Extraído de chat.py (líneas 412-456).
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("brain.chat_handlers.projects")


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es sobre proyectos, o None."""

    _m_proj_rem_match = re.search(
        r"\b(recuerda|apunta|guarda)\b[^.\n]{0,20}\b(el\s+proyecto|que\s+el\s+proyecto|proyecto)\s+"
        r"([\w \.\-áéíóúñü]{2,40}?)\s+(est[áa] en|vive en|:)\s+(.+)$",
        cleaned,
        re.IGNORECASE,
    )
    if _m_proj_rem_match:
        try:
            from memory import projects as _pj

            _saved = _pj.remember(
                _m_proj_rem_match.group(3), _m_proj_rem_match.group(5)
            )
            return (
                f"Proyecto {_saved.get('name')} archivado, señor: "
                f"{_saved.get('path', '')}. No se me olvida. Casi nunca."
            )
        except Exception as e:
            return f"No pude apuntar el proyecto, señor: {e}"

    _m_proj_go_match = re.search(
        r"\b(contin[úu]a|retoma|sigue con|trabajemos en)\b[^.\n]{0,20}"
        r"\b(el\s+proyecto\s+|proyecto\s+|con\s+)?([\w \.\-áéíóúñü]{2,40})",
        cleaned,
        re.IGNORECASE,
    )
    if _m_proj_go_match and (_m_proj_go_match.group(3) or "").strip():
        try:
            from memory import projects as _pj

            _p = _pj.recall(_m_proj_go_match.group(3))
        except Exception:
            _p = None
        if _p and _p.get("path"):
            _pp = _p["path"]
            _tree, _gst = "", ""
            try:
                from tools.auto_tools import list_dir_handler as _ls

                _items = _ls({"path": _pp}).get("entries", [])[:15]
                _tree = ", ".join(_items)
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "chat_handlers.projects.arbol")
            try:
                from tools.git_tools import git_status_handler as _gs

                _gst = _gs({"path": _pp}).get("status", "")
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "chat_handlers.projects.git")
            _notes = (_p.get("notes", "") or "")[:400]
            return (
                f"Proyecto {_p.get('name')}: {_pp}. Notas: "
                f"{_notes or '—'}. Archivos: {_tree or '?'}. Git: {_gst or '?'}"
            )
        else:
            return (
                "¿Qué proyecto, señor? Dígame «recuerda el proyecto X está en RUTA» "
                "y lo archivamos. Mi memoria es buena, pero necesita datos."
            )

    return None
