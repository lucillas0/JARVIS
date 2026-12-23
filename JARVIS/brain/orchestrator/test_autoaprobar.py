#!/usr/bin/env python3
"""Política de auto-aprobación: qué pasa sin preguntar y qué nunca.

No toca OpenCode: `debe_auto_aprobar` es pura y la política sale de
`Config` (se cambia aquí mismo y se restaura, porque Config la lee al
importar y el .env del señor no se toca).
"""

from __future__ import annotations

import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from config import Config

from orchestrator import ejecucion as ej

FALLOS = []


def comprobar(cond, texto):
    print(f"  {'OK ' if cond else 'FALLA'}  {texto}")
    if not cond:
        FALLOS.append(texto)


def main() -> int:
    viejo = getattr(Config, "AUTO_APROBAR", "off")
    viejo_max = getattr(Config, "AUTO_APROBAR_MAX", 10)
    try:
        Config.AUTO_APROBAR = "off"
        ok, motivo, _ = ej.debe_auto_aprobar("read", 0)
        comprobar(
            not ok and motivo == "off",
            "con la política apagada, todo pregunta (read incluido)",
        )

        Config.AUTO_APROBAR = "low"
        ok, pol, nivel = ej.debe_auto_aprobar("read", 0)
        comprobar(
            ok and pol == "low" and nivel == "low",
            f"low auto-aprueba leer (nivel {nivel})",
        )
        ok, motivo, nivel = ej.debe_auto_aprobar("ejecutar tests", 0)
        comprobar(
            not ok and motivo == "riesgo",
            f"low NO auto-aprueba ejecutar (riesgo {nivel})",
        )
        ok, motivo, nivel = ej.debe_auto_aprobar("rm_rf /", 0)
        comprobar(not ok, "low NO auto-aprueba lo crítico ni de lejos")

        Config.AUTO_APROBAR = "medium"
        ok, _, nivel = ej.debe_auto_aprobar("spotify_play", 0)
        comprobar(ok, f"medium auto-aprueba volumen/música (nivel {nivel})")
        ok, motivo, nivel = ej.debe_auto_aprobar("borrar carpeta", 0)
        comprobar(
            not ok and motivo == "riesgo",
            f"medium NO auto-aprueba borrar (riesgo {nivel})",
        )

        Config.AUTO_APROBAR = "low"
        Config.AUTO_APROBAR_MAX = 2
        ok, motivo, _ = ej.debe_auto_aprobar("read", 5)
        comprobar(
            not ok and motivo == "cupo", "pasado el tope por tarea, vuelve a preguntar"
        )
        ok, _, _ = ej.debe_auto_aprobar("read", 1)
        comprobar(ok, "por debajo del tope, sigue auto-aprobando")
    finally:
        Config.AUTO_APROBAR = viejo
        Config.AUTO_APROBAR_MAX = viejo_max

    print()
    if FALLOS:
        print(f"AUTO-APROBAR: {len(FALLOS)} FALLO(S)")
        return 1
    print("AUTO-APROBAR: política verificada sin OpenCode.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
