"""Controles del PC sin modelo: música, volumen y búsqueda en Google.

El clasificador (intentos.py) ya marcaba «pausa» o «sube el volumen» como
acciones locales, pero nadie las ejecutaba: acababan en el modelo, con hasta
20 s de espera. Aquí se ejecutan al instante.

Solo casan frases cortas y COMPLETAS (fullmatch). Cualquier otra cosa devuelve
None y sigue su camino, así no se secuestra la conversación ni «pon Spotify»
(que es instalar).
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
import webbrowser
from urllib.parse import quote

log = logging.getLogger("brain.chat_handlers.control_pc")

# Teclas multimedia de Windows (VK_*).
_TECLA = {"play": 0xB3, "sig": 0xB0, "ant": 0xB1, "mute": 0xAD, "baja": 0xAE, "sube": 0xAF}
# Método de integrations/spotify.py para cada acción.
_API = {"play": "play", "pausa": "pause", "sig": "next_track", "ant": "previous_track"}
_COSA = r"(?:la |el |un poco la |un poco el )?(?:musica|cancion|tema|pista|reproduccion|video)"


def _norm(texto: str) -> str:
    t = unicodedata.normalize("NFKD", (texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[¿?¡!.,;:]", " ", t)
    t = re.sub(r"\b(?:jarvis|por favor|porfa|oye|venga|ahora)\b", " ", t)
    return " ".join(t.split())


def _medio(accion: str) -> None:
    """API de Spotify si está configurada (exacta); si no, la tecla multimedia,
    que vale para cualquier reproductor.

    shortcut: sin API, «pausa» y «reanuda» son la misma tecla (alterna), así
    que pausar algo ya pausado lo reanuda. Configurar la API de Spotify lo evita.
    """
    try:
        from integrations import spotify

        if spotify.available():
            getattr(spotify, _API[accion])()
            return
    except Exception as e:
        log.debug("spotify api %s: %s", accion, e)
    from tools.system_tools import _send_media_key

    _send_media_key(_TECLA["play" if accion == "pausa" else accion])


def _teclas(tecla: str, veces: int = 1) -> None:
    from tools.system_tools import _send_media_key

    for _ in range(veces):
        _send_media_key(_TECLA[tecla])


def _musica(consulta: str) -> str:
    """«pon música» / «pon música de X» / «pon la canción X»."""
    try:
        from integrations import spotify

        if spotify.available():
            if not consulta:
                spotify.play()
                return "Música en marcha, señor."
            hit = spotify.search_tracks(consulta, limit=1)
            if hit:
                spotify.play_track(hit[0]["uri"])
                return f"Sonando {hit[0].get('title', consulta)}, señor."
    except Exception as e:
        log.debug("spotify musica: %s", e)
    if not consulta:
        from tools.system_tools import spotify_play_handler

        spotify_play_handler({})
        return "Música en marcha, señor."
    # Sin API no se puede dar al play desde fuera: se abre la búsqueda.
    try:
        os.startfile("spotify:search:" + quote(consulta))
    except (OSError, AttributeError):
        webbrowser.open("https://open.spotify.com/search/" + quote(consulta))
    return f"Abierta la búsqueda de «{consulta}» en Spotify, señor. Pulse play."


def _google(consulta: str) -> str:
    webbrowser.open("https://www.google.com/search?q=" + quote(consulta))
    return f"Buscando «{consulta}» en Google, señor."


def _volumen(m: re.Match) -> str:
    from tools.system_tools import volume_set_handler

    nivel = max(0, min(100, int(m.group(1))))
    volume_set_handler({"level": nivel})
    return f"Volumen al {nivel} por ciento, señor."


def _accion_medio(accion: str, respuesta: str):
    return lambda m: (_medio(accion), respuesta)[1]


def _accion_teclas(tecla: str, veces: int, respuesta: str):
    return lambda m: (_teclas(tecla, veces), respuesta)[1]


# Cada regla: patrón completo -> función(match) que devuelve la respuesta.
_REGLAS = [
    (re.compile(rf"(?:pausa|pausar|pause)(?: {_COSA})?|(?:para|deten|quita|apaga) {_COSA}"),
     _accion_medio("pausa", "Pausado, señor.")),
    (re.compile(rf"(?:reanuda|reanudar|play|dale al play)(?: {_COSA})?|(?:sigue|continua) {_COSA}"),
     _accion_medio("play", "Reanudado, señor.")),
    (re.compile(rf"(?:siguiente|proxima|next)(?: {_COSA})?|(?:salta|pasa|cambia)(?: a| de)? {_COSA}|{_COSA} siguiente"),
     _accion_medio("sig", "Siguiente, señor.")),
    (re.compile(rf"(?:anterior|previous)(?: {_COSA})?|{_COSA} anterior|(?:vuelve|retrocede)(?: a)? {_COSA}(?: anterior)?"),
     _accion_medio("ant", "Anterior, señor.")),
    (re.compile(r"(?:sube|subir|aumenta|aumentar)(?: un poco)?(?: el)? (?:volumen|sonido)|mas volumen"),
     _accion_teclas("sube", 5, "Volumen arriba, señor.")),
    (re.compile(r"(?:baja|bajar|reduce|reducir)(?: un poco)?(?: el)? (?:volumen|sonido)|menos volumen"),
     _accion_teclas("baja", 5, "Volumen abajo, señor.")),
    (re.compile(r"silencia(?:r)?(?: el (?:sonido|volumen|audio))?|mute|(?:quita|apaga) el sonido"),
     _accion_teclas("mute", 1, "Sonido silenciado, señor.")),
    (re.compile(r"(?:(?:pon|ponme|sube|baja|ajusta)(?: el)? )?volumen(?: (?:a|al|en))? (\d{1,3})(?: ?%| por ciento)?"),
     _volumen),
    (re.compile(r"(?:pon|ponme|pone|reproduce|reproduceme|toca)(?: algo de)? (?:la )?(?:cancion|tema) (.{2,60})"),
     lambda m: _musica(m.group(1))),
    (re.compile(r"(?:pon|ponme|pone)(?: algo de)? musica(?: de (.{2,60}))?"),
     lambda m: _musica(m.group(1) or "")),
    (re.compile(r"(?:busca|buscame) (.{2,80}?) en google|busca en google (.{2,80})|googlea (.{2,80})"),
     lambda m: _google(next(g for g in m.groups() if g))),
]


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve la respuesta si es un control del PC, o None."""
    t = _norm(cleaned)
    if not t or len(t) > 90:
        return None
    for patron, accion in _REGLAS:
        m = patron.fullmatch(t)
        if m:
            try:
                return accion(m)
            except Exception as e:
                return f"No pude hacerlo desde aquí, señor: {e}"
    return None
