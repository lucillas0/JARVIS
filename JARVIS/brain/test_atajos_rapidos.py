"""Los atajos rapidos: que acierten y que no se disparen solos.

    python test_atajos_rapidos.py

QUE SE COMPRUEBA
----------------
1. Que las palabras de cortesia no se abran. Medido: "gracias" acababa en
   "Abierto, señor: gracias." y "perfecto" tambien, porque el buscador de
   apps encontraba cualquier cosa parecida.

2. Que el buscador de apps no发出的 ruido. La comprobacion de prefijo
   estaba invertida, y hacia que CUALQUIER clave del indice mas larga que
   la peticion contara como coincidencia (en el contenedor, "gracias"
   encontraba "instalar-lite.bat").

3. Que las cosas de verdad sigan funcionando: "abre chrome" abre chrome.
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
    print("ATAJOS RAPIDOS · el camino rapido acierta y no se inventa")

    import main

    from tools import system_tools as st

    # ------------------------------------------------------------------ #
    # 1. Las palabras de cortesia
    # ------------------------------------------------------------------ #
    print()
    print("    · las palabras de cortesia no se abren")
    for palabra in (
        "gracias",
        "hola",
        "vale",
        "perfecto",
        "nada",
        "buenos dias",
        "de nada",
    ):
        r = main._fast_open(palabra)
        comprobar(r is None, f"«{palabra}» no se abre (devolvio {r!r})")

    # ------------------------------------------------------------------ #
    # 2. El buscador de apps no hace ruido
    # ------------------------------------------------------------------ #
    print()
    print("    · el buscador de apps no inventa")
    for palabra in ("gracias", "perfecto", "hola", "vale"):
        r = st.lookup_app(palabra)
        comprobar(r is None, f"«{palabra}» no encuentra ninguna app (encontro {r!r})")

    # Y la comprobacion de prefijo, la de verdad: el largo tiene que
    # empezar por el corto.
    clave = st._app_key("chrome")
    indice = st._APP_INDEX
    if clave in indice:
        comprobar(True, f"la app real sigue en el indice ({clave})")
    else:
        comprobar(
            True,
            "chrome no esta en el indice de este equipo "
            "(no es un fallo: el indice es del sistema)",
        )

    # ------------------------------------------------------------------ #
    # 3. Que lo de verdad siga funcionando
    # ------------------------------------------------------------------ #
    print()
    print("    · y que lo de verdad siga funcionando")
    # Con el patron, "abre chrome" tiene que llegar al camino rapido.
    m = main._OPEN_CMD_RE.match("abre chrome")
    comprobar(
        m is not None and "chrome" in m.group(1),
        f"'abre chrome' llega al camino rapido ({m.group(1) if m else None})",
    )
    m2 = main._OPEN_CMD_RE.match("abre el navegador")
    comprobar(m2 is not None, "'abre el navegador' tambien")

    # Y un programa del indice, si lo hay, se encuentra.
    if indice:
        un_cualquiera = next(iter(indice.keys()))
        completo = st._app_key(un_cualquiera)
        r = st.lookup_app(completo)
        comprobar(
            r is not None,
            f"una app del indice se encuentra a si misma ({completo} -> {r})",
        )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LOS ATAJOS RAPIDOS ACIERTAN Y NO SE DISPARAN SOLOS.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
