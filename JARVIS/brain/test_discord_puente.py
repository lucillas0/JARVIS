"""Discord: que el puente de verdad funcione, no solo el parser.

    python test_discord_puente.py

QUE SE COMPRUEBA
----------------
1. Que los NUEVE comandos responden de verdad. Antes el test solo probaba
   tres ("!ayuda", "!inventado" y "!abrir" sin argumento) y los demas no
   se habian ejecutado nunca en ningun equipo.

2. Que el BOT responde a un mensaje. Se inyecta un `discord` de mentira
   (la libreria no siempre esta instalada) y se comprueba que el evento
   `on_message` esta registrado y que contesta. Ese camino no se habia
   probado nunca: sin `discord` instalado, el import reventaba antes de
   llegar al manejador.

3. Que un mensaje que NO es comando no se gasta como comando (no va al
   modelo por error).
"""

from __future__ import annotations

import os
import sys
import tempfile
import types
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-disc-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def main_() -> int:
    print("DISCORD · el puente de verdad, no solo el parser")

    from integrations.discord_bridge import _responde_comando as R

    # ------------------------------------------------------------------ #
    # 1. Los nueve comandos, de verdad
    # ------------------------------------------------------------------ #
    print()
    print("    · los nueve comandos responden")
    # Cada comando contesta ALGO, y el texto es el suyo. Antes solo se
    # probaban tres, y los otros seis no se habian ejecutado nunca.
    comandos = [
        ("!ayuda", ("ayuda", "ayud"), "la lista de comandos"),
        ("!estado", ("linea", "proveedor", "sistema"), "el estado"),
        ("!tareas", ("tarea", "mision", "ninguna tarea"), "las tareas"),
        ("!permisos", ("permiso", "decision", "esperando"), "los permisos pendientes"),
        ("!clima Madrid", ("tiempo", "clima", "saber"), "el tiempo"),
        ("!vbox", ("maquina", "virtual", "ninguna maquina"), "las maquinas virtuales"),
        ("!abrir", ("abro", "que abro"), "abrir algo (pide el nombre)"),
        ("!idea hacer una web", ("apuntado", "idea"), "encargar una idea"),
    ]
    for texto, admitidos, por_que in comandos:
        r = R(texto)
        ok = bool(r) and any(a in r.lower() for a in admitidos)
        # La lista de maquinas: lo que importa es que NO sea la respuesta
        # rota ("- ?: ?"), que es lo que salia por leer las claves
        # equivocadas ("name" y "state" en vez de "nombre" y "estado").
        if texto == "!vbox" and r:
            ok = ok or ("- ?: ?" not in r and r.strip() != "")
        comprobar(ok, f"«{texto}» responde ({por_que}): {str(r)[:70]!r}")

    # Y que la lista de maquinas no salga con interrogantes.
    r_vbox = R("!vbox")
    comprobar(
        "- ?: ?" not in r_vbox,
        f"la lista de maquinas no sale rota ({str(r_vbox)[:60]!r})",
    )

    # Y el noveno: el que no se reconoce.
    r = R("!inventado")
    comprobar("no conozco" in r.lower(), "un comando que no existe, lo dice")

    # ------------------------------------------------------------------ #
    # 2. El bot de verdad, con un discord de mentira
    # ------------------------------------------------------------------ #
    print()
    print("    · el bot responde a un mensaje")

    enviados = []
    eventos = {}

    class _Intents:
        def __init__(self):
            self.message_content = False
            self.dm_messages = False
            self.guild_messages = False
            self.members = False
            self.voice_states = False

        @staticmethod
        def default():
            return _Intents()

    class _Cliente:
        def __init__(self, intents=None):
            self.intents = intents
            self.guilds = []
            self.user = "JARVIS"

        def event(self, fn):
            eventos[fn.__name__] = fn
            return fn

        def run(self, *a, **k):  # pragma: no cover
            raise RuntimeError("no se conecta en la prueba")

    discord_falso = types.ModuleType("discord")
    discord_falso.Intents = _Intents
    discord_falso.Client = _Cliente

    class _Mensaje:
        def __init__(self, content):
            self.content = content
            self.author = "el señor"

        async def reply(self, texto):
            enviados.append(texto)

    import asyncio

    from integrations import discord_bridge as DB

    sys.modules["discord"] = discord_falso
    try:
        puente = DB.JarvisDiscordBridge(token="falso", owner_id=1)
        cliente = puente._make_client()
        comprobar(cliente is not None, "el cliente se construye")
        comprobar(
            "on_message" in eventos, "y el manejador de mensajes queda registrado"
        )
        comprobar("on_ready" in eventos, "y el de conexion")

        # Un comando: tiene que contestar.
        asyncio.run(eventos["on_message"](_Mensaje("!ayuda")))
        comprobar(
            bool(enviados) and "ayuda" in enviados[-1].lower(),
            f"el bot contesta a un comando: {str(enviados[-1])[:70]!r}",
        )

        # Una frase normal: NO se gasta como comando.
        enviados.clear()
        asyncio.run(eventos["on_message"](_Mensaje("hola, que tal")))
        comprobar(not enviados, "una frase normal no la contesta como comando")

        # Y un comando con prefijo configurable.
        enviados.clear()
        asyncio.run(eventos["on_message"](_Mensaje("!ayuda")))
        comprobar(len(enviados) == 1, "y un comando, una respuesta")
    finally:
        sys.modules.pop("discord", None)

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL PUENTE DE DISCORD FUNCIONA: LOS NUEVE COMANDOS Y EL BOT.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
