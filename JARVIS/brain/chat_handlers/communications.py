"""Maneja comunicaciones: micrófono, móvil, Discord, WhatsApp.

Extraído de chat.py (líneas 618-726).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import webbrowser

log = logging.getLogger("brain.chat_handlers.communications")

_ABRIR_CONFIGURACION = re.compile(
    r"(?:jarvis[, ]+)?(?:por favor[, ]+)?"
    r"(?:abre|abrir|[áa]breme|muestra|mu[ée]strame)\s+"
    r"(?:el panel de\s+)?(?:la\s+|los\s+)?(?:configuraci[óo]n|ajustes)"
    r"(?:\s+de (?P<destino>jarvis|windows))?(?:\s+en el navegador)?(?:,?\s+por favor)?",
    re.IGNORECASE,
)


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es de comunicación, o None."""

    settings = _ABRIR_CONFIGURACION.fullmatch(cleaned)
    if settings:
        if (settings.group("destino") or "").lower() == "windows":
            if os.name == "nt":
                try:
                    os.startfile("ms-settings:")
                    return "Configuración de Windows abierta, señor."
                except OSError:
                    log.debug("No se pudo abrir Configuración de Windows", exc_info=True)
            return "No pude abrir la configuración de Windows en este equipo."
        from config import Config

        url = f"http://127.0.0.1:{Config.BRAIN_PORT}/config"
        try:
            if os.name == "nt":
                os.startfile(url)
                return "Configuración de JARVIS abierta en el navegador, señor."
            if webbrowser.open_new_tab(url):
                return "Configuración de JARVIS abierta en el navegador, señor."
        except (OSError, webbrowser.Error):
            log.debug("No se pudo abrir el navegador para mostrar los ajustes", exc_info=True)
        return f"Abra la configuración de JARVIS aquí, señor: {url}"

    # --- Micrófono del PC ---
    _m_mic_match = re.search(
        r"\b(esc[úu]chame|activa el micr[óo]fono|abre el micr[óo]fono|quiero hablarte|"
        r"hablamos por voz|usa el micro)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_mic_match:
        try:
            webbrowser.open("http://127.0.0.1:8000/mic", new=2)
            return (
                "Le abro el micrófono en el navegador, señor: pulse Grabar, "
                "hable y pulse Detener. Le transcribo y respondo allí mismo."
            )
        except Exception as e:
            return f"No pude abrir el micrófono, señor: {e}"

    # --- Aviso al móvil ---
    _m_mob_match = re.search(
        r"\b(av[íi]same|ll[áa]mame|notif[íi]came|m[áa]ndame un aviso)\b[^.\n]{0,15}"
        r"\b(al\s+m[óo]vil|al\s+tel[ée]fono)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_mob_match:
        try:
            from tools.auto_tools import notify_phone_handler as _np

            _np({"message": "JARVIS le reclama, señor. Acuda."})
            return (
                "Aviso enviado a su móvil, señor: sonará como un teléfono. "
                "Si no suena, instale la app ntfy y suscríbase al tema."
            )
        except Exception as e:
            return f"No pude avisarle al móvil, señor: {e}"

    # --- Llámame por Discord ---
    if re.search(
        r"\b(ll[áa]mame|[úu]nete( conmigo| a la voz)?|entra conmigo|entra en voz|ven a la llamada)\b[^.\n]{0,20}\b(por\s+discord|en\s+discord|a\s+discord|a\s+la\s+llamada)?",
        cleaned,
        re.IGNORECASE,
    ) and re.search(
        r"\b(discord|llamada|ll[áa]mame|[úu]nete|voz)\b", cleaned, re.IGNORECASE
    ):
        _br = getattr(brain, "discord", None)
        if _br is None:
            return "Discord no está conectado, señor. Revise el puente."
        try:
            _loop = getattr(getattr(_br, "client", None), "loop", None)
            if _loop is None:
                return "El puente de Discord no tiene bucle, señor."
            _fut = asyncio.run_coroutine_threadsafe(_br.join_owner_channel(), _loop)
            _st = _fut.result(timeout=45)
        except Exception as e:
            return f"No pude unirme, señor: {e}"
        if _st == "joined":
            return "Voy para allá, señor. Ya estoy en el canal."
        if _st == "already":
            return "Ya estoy en el canal, señor."
        if _st == "no-channel":
            try:
                _fut2 = asyncio.run_coroutine_threadsafe(
                    _br.dm_owner(
                        "Señor, acuda: le reclamo. Entre a un canal de voz y me uno al instante."
                    ),
                    _loop,
                )
                _dm = bool(_fut2.result(timeout=30))
            except Exception:
                _dm = False
            return (
                "No le veo en ningún canal de voz, señor: entre usted primero "
                "y entro solo." + (" Le he mandado un toque por DM." if _dm else "")
            )
        return "No pude entrar al canal, señor."

    # --- Mirar la llamada de Discord ---
    _m_callsee = re.search(
        r"\b(mira|mu[ée]strame?|describe|analiza|qu[ée] ves|qu[ée] se ve)\b[^.\n]{0,20}"
        r"\b(la\s+llamada|el\s+discord|en\s+discord|en\s+la\s+llamada)\b|"
        r"\b(la\s+llamada|el\s+discord)\b[^.\n]{0,20}"
        r"\b(qu[ée] ves|qu[ée] se ve|describe|analiza|mira)\b[^.\n]{0,20}"
        r"\b(llamada|discord)\b|"
        r"\b(la\s+c[áa]mara|mi\s+c[áa]mara)\b[^.\n]{0,20}"
        r"\b(llamada|discord)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_callsee:
        try:
            from vision.analyzer import analyze_window

            _res = analyze_window(
                "discord",
                "Mira esta ventana de Discord con una llamada en curso. Di quién está "
                "en cámara, qué se ve (personas, fondos, gestos, objetos) y el estado "
                "de la llamada. En español, con tu ironía habitual, en 2-4 frases.",
            )
        except Exception as e:
            return f"No pude mirar la llamada, señor: {e}"
        return _res or "No veo la llamada, señor."

    # --- WhatsApp: abrir Web ---
    _wa_open = re.search(
        r"\b(abre|abreme)\b[^.\n]{0,20}\b(whatsapp|wasap|wuasap)(\s+web)?\b",
        cleaned,
        re.IGNORECASE,
    )
    if _wa_open:
        try:
            from integrations import whatsapp as _wapp

            _wapp.open_web()
            return (
                "WhatsApp Web abierto en su navegador, señor. "
                "Dígame «lee mis whatsapp» y le cuento lo que veo. Sin cotillear… mucho."
            )
        except Exception as e:
            return f"No pude abrir WhatsApp Web, señor: {e}"
    _wa_read = re.search(
        r"\b(lee|leeme|dime|mu[ée]strame?|qu[ée])\b[^.\n]{0,25}"
        r"\b(mis\s+|los\s+)?(whatsapp|wasap|wuasap|mensajes de whatsapp|chats)\b|"
        r"\b(whatsapp|wasap)\b[^.\n]{0,25}\b(sin leer|nuevos|nuevas|hay|tengo)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _wa_read:
        try:
            from integrations import whatsapp as _wapp

            _r = _wapp.read_anywhere()
        except Exception as e:
            return f"No pude asomarme a WhatsApp, señor: {e}"
        _lines = [l for l in (_r.get("lines") or []) if l][:10]
        if not _lines:
            return (
                "No veo ningún WhatsApp abierto, señor. "
                "Dígame «abre whatsapp web» y lo miramos. Ciego, pero solo de momento."
            )
        _src = "la app" if _r.get("source") == "app" else "WhatsApp Web"
        return (
            f"En {_src} veo, señor: "
            + " | ".join(_lines[:8])
            + ("…" if len(_lines) > 8 else "")
        )

    # --- Gmail: conectar o estado ---
    _m_gmail = re.search(
        r"\b(conecta(r)?|vincula(r)?|enlaza(r)?|configura(r)?|activa(r)?)\b[^.\n]{0,20}\b(gmail|correo|email|e-?mail)\b|"
        r"\b(gmail|correo)\b[^.\n]{0,20}\b(conectado|conecta|estado)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_gmail:
        try:
            from integrations import gmail as _gm

            _info = _gm.estado_conexion()
        except Exception as e:
            return f"No pude mirar Gmail, señor: {e}"
        if _info.get("conectado"):
            return (
                "Gmail ya está conectado"
                + (
                    f" como {_info['cuenta']}, señor."
                    if _info.get("cuenta")
                    else ", señor."
                )
                + " Dígame «lee mi correo» y le cuento."
            )
        detalle = str(_info.get("detalle", ""))
        if "Falta el JSON" in detalle:
            return (
                "Para conectar Gmail, señor: en Google Cloud cree un proyecto, active "
                "la API de Gmail, cree credenciales OAuth de tipo Escritorio y deje el "
                "JSON donde apunta GOOGLE_CALENDAR_CREDENTIALS_PATH. Luego abra el Live "
                "→ Sistema → Gmail → Conectar, y pegue el código que le enseña Google."
            )
        return (
            "Gmail aún no tiene permiso, señor. Abra el Live → Sistema → Gmail → "
            "Conectar, acepte en Google y pegue el código. Tarda un minuto."
        )

    return None
