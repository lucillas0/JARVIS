"""Maneja investigación web y páginas.

Extraído de chat.py (líneas 913-996).
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("brain.chat_handlers.research")


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es investigación/página, o None."""
    from patrones import _DEEP_NO_RE, _DEEP_SI_RE

    # _extract_url/_last_url/_virustotal_rapido/_read_page/_research /
    # _summarize_deep/_apply_scan_fixes viven en main, no en patrones:
    # importarlas de patrones lanzaba ImportError y este handler moria en
    # silencio (chat.py lo captura), sin investigar nada nunca.
    try:
        from main import (
            _apply_scan_fixes,
            _extract_url,
            _last_url,
            _read_page,
            _research,
            _summarize_deep,
            _virustotal_rapido,
        )
    except Exception:  # pragma: no cover - si main no carga, no se actua
        _extract_url = _last_url = _virustotal_rapido = None
        _read_page = _research = _summarize_deep = _apply_scan_fixes = None
    if _extract_url is None or _research is None or _virustotal_rapido is None:
        return None

    def _investigar(tema, **kw):
        # Si la búsqueda revienta, se DICE, no se deja caer al modelo: sin
        # esto el señor pedía «quién ganó el Balón de Oro ayer», algo fallaba
        # dentro, chat.py capturaba la excepción en silencio y el modelo
        # contestaba de memoria con el ganador de un año cualquiera.
        try:
            return _research(tema, **kw)
        except Exception as exc:
            log.warning("investigación falló para %r: %s", tema, exc)
            causa = str(exc)[:160].strip() or type(exc).__name__
            return (
                f"Quise buscar «{tema}», señor, pero la búsqueda falló "
                f"({causa}). Dígame si lo reintento o si lo investigo "
                f"de otra forma."
            )

    # --- VirusTotal explícito ---
    if re.search(r"\b(virus\s?total|virustotal)\b", cleaned, re.IGNORECASE):
        _r = _virustotal_rapido(cleaned)
        if _r:
            return _r

    # --- Página web ---
    _u = _extract_url(cleaned)
    if not _u and re.search(
        r"\b(esta|esa|el)\s+(p[aá]gina|web|sitio|enlace)\b", cleaned, re.IGNORECASE
    ):
        _u = _last_url()
    if _u:
        _leer = re.search(
            r"\b(investiga\w*|lee\w*|leer|resum\w*|analiza\w*|"
            r"explica\w*|cuenta\w*|estudia\w*|documenta\w*|"
            r"qu[eé]\s+(dice|pone|hay|sal|tiene|explica)|"
            r"contenido|informaci[óo]n|"
            r"de qu[eé] (trata|habla)|busca(me)?\s+(en|dentro))\b",
            cleaned,
            re.IGNORECASE,
        )
        _abrir = re.search(
            r"\b(abre(r|me|la)?|abrir|visita(r|me)?|visitar|"
            r"entra(r)? en|muestrame\s+en\s+el\s+navegador)\b",
            cleaned,
            re.IGNORECASE,
        )
        if _leer:
            return _read_page(_u, abrir=bool(_abrir))
        if _abrir:
            try:
                import webbrowser as _wb

                _wb.open(_u)
                return f"Página abierta, señor: {_u}"
            except Exception as e:
                return f"No pude abrirla, señor: {e}"

    # --- Webapp dentro de la pizarra ---
    _m_app = re.match(
        r"^\s*(?:abre|abreme|abrir|lanza|l[aá]nzame|inicia|entra\s+en)\s+"
        r"(?:la\s+|el\s+|una\s+|un\s+)?(.{2,40}?)\s*(?:en\s+mi\s+pizarra|"
        r"en\s+la\s+pizarra|dentro)?\s*[.!?]?\s*$",
        cleaned,
        re.IGNORECASE,
    )
    if _m_app:
        from tools import webapp as _wa_mod

        _wa = _wa_mod(_m_app.group(1))
        if _wa:
            _label, _url = _wa
            emit({"type": "open_webapp", "url": _url, "label": _label})
            return (
                f"He abierto {_label} dentro de la pizarra, señor. "
                "Si lo quiere en el navegador de verdad, me lo dice."
            )

    # --- Investigación explícita («investiga», «busca», «averigua»...) ---
    # Esta rama se perdió al trocear chat.py: el señor decía «investiga la
    # energía nuclear» y el mensaje se iba al modelo, que contestaba de
    # memoria sin buscar nada. La pregunta factual de abajo cubre el caso
    # SIN verbo; esta cubre el verbo.
    _m_inv = re.match(
        r"^\s*(?:oye[,\s]+|oiga[,\s]+|jarvis[,\s]+|por\s+favor[,\s]+)*"
        r"(?:investiga(?:me|lo)?|averigua(?:me|lo)?|busca(?:me|lo)?|"
        r"b[uú]scame|indaga(?:me)?|profundiza(?:me)?|documenta(?:me)?)"
        r"\s+(?:en\s+|sobre\s+|acerca\s+de\s+)?(.+)$",
        cleaned,
        re.IGNORECASE,
    )
    if _m_inv and _research is not None:
        _tema = _m_inv.group(1).strip(" .¡!¿?\"'")
        try:
            from tools.web_tools import dias_de_recencia, reformular_consulta

            _tema = reformular_consulta(_tema)
            _dias = dias_de_recencia(cleaned)
        except Exception:
            _dias = 0
        return _investigar(_tema, quick=True, dias=_dias)

    # --- Normalizar typos de recencia antes de decidir ---
    # El senor escribe aller/haller por ayer. Sin esto, dias_de_recencia
    # devolvia 0 y colaba un titular de hace un ano como respuesta de ayer.
    try:
        cleaned = re.sub(
            r"\b(aller|haller|ayeer|ayerr|allier)\b",
            "ayer",
            cleaned,
            flags=re.IGNORECASE,
        )
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "chat_handlers.research.ayer")

    # --- Evento con nombre propio SIN palabra de pregunta ---
    # <<el balon de oro ayer>> o <<bota de oro 2026>> no llevan quien/cual:
    # la rama factual de abajo pedia palabra de pregunta y esto se iba al
    # modelo, que contestaba de memoria. Si hay evento + (recencia o ano
    # o verbo de resultado), se investiga solo, sin pedir donde buscar.
    if _research is not None and re.search(
        r"\b(bal[óo]n de oro|bota de oro|premio(s)? (nobel|goya|oscar)|"
        r"mundial|eurocopa|champions|liga|oscar|grammy|goya|elecciones)\b",
        cleaned,
        re.IGNORECASE,
    ):
        try:
            from tools.web_tools import dias_de_recencia, reformular_consulta

            _tema = reformular_consulta(cleaned)
            _dias = dias_de_recencia(cleaned)
        except Exception:
            import datetime as _dt

            _tema = cleaned.strip()
            _anio = str(_dt.datetime.now().year)
            if _anio not in _tema:
                _tema = f"{_tema} {_anio}"
            _dias = 2
        return _investigar(_tema, quick=True, dias=_dias)

    # --- Pregunta factual de actualidad SIN verbo de búsqueda ---
    # «quién ganó el Balón de Oro ayer»: sin «busca/investiga» el LLM
    # contestaba de memoria (el de un año cualquiera). Si parece un hecho
    # fechable o cambiante, se investiga solo con el año actual añadido,
    # sin pedirle al señor que diga dónde buscar.
    if _research is not None and re.search(
        r"\b(quien|qui\u00e9n|cu[aá]l(?:es)?|cu[aá]ndo|cu[aá]nto(?:s)?|d[oó]nde)\b[^.\n]{0,80}\b("
        r"gan[oó]|gana|fue(?:ron)?|qued[oó]|queda|resultado|marcador|"
        r"campe[óo]n|bal[óo]n de oro|bota de oro|premio|ganador(?:a|es)?|"
        r"mundial|eurocopa|champions|liga|oscar|grammy|elecciones)\b|"
        r"\b(ayer|anoche|hoy|esta semana|este (?:a\u00f1o|mes|fin de semana)|"
        r"[úu]ltimo|[úu]ltima|actual(?:es)?)\b[^.\n]{0,60}\b(gan|resultado|"
        r"qui[eé]n|cu[aá]l|bal[óo]n|campe[óo]n|premio|f[uú]tbol|partido)\b",
        cleaned,
        re.IGNORECASE,
    ):
        # La pregunta no es la consulta: se queda el tema y el año. Ademas,
        # si dice «ayer» solo valen noticias de los ultimos dos dias; si no,
        # un titular de hace un año cuela como respuesta.
        try:
            from tools.web_tools import dias_de_recencia, reformular_consulta

            _tema = reformular_consulta(cleaned)
            _dias = dias_de_recencia(cleaned)
        except Exception:
            import datetime as _dt

            _tema = cleaned.strip()
            _anio = str(_dt.datetime.now().year)
            if _anio not in _tema:
                _tema = f"{_tema} {_anio}"
            _dias = 0
        return _investigar(_tema, quick=True, dias=_dias)

    # --- Seguimiento de una investigación ---
    if getattr(brain, "_pending_deep", None):
        if _DEEP_SI_RE.match(cleaned):
            _deep = brain._pending_deep
            brain._pending_deep = None
            _what_deep = _deep.get("urls") or []
            if (
                re.search(
                    r"\b(fuente|enlaces?|los enlaces|todo|enter[oa]s?|completo|entero)\b",
                    cleaned,
                    re.IGNORECASE,
                )
                and _what_deep
            ):
                try:
                    from tools.web_tools import web_fetch_handler

                    _txt = "\n\n---\n\n".join(
                        (
                            web_fetch_handler({"url": u, "timeout": 15}).get("content")
                            or ""
                        )[:3000]
                        for u in _what_deep[:2]
                    )
                    return (
                        _research(_deep.get("topic", ""), deep=True)
                        if len(_txt) < 400
                        else _summarize_deep(_deep.get("topic", ""), _txt, _what_deep)
                    )
                except Exception as _exc:
                    from errores import silenciado

                    silenciado(_exc, "chat_handlers.research.modulo")
            return _investigar(_deep.get("topic", ""), deep=True)
        if _DEEP_NO_RE.match(cleaned):
            brain._pending_deep = None
            return "Con eso me doy por servido, señor. Diga si quiere otra cosa."

    # --- Respuesta a una investigación pendiente ---
    if brain._pending_scan and re.match(
        r"^\s*(s[ií]|si|claro|adelante|dale|"
        r"hazlo|s[ií] por favor|yes)\b",
        cleaned,
        re.IGNORECASE,
    ):
        _findings = brain._pending_scan
        brain._pending_scan = None
        return _apply_scan_fixes(_findings)
    if brain._pending_scan and re.match(
        r"^\s*(no|nop|nel|negativo|"
        r"no gracias|bestia|nah|"
        r"no lo arregles|dejalo)\b",
        cleaned,
        re.IGNORECASE,
    ):
        brain._pending_scan = None
        return (
            "Entendido, señor. No tocaré nada. El parte queda anotado "
            "por si decide más adelante."
        )

    return None
