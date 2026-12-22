"""Maneja Nextcloud y biblioteca local de apuntes.

Extraído de chat.py (líneas 196-251).
"""

from __future__ import annotations

import logging
import os
import re

log = logging.getLogger("brain.chat_handlers.memory_docs")


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es sobre Nextcloud/apuntes, o None."""
    from patrones import _DOC_FORGET_RE, _DOC_REINDEX_RE, _DOC_STATUS_RE, _DOC_USE_RE

    # --- Nextcloud: indexar bajo pedido o estado del índice ---
    _m_nc_idx = re.search(
        r"\b(indexa|reindexa|indexado|indexada|actualiza el [íi]índice)\b"
        r"[^.\n]{0,25}\b(?:el\s+|la\s+)?(?:nextcloud|nube|cloud)\b|"
        r"\b(?:nextcloud|nube|cloud)\b[^.\n]{0,25}\b(indexa|reindexa|"
        r"indexado|indexada)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_nc_idx:
        import library as _lib

        _verb = ((_m_nc_idx.group(1) or "") or (_m_nc_idx.group(2) or "")).lower()
        if _verb in ("indexado", "indexada"):
            _ns = _lib.nc_stats()
            return (
                f"Del Nextcloud tengo indexados, señor: {_ns['files']} archivos "
                f"({_ns['chunks']} fragmentos)."
            )
        _force = bool(re.search(r"\breindexa\b", cleaned, re.IGNORECASE))
        if _lib.index_nextcloud_background(emit=emit, force=_force):
            return (
                "Indexando el Nextcloud en segundo plano, señor. "
                "La nube no corre, flota; le aviso al terminar."
            )
        return (
            "Ya hay un indexado en curso, señor. Hasta yo necesito mi tiempo. A veces."
        )

    # --- Biblioteca local de apuntes ---
    _is_nc_msg = bool(
        re.search(
            r"\b(nextcloud|nube|cloud|explod\w*|nexcl\w*"
            r"|necl\w*)\b",
            cleaned,
            re.IGNORECASE,
        )
    )
    m_use = _DOC_USE_RE.search(cleaned)
    if m_use and not _is_nc_msg:
        import library as _lib

        cand = m_use.group(1).strip().strip("\"'")
        if not os.path.isdir(os.path.abspath(os.path.expandvars(cand))):
            return f"No veo esa carpeta, señor: {cand}. Dígame la ruta completa."
        roots = _lib.set_roots(_lib.get_roots() + [cand])
        _lib.index_in_background(roots, emit=emit)
        return (
            f"De acuerdo, señor. Usaré {cand} para sus apuntes. "
            f"Indexando en segundo plano ({len(roots)} carpeta(s) en total)…"
        )
    if _DOC_FORGET_RE.search(cleaned) and not _is_nc_msg:
        import library as _lib

        _lib.forget_all()
        return "Olvidadas las carpetas y el índice, señor."
    if _DOC_REINDEX_RE.search(cleaned) and not _is_nc_msg:
        import library as _lib

        if not _lib.get_roots():
            return "No tengo carpetas que reindexar, señor. Dígame cuál usar."
        _lib.index_in_background(force=True, emit=emit)
        return "Reindexando sus apuntes en segundo plano, señor."
    if _DOC_STATUS_RE.search(cleaned) and not _is_nc_msg:
        import library as _lib

        st = _lib.stats()
        if not st["roots"]:
            return (
                "Sin carpetas de apuntes, señor. Dígame «usa la carpeta …» "
                "con la ruta completa y la indexo."
            )
        try:
            _ns = _lib.nc_stats()
        except Exception:
            _ns = {"files": 0, "chunks": 0}
        _local_files = max(0, st["files"] - _ns["files"])
        detail = ", ".join(st["roots"][:4])
        more = "" if len(st["roots"]) <= 4 else f" (+{len(st['roots']) - 4} más)"
        return (
            f"Apuntes: {_local_files} archivos en: {detail}{more}. "
            f"Nextcloud: {_ns['files']} archivos ({_ns['chunks']} fragmentos)."
        )

    return None
