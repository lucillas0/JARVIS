"""Freno HTTP: la API no se sirve mas rapido de lo normal.

python test_limite_http.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-rlh-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def main_() -> int:
    print("FRENO HTTP · las rafagas se paran con un 429 claro")
    import main as _main

    os.environ.pop("JARVIS_HTTP_RATELIMIT", None)
    comprobar(
        _main._limite_http_n() == 240,
        f"sin variable, el limite es 240/min (dio {_main._limite_http_n()})",
    )
    os.environ["JARVIS_HTTP_RATELIMIT"] = "3"
    try:
        comprobar(_main._limite_http_n() == 3, "la variable manda")
        _main._http_ventanas.clear()
        r = [_main._pasa_limite_http("9.9.9.9", 3) for _ in range(4)]
        comprobar(
            r[:3] == [True, True, True] and r[3] is False,
            "la 4ª peticion de la misma IP se frena",
        )
        comprobar(
            _main._pasa_limite_http("8.8.8.8", 3) is True,
            "el limite es POR IP, no global",
        )
    finally:
        os.environ.pop("JARVIS_HTTP_RATELIMIT", None)
        _main._http_ventanas.clear()

    os.environ["JARVIS_HTTP_RATELIMIT"] = "0"
    try:
        _main._http_ventanas.clear()
        r = [
            _main._pasa_limite_http("9.9.9.9", _main._limite_http_n())
            for _ in range(300)
        ]
        comprobar(all(r), "con 0 no hay freno (300 pasan)")
    finally:
        os.environ.pop("JARVIS_HTTP_RATELIMIT", None)
        _main._http_ventanas.clear()

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL FRENO HTTP FUNCIONA Y SE PUEDE QUITAR.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
