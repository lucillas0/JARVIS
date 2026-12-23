"""Instalar programas: que no se confunda y que no bloquee el chat.

    python test_instalar_verbos.py

QUE SE COMPRUEBA
----------------
1. Que "pon una alarma" NO es instalar un programa. Se confundia: el verbo
   "pon" se leia como "pon el programa X", y JARVIS se ponia a buscar en
   winget (medio segundo, en el hilo del chat) para instalar un reloj
   despertador que el senor no habia pedido.

2. Que "pon Spotify" SI es instalar (esta en el catalogo verificado), y que
   "instala VLC" tambien.

3. Que la busqueda en winget NO se hace en el hilo del chat. Va en un hilo
   aparte, y el señor recibe la respuesta al instante.

4. Que la busqueda en winget se cachea: no se pregunta lo mismo cada vez.
"""

from __future__ import annotations

import sys
import threading
import time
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
    print("INSTALAR · los verbos que significan dos cosas")

    import main

    from tools import install_tools

    # ------------------------------------------------------------------ #
    # 1. Los verbos
    # ------------------------------------------------------------------ #
    print()
    print("    · que verbos son ambiguos")
    for frase, ambigua in (
        ("pon una alarma", True),
        ("pon un temporizador", True),
        ("añade una nota", True),
        ("agrega el programa notepad", True),
        ("instala VLC", False),
        ("instálame el navegador", False),
        ("descarga e instala signal", False),
    ):
        m = main._INSTALL_AMBIGUO_RE.match(frase)
        comprobar(
            bool(m) == ambigua,
            f"«{frase}» -> ambiguo={bool(m)} (se esperaba {ambigua})",
        )

    # ------------------------------------------------------------------ #
    # 2. Que "pon una alarma" no instale nada
    # ------------------------------------------------------------------ #
    print()
    print("    · que 'pon una alarma' no instale nada")
    # Se engaña al catalogo para que "alarma" no este en el.
    falso = install_tools.CATALOGO.get("alarma")
    install_tools.CATALOGO.pop("alarma", None)
    try:
        r = main._instalar_rapido("alarma", ambiguo=True)
        comprobar(not r, f"no intenta instalar 'alarma' (devolvio {r!r})")

        # Pero si esta en el catalogo, si se instala.
        install_tools.CATALOGO["alarma"] = ("Alarma", "Fictional.Alarma")
        r2 = main._instalar_rapido("alarma", ambiguo=True)
        comprobar(
            bool(r2) and "instal" in r2.lower(),
            f"pero si esta en el catalogo, si se instala ({r2!r})",
        )
    finally:
        install_tools.CATALOGO.pop("alarma", None)
        if falso:
            install_tools.CATALOGO["alarma"] = falso

    # ------------------------------------------------------------------ #
    # 3. Que no se bloquee el chat
    # ------------------------------------------------------------------ #
    print()
    print("    · que la busqueda no bloquee el chat")
    # Se mide cuanto tarda el camino rapido con un nombre que NO esta en
    # el catalogo: tiene que salir de Immediate (el winget va en un hilo).
    nombre = "programa-que-no-existe-xyz"
    install_tools._CACHE_BUSQUEDA.clear()
    t0 = time.monotonic()
    r = main._instalar_rapido(nombre, ambiguo=False)
    dt = time.monotonic() - t0
    comprobar(dt < 0.3, f"responde en {dt * 1000:.0f} ms (sin esperar a winget)")
    comprobar(
        bool(r) and "buscando" in r.lower(), f"y dice que lo esta buscando ({r!r})"
    )

    # Y que la busqueda se haga DE VERDAD, pero en segundo plano. Se mira
    # la cache: si el hilo llego a preguntar a winget, hay una entrada.
    # (Contar los hilos era una carrera: en Docker el hilo terminaba
    # antes de mirarlos, porque winget no existe ahi y falla al instante.)
    for _ in range(60):
        claves = list(install_tools._CACHE_BUSQUEDA.keys())
        if claves:
            break
        time.sleep(0.1)
    claves = list(install_tools._CACHE_BUSQUEDA.keys())
    comprobar(
        bool(claves),
        "y la busqueda se ha hecho en segundo plano (hay entrada en "
        f"la cache: {claves})",
    )
    install_tools._CACHE_BUSQUEDA.clear()

    # ------------------------------------------------------------------ #
    # 4. La cache de winget
    # ------------------------------------------------------------------ #
    print()
    print("    · la busqueda en winget se cachea")
    # OJO: el paso anterior dejo un hilo buscando en winget. Si sigue vivo
    # cuando se cambia `_winget` por el de mentira, ese hilo cuenta como
    # una llamada mas y el test falla sin motivo (pasó en la batería de
    # Docker). Se espera a que se quieten.
    for _ in range(50):
        vivos = [
            t
            for t in threading.enumerate()
            if t.name == "buscar-instalable" and t.is_alive()
        ]
        if not vivos:
            break
        time.sleep(0.1)

    install_tools._CACHE_BUSQUEDA.clear()
    llamadas = []

    def _winget_falso(args, timeout):
        llamadas.append(args)
        return 0, "Name  Id  Version\nClock  9.2.1  clock\n"

    real = install_tools._winget
    install_tools._winget = _winget_falso
    try:
        uno = install_tools._buscar_en_winget("reloj")
        dos = install_tools._buscar_en_winget("reloj")
        comprobar(
            len(llamadas) == 1, f"pregunta a winget una vez, no dos ({len(llamadas)})"
        )
        comprobar(uno == dos, "y la segunda vez da lo mismo")
    finally:
        install_tools._winget = real
        install_tools._CACHE_BUSQUEDA.clear()

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("INSTALAR: LOS VERBOS CLAROS Y EL CHAT NO SE QUEDA PARADO.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
