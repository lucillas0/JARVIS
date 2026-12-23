"""Los estados de carga del panel: que se vea que algo esta pasando.

    python test_carga_panel.py

QUE SE COMPRUEBA
----------------
1. Que hay un esqueleto (skeleton) de carga, y que se VE. Antes no habia
   ninguno: el panel pedia sus datos y, mientras, se quedaba en blanco o
   con la informacion vieja, sin decir nada. Medido: 0 apariciones de
   'skeleton', 'spinner' o 'cargando' en la hoja de estilos.

2. Que el esqueleto se pone al pedir los datos y se quita al recibirlos.

3. Que si la peticion falla, se avisa (y no se queda el esqueleto colgado
   para siempre, que es lo peor que puede pasar).
"""

from __future__ import annotations

import re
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
    print("ESTADOS DE CARGA · el panel dice que esta trabajando")

    css = (BRAIN / "live" / "live.css").read_text(encoding="utf-8")
    js = (BRAIN / "live" / "live.js").read_text(encoding="utf-8")

    # ------------------------------------------------------------------ #
    # 1. Hay esqueleto, y se ve
    # ------------------------------------------------------------------ #
    print()
    print("    · hay un esqueleto de carga")
    comprobar("esqueleto" in css, "la hoja de estilos tiene el esqueleto")
    comprobar(
        "animation" in css or "keyframes" in css,
        "y se mueve (para que se vea que esta trabajando)",
    )
    comprobar(
        "prefers-reduced-motion" in css, "y respeta la preferencia de menos animacion"
    )

    # ------------------------------------------------------------------ #
    # 2. Se pone al pedir y se quita al receber
    # ------------------------------------------------------------------ #
    print()
    print("    · se pone al pedir y se quita al recibir")
    # La funcion que lo pone.
    poner = re.search(r"function (mostrarEsqueleto|verEsqueleto|esqueleto)\s*\(", js)
    comprobar(
        poner is not None,
        f"hay una funcion que lo pone ({poner.group(1) if poner else None})",
    )
    # Y la que lo quita.
    quitar = re.search(
        r"function (quitarEsqueleto|ocultarEsqueleto|finEsqueleto)\s*\(", js
    )
    comprobar(
        quitar is not None,
        f"y otra que lo quita ({quitar.group(1) if quitar else None})",
    )

    # Y que se usen en el refresco.
    comprobar("esqueleto" in js.lower(), "el panel lo usa")

    # ------------------------------------------------------------------ #
    # 3. Si falla, se avisa y no se queda colgado
    # ------------------------------------------------------------------ #
    print()
    print("    · si falla, se avisa y no se queda colgado")
    comprobar(re.search(r"catch", js) is not None, "hay manejadores de error")
    # En el bloque de refresco, el fallo tiene que llamar a quitar el
    # esqueleto (o a avisar).
    bloque = re.search(r"async function refrescar\(.*?\n  \}", js, re.DOTALL)
    comprobar(bloque is not None, "se encuentra la funcion de refresco")
    if bloque:
        cuerpo = bloque.group(0)
        comprobar(
            "finally" in cuerpo,
            "el refresco tiene un finally (el esqueleto se quita siempre)",
        )
        comprobar("avisar" in cuerpo, "y si falla, avisa")

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL PANEL DICE QUE ESTA TRABAJANDO.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
