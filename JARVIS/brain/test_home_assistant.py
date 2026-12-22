"""Home Assistant: escenas y clima sin casa de verdad.

python test_home_assistant.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-ha-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def main_() -> int:
    print("HOME ASSISTANT · escenas y clima con la casa de mentira")
    from integrations import home_assistant as ha

    from tools import home_assistant_tools as hat

    llamadas = {}

    def _falso(domain, service, data=None):
        llamadas[(domain, service)] = data or {}
        return {"ok": True}

    _orig = ha.llamar_servicio
    ha.llamar_servicio = _falso
    try:
        r = hat._activar_escena_handler({"entity_id": "scene.cine"})
        comprobar(r.get("ok") is True, "activar escena devuelve ok")
        comprobar(
            llamadas.get(("scene", "turn_on"), {}).get("entity_id") == "scene.cine",
            "y llama a scene.turn_on con esa escena",
        )

        r = hat._activar_escena_handler({"entity_id": ""})
        comprobar("error" in r, "sin escena dice que falta, no revienta")

        r = hat._fijar_temperatura_handler(
            {"entity_id": "climate.salon", "temperatura": 21}
        )
        comprobar(
            r.get("ok") is True and r.get("temperatura") == 21.0,
            "fijar 21 grados devuelve ok",
        )
        comprobar(
            llamadas.get(("climate", "set_temperature"), {}).get("temperature") == 21,
            "y llama a climate.set_temperature",
        )

        r = hat._fijar_temperatura_handler(
            {"entity_id": "climate.salon", "temperatura": 99}
        )
        comprobar("error" in r, "99 grados se rechaza (rango 5-35)")

        r = hat._fijar_temperatura_handler({"entity_id": "climate.salon"})
        comprobar("error" in r, "sin temperatura dice que falta, no revienta")

        nombres = [t["name"] for t in hat.HA_TOOLS]
        comprobar(
            "ha_activar_escena" in nombres and "ha_fijar_temperatura" in nombres,
            f"las 2 herramientas estan registradas ({len(nombres)} en total)",
        )
    finally:
        ha.llamar_servicio = _orig

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("ESCENAS Y CLIMA RESPONDEN SIN CASA.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
