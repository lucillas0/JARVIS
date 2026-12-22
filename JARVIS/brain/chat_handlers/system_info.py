"""Maneja consultas del sistema: Raspberry, VM, IP, archivos.

Extraído de chat.py (líneas 254-363).
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("brain.chat_handlers.system_info")


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es una consulta del sistema, o None."""
    from patrones import _RASPI_INFO_RE, _VM_IP_RE, _m_where_re

    # --- Info de la Raspberry: IP / hostname ---
    m_raspi_info = _RASPI_INFO_RE.search(cleaned)
    if m_raspi_info:
        try:
            from tools.raspberry_tools import raspberry_exec_handler
        except Exception as e:
            return f"No pude consultar la Raspberry, señor: {e}. La tecnología, obediente hasta que deja de serlo."
        cmd = "hostname"
        if re.search(r"\b(ip|direcci[óo]n)\b", m_raspi_info.group(0), re.IGNORECASE):
            cmd = "hostname -I"
        try:
            res = raspberry_exec_handler({"command": cmd})
        except Exception as e:
            return f"No pude consultar la Raspberry, señor: {e}. La tecnología, obediente hasta que deja de serlo."
        err = (res.get("error") or "").strip()
        out = (res.get("output") or "").strip()
        if err and not out:
            return f"No pude consultar la Raspberry, señor: {err}. Misterios de la red."
        if not out:
            return (
                "La Raspberry no reportó nada por SSH, señor. Misteriosa, la pequeña."
            )
        if cmd == "hostname":
            return (
                f"El hostname de la Raspberry, señor: {out.splitlines()[0]}. "
                "Nombre con pedigrí."
            )
        items = out.split()
        return (
            f"Las IP de la Raspberry, señor: {', '.join(items[:6])}"
            + ("…" if len(items) > 6 else "")
            + ". "
            "La máquina no esconde nada. Casi decepcionante."
        )

    # --- IP de una VM VirtualBox ---
    m_vm_ip = _VM_IP_RE.search(cleaned)
    if m_vm_ip and (m_vm_ip.group(1) or "").strip():
        _vm_name = m_vm_ip.group(1).strip().rstrip(".,!?")
        if _vm_name.lower() not in (
            "raspberry",
            "raspi",
            "pi",
            "servidor",
            "nube",
            "nextcloud",
            "cloud",
            "máquina",
            "maquina",
        ):
            try:
                from tools.virtualbox_tools import vbox_ip_handler

                _vr = vbox_ip_handler({"name": _vm_name})
            except Exception as e:
                return f"No pude consultar la IP de {_vm_name}, señor: {e}"
            _vips = _vr.get("ips") or []
            if _vr.get("state") not in ("encendida", "running"):
                return (
                    f"{_vr.get('vm', _vm_name)} está "
                    f"{_vr.get('state', 'apagada')}, señor: sin IP "
                    f"invitada. ¿La arranco?"
                )
            if not _vips:
                return (
                    f"{_vr.get('vm', _vm_name)} está encendida pero no "
                    f"reporta IP, señor (¿Guest Additions?)."
                )
            return (
                f"La IP de {_vr.get('vm', _vm_name)}, señor: "
                f"{', '.join(_vips)}. Localizada."
            )

    # --- Árbol de archivos del PC ---
    m_where = _m_where_re.search(cleaned)
    if m_where and (m_where.group(1) or "").strip():
        _parece_web = False
        try:
            from integrations import atajos as _at2

            _parece_web = _at2.resolver(m_where.group(1).strip()) is not None
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "chat_handlers.system_info.atajos")
        if not _parece_web:
            try:
                from memory import filetree as _ft

                _hits = _ft.find_fast(m_where.group(1).strip(), limit=4)
            except Exception as e:
                return f"No pude buscar en el índice, señor: {e}"
            if not _hits:
                return (
                    f"No encuentro «{m_where.group(1).strip()}» en su "
                    f"equipo, señor. Dígame la carpeta o indexe la unidad "
                    f"completa."
                )
            if len(_hits) == 1:
                return f"Ahí lo tiene, señor: {_hits[0]}"
            return (
                f"Le he encontrado {len(_hits)} coincidencias, señor. "
                f"La más probable: {_hits[0]}."
            )

    _m_idx = re.search(
        r"\b(indexa|indexar|rastrea|rastrear)\b[^.\n]{0,10}\b(?:la\s+carpeta\s+)?(.+)$",
        cleaned,
        re.IGNORECASE,
    )
    if _m_idx and (_m_idx.group(2) or "").strip():
        try:
            from memory import filetree as _ft

            _roots = _ft.add_root(_m_idx.group(2).strip().strip("\"'"))
            _ft.reindex_background()
            return (
                f"Rastreando {_m_idx.group(2).strip()}, señor "
                f"({len(_roots)} raíces en total). Enseguida lo tengo fichado."
            )
        except Exception as e:
            return f"No pude indexar eso, señor: {e}"

    return None
