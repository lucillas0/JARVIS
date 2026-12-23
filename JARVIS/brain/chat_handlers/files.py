"""Maneja archivos: descargar, mover, traducir.

Extraído de chat.py (líneas 551-615).
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("brain.chat_handlers.files")


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es sobre archivos/traducción, o None."""

    if re.fullmatch(
        r"(?:jarvis[, ]+)?(?:lista|muestra|mu[ée]strame|qu[eé] hay en)\s+"
        r"(?:(?:mis|los)\s+archivos\s+(?:de|en)\s+)?nextcloud",
        cleaned,
        re.IGNORECASE,
    ):
        from integrations.raspberry import nextcloud_list

        result = nextcloud_list()
        if result.get("error"):
            return f"No pude consultar Nextcloud. {result['error']}"
        items = result.get("items") or []
        if not items:
            return "La carpeta de inicio de Nextcloud está vacía."
        nombres = "\n".join(f"• {item['name']}" for item in items[:20])
        resto = f"\nY {len(items) - 20} elementos más." if len(items) > 20 else ""
        return f"Estos son los archivos y carpetas de Nextcloud:\n{nombres}{resto}"

    # --- Traducir lo visible en pantalla/ventana ---
    _m_trs_match = re.search(
        r"\btraduce\b[^.\n]{0,30}\b(lo que (hay|se ve|pone)|la pantalla|esta ventana|la ventana)\b[^.\n]{0,20}"
        r"(al\s+(ingl[ée]s|espa[ñn]ol|franc[ée]s|alem[áa]n|italiano|portugu[ée]s))?|"
        r"\b(qu[ée] pone|qu[ée] dice)\b[^.\n]{0,20}\b(en\s+la\s+pantalla|en\s+pantalla)\b[^.\n]{0,20}"
        r"\b(traduce|trad[úu]cemelo|traducido)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_trs_match:
        _tlang = "español"
        _m_tl = re.search(
            r"al\s+(ingl[ée]s|espa[ñn]ol|franc[ée]s|alem[áa]n|italiano|portugu[ée]s)\b",
            cleaned,
            re.IGNORECASE,
        )
        if _m_tl:
            _tlang = _m_tl.group(1).lower()
        try:
            from vision.analyzer import analyze_screen

            _res = analyze_screen(
                f"Lee TODO el texto visible en pantalla y tradúcelo al {_tlang}. "
                f"Responde solo con la traducción, y al final una línea con el contexto "
                f"(qué ventana/app es). En {_tlang}."
            )
        except Exception as e:
            return f"No pude mirar la pantalla, señor: {e}"
        return _res or "No veo nada legible en pantalla, señor."

    # --- Traducir al instante ---
    _m_tr_match = re.search(
        r"\btraduce\b\s+(?:me\s+|esto\s+)?[\"«:]?\s*(?P<txt>.+?)\s*[\"»]?\s+"
        r"\bal\s+(?P<lang>ingl[ée]s|espa[ñn]ol|franc[ée]s|alem[áa]n|italiano|portugu[ée]s)\b|"
        r"\bc[óo]mo se dice\b\s+[\"«]?(?P<txt2>.+?)[\"»]?\s+en\s+(?P<lang2>ingl[ée]s|espa[ñn]ol)\b|"
        r"\btranslate\b\s+(?P<txt3>.+?)\s+to\s+(?P<lang3>english|spanish)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_tr_match:
        _txt = (
            (
                _m_tr_match.group("txt")
                or _m_tr_match.group("txt2")
                or _m_tr_match.group("txt3")
                or ""
            )
            .strip()
            .strip('"«»')
            .strip(": ")
            .strip()
        )
        _lang = (
            (
                _m_tr_match.group("lang")
                or _m_tr_match.group("lang2")
                or _m_tr_match.group("lang3")
            )
            or ""
        ).lower()
        _dst = {
            "inglés": "en",
            "ingles": "en",
            "english": "en",
            "español": "es",
            "espanol": "es",
            "spanish": "es",
            "francés": "fr",
            "frances": "fr",
            "alemán": "de",
            "aleman": "de",
            "italiano": "it",
            "portugués": "pt",
            "portugues": "pt",
        }.get(_lang, "en")
        _src = "en" if _dst == "es" else ("es" if _dst == "en" else "auto")
        if _txt:
            try:
                from tools.translate_tools import translate_text as _trx

                _r = _trx(_txt, _src, _dst)
                return f"{_r.get('text', '')} ({_r.get('via', '')}, señor.)"
            except Exception as e:
                return f"No pude traducirlo, señor: {e}"

    return None
