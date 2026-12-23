"""El barrido: lo que el agente toque del codigo de JARVIS, vuelve.

    python test_barrido.py

QUE SE COMPRUEBA
----------------
1. Que se hace una foto de los ficheros de codigo de JARVIS.
2. Que si el agente cambia uno, se restaura tal cual estaba.
3. Que si el agente borra uno, se vuelve a poner.
4. Que los ficheros que NO ha tocado no se tocan (no se restauran por
   polvoreo: si se restauran todos, se pierde el trabajo del agente).
"""

from __future__ import annotations

import sys
import tempfile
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
    print("BARRIDO · el codigo de JARVIS vuelve a su sitio")

    from tools import opencode_tools as OT

    # ------------------------------------------------------------------ #
    # 1. Que hay una foto
    # ------------------------------------------------------------------ #
    print()
    print("    · se hace una foto del codigo")
    ficheros = OT._ficheros_a_proteger()
    comprobar(len(ficheros) > 50, f"se protected {len(ficheros)} ficheros de codigo")
    comprobar(
        any(f.name == "main.py" for f in ficheros), "incluido el main.py del cerebro"
    )
    comprobar(
        not any("__pycache__" in str(f) for f in ficheros), "y no los __pycache__"
    )

    # ------------------------------------------------------------------ #
    # 2. Y que restaura lo que cambia
    # ------------------------------------------------------------------ #
    print()
    print("    · y se restaura lo que cambia")
    # Se prueba con un arbol de mentira, para no tocar el codigo de verdad.
    temporal = Path(tempfile.mkdtemp(prefix="barrido-"))
    (temporal / "a.py").write_text("original\n", encoding="utf-8")
    (temporal / "b.py").write_text("otro\n", encoding="utf-8")

    import hashlib
    import shutil

    foto = {}
    for p in (temporal / "a.py", temporal / "b.py"):
        copia = temporal / ("copia-" + p.name)
        shutil.copy2(p, copia)
        foto[str(p)] = (copia, hashlib.sha1(p.read_bytes()).hexdigest())

    # El agente cambia uno y borra otro.
    (temporal / "a.py").write_text("el agente cambio esto\n", encoding="utf-8")
    (temporal / "b.py").unlink()

    tocados = OT._restaura_arbol(foto)
    comprobar(len(tocados) == 2, f"se detectan los dos cambios ({len(tocados)})")
    comprobar(
        (temporal / "a.py").read_text(encoding="utf-8") == "original\n",
        "y el modificado vuelve a estar como estaba",
    )
    comprobar((temporal / "b.py").is_file(), "y el borrado vuelve a estar")
    comprobar(
        (temporal / "b.py").read_text(encoding="utf-8") == "otro\n", "con su contenido"
    )

    # ------------------------------------------------------------------ #
    # 3. Y que no toca lo que el agente no ha tocado
    # ------------------------------------------------------------------ #
    print()
    print("    · y no toca lo demas")
    temporal2 = Path(tempfile.mkdtemp(prefix="barrido2-"))
    (temporal2 / "c.py").write_text("intacto\n", encoding="utf-8")
    copia = temporal2 / "copia-c.py"
    shutil.copy2(temporal2 / "c.py", copia)
    foto2 = {
        str(temporal2 / "c.py"): (
            copia,
            hashlib.sha1((temporal2 / "c.py").read_bytes()).hexdigest(),
        )
    }
    tocados2 = OT._restaura_arbol(foto2)
    comprobar(not tocados2, f"no se restaura lo que no ha cambiado ({tocados2})")
    comprobar(
        (temporal2 / "c.py").read_text(encoding="utf-8") == "intacto\n",
        "y el fichero se queda como estaba",
    )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL CODIGO DE JARVIS VUELVE A SU SITIO.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
