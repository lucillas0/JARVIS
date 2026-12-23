"""El estado de Mem0: que diga la verdad, en los dos sentidos.

    python test_mem0_honesto.py

QUE SE COMPRUEBA
----------------
1. Que `configurado()` no se llama a si mismo. Antes `configurado()` llama
   a `health()` y `health()` llamaba a `configurado()`: recursion infinita.
   O sea que la comprobacion que se suponia honesta NUNCA llego a preguntar
   al servidor. Y el atributo `_configurado_cache` estaba puesto por error
   en la clase de la EXCEPCION, no en la del cliente, asi que ademas
   reventaba con AttributeError antes de llegar a la recursion.

2. Que con un servidor de mentira que contesta, dice que esta vivo.

3. Que sin servidor, dice que no esta, SIN tirarlo.

4. Que el panel distingue las dos memorias: los recuerdos estructurados
   (que SIEMPRE funcionan, viven en SQLite) y Mem0 (que necesita un
   servicio aparte). Decir "la memoria no funciona" cuando lo que no esta
   es Mem0 seria mentir.
"""

from __future__ import annotations

import http.server
import os
import sys
import tempfile
import threading
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-mem0-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


class _Servidor(http.server.BaseHTTPRequestHandler):
    """Un servidor de mentira que contesta 200 a todo."""

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    def log_message(self, *a):
        pass


def main_() -> int:
    print("MEM0 HONESTO · el estado de la memoria es el que es")

    from memory import mem0_client

    # ------------------------------------------------------------------ #
    # 1. Sin recursion y con el atributo donde toca
    # ------------------------------------------------------------------ #
    print()
    print("    · la comprobacion existe y no se rompe")
    cliente = mem0_client.Mem0Cliente(url="http://127.0.0.1:1/mem0", timeout=1.0)
    comprobar(
        hasattr(cliente, "_configurado_cache"),
        "el cliente tiene la cache de la comprobacion",
    )
    comprobar(
        not hasattr(mem0_client.Mem0Respuesta, "_configurado_cache")
        or "_configurado_cache" in vars(mem0_client.Mem0Respuesta.__init__.__code__),
        "y la excepcion ya no la lleva por error",
    )

    try:
        vivo = cliente.configurado()
        comprobar(vivo is False, "sin servidor dice que no esta vivo")
    except RecursionError:
        comprobar(
            False,
            "sin servidor dice que no esta vivo (pero revento con recursion infinita)",
        )
    except Exception as exc:
        comprobar(False, f"sin servidor dice que no esta vivo (pero: {exc})")

    # Y que se pueda llamar varias veces seguidas (la cache).
    for _ in range(3):
        try:
            cliente.configurado()
        except Exception as exc:
            comprobar(False, f"se puede llamar repetidas veces (pero: {exc})")
            break
    else:
        comprobar(True, "se puede llamar repetidas veces")

    # ------------------------------------------------------------------ #
    # 2. Con un servidor de verdad, dice que esta vivo
    # ------------------------------------------------------------------ #
    print()
    print("    · con un servidor que contesta, dice que esta vivo")
    servidor = http.server.HTTPServer(("127.0.0.1", 0), _Servidor)
    puerto = servidor.server_address[1]
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    try:
        vivo = mem0_client.Mem0Cliente(url=f"http://127.0.0.1:{puerto}/", timeout=3.0)
        try:
            comprobar(
                vivo.configurado() is True,
                "dice que Mem0 esta vivo cuando el servidor contesta",
            )
        except Exception as exc:
            comprobar(False, f"dice que Mem0 esta vivo (pero: {exc})")
    finally:
        servidor.shutdown()

    # ------------------------------------------------------------------ #
    # 3. El resumen dice la verdad sobre las dos memorias
    # ------------------------------------------------------------------ #
    print()
    print("    · el resumen distingue las dos memorias")
    from memory import recuerdos as rec

    resumen = rec.resumen()
    comprobar("mem0" in resumen, "el resumen dice como esta Mem0")
    estado = resumen.get("mem0", {})
    comprobar(estado.get("disponible") is False, "y aqui, sin servicio, dice que no")
    comprobar(
        "recuerdos" in str(estado.get("detalle", "")).lower(),
        "y dice que los recuerdos estructurados siguen guardandose",
    )
    comprobar(
        isinstance(resumen.get("total"), int),
        f"y dice cuantos recuerdos hay ({resumen.get('total')})",
    )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL ESTADO DE MEM0 ES EL DE VERDAD, EN LOS DOS SENTIDOS.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
