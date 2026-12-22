"""Los controles del PC responden al instante y no secuestran la conversación.

    python test_control_pc.py

Las teclas, el navegador y Spotify se simulan: la prueba no toca el equipo.
"""

from __future__ import annotations

import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def main_() -> int:
    print("CONTROLES DEL PC · rapidos y sin inventar")

    from chat_handlers import control_pc
    from integrations import spotify
    from tools import system_tools as st

    teclas: list = []
    urls: list = []
    volumenes: list = []
    st._send_media_key = lambda vk: teclas.append(vk)
    st.volume_set_handler = lambda p: volumenes.append(p["level"])
    spotify.available = lambda: False
    control_pc.webbrowser.open = lambda u: urls.append(u)
    control_pc.os.startfile = lambda u: urls.append(u)

    def decir(frase):
        teclas.clear()
        urls.clear()
        volumenes.clear()
        return control_pc.handle(frase, None, None)

    print()
    print("    · lo que se ejecuta al instante")
    comprobar(decir("pausa") and teclas == [0xB3], "«pausa» manda play/pausa")
    comprobar(decir("Jarvis, reanuda la música, por favor") and teclas == [0xB3], "«reanuda la música» también")
    comprobar(decir("siguiente canción") and teclas == [0xB0], "«siguiente canción» salta")
    comprobar(decir("canción anterior") and teclas == [0xB1], "«canción anterior» vuelve")
    comprobar(decir("sube el volumen") and teclas == [0xAF] * 5, "«sube el volumen» pulsa 5 veces")
    comprobar(decir("baja el volumen") and teclas == [0xAE] * 5, "«baja el volumen» pulsa 5 veces")
    comprobar(decir("silencia") and teclas == [0xAD], "«silencia» pulsa mute")
    comprobar(decir("volumen al 40%") and volumenes == [40], "«volumen al 40%» fija 40")
    comprobar(decir("pon el volumen a 250") and volumenes == [100], "y nunca pasa de 100")
    decir("busca gatos graciosos en google")
    comprobar(urls and "google.com/search?q=gatos%20graciosos" in urls[0], "«busca X en google» abre Google")
    decir("pon la canción Thriller")
    comprobar(urls and "spotify:search:thriller" in urls[0], "«pon la canción X» abre la búsqueda sin API")

    print()
    print("    · lo que NO se toca")
    for frase in (
        "gracias",
        "pon spotify",
        "pon una alarma",
        "qué volumen tiene mi altavoz",
        "pausa la visión",
        "busca información sobre redes en internet",
        "explícame cómo funciona el volumen del kernel",
    ):
        comprobar(decir(frase) is None, f"«{frase}» sigue su camino")
    comprobar(not teclas and not urls and not volumenes, "y no pulsó nada")

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LOS CONTROLES DEL PC FUNCIONAN Y NO SE DISPARAN SOLOS.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
