"""Los comandos de texto de JARVIS en Discord.

No necesitan la libreria de Discord: el parser es una funcion pura, asi que
se puede comprobar en cualquier equipo, tenga o no tenga `discord` instalado
(que en el contenedor no esta).

    python test_comandos_discord.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-cmd-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def main_() -> int:
    print("COMANDOS DE DISCORD · se reconocen y responden")

    from integrations import comandos as C

    # --- 1. Que se distinga un comando de una pregunta -----------------
    comprobar(C.es_comando("!ayuda"), "«!ayuda» es un comando")
    comprobar(not C.es_comando("hola que tal"), "una frase normal no lo es")
    comprobar(not C.es_comando(""), "un mensaje vacio no lo es")
    comprobar(not C.es_comando("!"), "un prefijo solo, tampoco")
    comprobar(C.es_comando("!clima Madrid"), "un comando con argumentos, si")

    # --- 2. Que se interprete bien -------------------------------------
    comprobar(C.interpretar("!ayuda") == ("ayuda", ""), "«!ayuda» -> ayuda")
    comprobar(
        C.interpretar("!clima Madrid") == ("clima", "Madrid"),
        "«!clima Madrid» -> clima, Madrid",
    )
    comprobar(C.interpretar("!CLIMA") == ("clima", ""), "el nombre va en minusculas")
    comprobar(
        C.interpretar("!abrir el navegador") == ("abrir", "el navegador"),
        "el resto es el argumento",
    )

    # --- 3. Y que el puente responda de verdad -------------------------
    from integrations.discord_bridge import _responde_comando as R

    r = R("!ayuda")
    comprobar(
        bool(r) and "ayuda" in r.lower(), "«!ayuda» devuelve la lista de comandos"
    )

    r = R("!inventado")
    comprobar("no conozco" in r.lower(), "un comando que no existe, lo dice")

    r = R("hola, que tal")
    comprobar(r == "", "una frase normal NO se gasta como comando (no va al modelo)")

    # --- 4. Y que un comando que falle, lo diga -------------------------
    r = R("!abrir")  # sin argumento
    comprobar(
        bool(r) and ("que abro" in r.lower() or "qué abro" in r.lower()),
        f"«!abrir» sin argumento pide el nombre: {r[:60]!r}",
    )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LOS COMANDOS DE DISCORD FUNCIONAN.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
