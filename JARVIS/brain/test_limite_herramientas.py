"""Limite de llamadas por herramienta: el modelo no puede freir nada en bucle.

python test_limite_herramientas.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault(
    "JARVIS_DATA_DIR", __import__("tempfile").mkdtemp(prefix="jarvis-rl-")
)

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def _manager_limpio():
    from tool_manager import ToolManager

    tm = ToolManager.__new__(ToolManager)
    tm._ventanas = {}
    return tm


def probar_defecto_60():
    from tool_manager import _limite_herramientas

    os.environ.pop("JARVIS_TOOL_RATELIMIT", None)
    comprobar(
        _limite_herramientas() == 60,
        f"sin variable, el limite es 60/min (dio {_limite_herramientas()})",
    )


def probar_variable_manda():
    from tool_manager import _limite_herramientas

    os.environ["JARVIS_TOOL_RATELIMIT"] = "5"
    try:
        comprobar(
            _limite_herramientas() == 5, "la variable JARVIS_TOOL_RATELIMIT manda"
        )
    finally:
        os.environ.pop("JARVIS_TOOL_RATELIMIT", None)
    os.environ["JARVIS_TOOL_RATELIMIT"] = "basura"
    try:
        comprobar(
            _limite_herramientas() == 60, "un valor roto no rompe nada: vuelve a 60"
        )
    finally:
        os.environ.pop("JARVIS_TOOL_RATELIMIT", None)


def probar_ventana():
    os.environ["JARVIS_TOOL_RATELIMIT"] = "3"
    try:
        tm = _manager_limpio()
        r = [tm._pasa_limite("web_fetch") for _ in range(4)]
        comprobar(r[0] == "" and r[2] == "", "las 3 primeras pasan")
        comprobar(r[3] != "", f"la 4ª se frena: {r[3][:60]!r}")
        comprobar(
            tm._pasa_limite("otra_tool") == "",
            "el limite es POR herramienta, no global",
        )
    finally:
        os.environ.pop("JARVIS_TOOL_RATELIMIT", None)


def probar_cero_desactiva():
    os.environ["JARVIS_TOOL_RATELIMIT"] = "0"
    try:
        tm = _manager_limpio()
        r = [tm._pasa_limite("web_fetch") for _ in range(70)]
        comprobar(all(x == "" for x in r), "con 0 no hay limite")
    finally:
        os.environ.pop("JARVIS_TOOL_RATELIMIT", None)


def main_() -> int:
    print("LIMITE DE HERRAMIENTAS · el bucle del modelo tiene freno")
    probar_defecto_60()
    probar_variable_manda()
    probar_ventana()
    probar_cero_desactiva()
    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL LIMITE FUNCIONA Y SE PUEDE QUITAR.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
