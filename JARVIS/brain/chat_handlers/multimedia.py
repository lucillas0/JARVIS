"""Maneja multimedia: YouTube, Spotify, modo juego.

Extraído de chat.py (líneas 485-531).
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("brain.chat_handlers.multimedia")


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es multimedia, o None."""

    # --- YouTube ---
    _m_yt_match = re.search(
        r"\b(pon|reproduce|abre|busca)\b[^.\n]{0,10}(.+?)\s+en\s+youtube\s*$",
        cleaned,
        re.IGNORECASE,
    )
    if _m_yt_match and (_m_yt_match.group(2) or "").strip():
        try:
            import webbrowser
            from urllib.parse import quote as _q

            webbrowser.open(
                "https://www.youtube.com/results?search_query="
                + _q(_m_yt_match.group(2).strip())
            )
            return (
                f"YouTube con {_m_yt_match.group(2).strip()}, señor. "
                f"Buena elección. Probablemente."
            )
        except Exception as e:
            return f"No pude abrir YouTube, señor: {e}"

    # --- Playlist de Spotify ---
    _m_pl_match = re.search(
        r"\b(pon|reproduce)\b[^.\n]{0,10}\bmi\s+playlist\s+(?:de\s+)?([\w \.\-áéíóúñü]{2,40})",
        cleaned,
        re.IGNORECASE,
    )
    if _m_pl_match and (_m_pl_match.group(2) or "").strip():
        try:
            from tools.system_tools import spotify_play_name_handler as _sp

            _r = _sp({"name": _m_pl_match.group(2).strip(), "kind": "playlist"})
            return f"Sonando {_r.get('name', '')}, señor. Suba el volumen."
        except Exception as e:
            return (
                f"No pude, señor: {e} (Spotify API sin configurar: Client ID/Secret)."
            )

    # --- Modo juego ---
    _m_game_match = re.search(
        r"\b(prepara(r)? el pc para jugar|modo juego|vamos a jugar)\b"
        r"(\s+a\s+([\w \.\-áéíóúñü]{2,30}))?",
        cleaned,
        re.IGNORECASE,
    )
    if _m_game_match:
        try:
            from tools.auto_tools import gpu_status_handler as _gpu
            from tools.syshealth_tools import perf_advisor_handler as _pa

            _p = _pa({})
            _g = _gpu({})
        except Exception as e:
            return f"No pude revisar recursos, señor: {e}"
        _gm = (
            (_m_game_match.group(4) or "").strip()
            if (_m_game_match.lastindex and _m_game_match.lastindex >= 4)
            else ""
        )
        _launch = ""
        if _gm:
            try:
                from tools.auto_tools import launch_game_handler as _lg

                _ = _lg({"game": _gm})
                _launch = f" Lanzando {_gm} (Steam). Que gane el mejor (usted)."
            except Exception as e:
                _launch = f" No pude lanzar {_gm}, señor: {e}."
        return (
            f"PC listo para jugar, señor. CPU {_p.get('cpu_avg', '?')}%, "
            f"RAM {_p.get('ram_pct', '?')}%. GPU: {_g.get('gpu', '?')}. "
            f"Consejos: {'; '.join(_p.get('tips', []) or ['ninguno'])}.{_launch}"
        )

    return None
