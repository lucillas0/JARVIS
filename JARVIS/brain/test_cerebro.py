"""El cerebro: herramientas justas en el prompt, leer/escribir/ejecutar de verdad,
y el modelo viendo el resultado (y el error) de lo que hace."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile

_DATOS = tempfile.mkdtemp(prefix="jarvis_cerebro_")
os.environ["JARVIS_DATA_DIR"] = _DATOS
os.environ["JARVIS_RAICES"] = _DATOS + ",/no/existe"

import main  # noqa: E402
from risk_engine import RiskEngine  # noqa: E402
from tool_manager import _MAX_DESCRITAS, ToolManager  # noqa: E402
from tools import system_tools as st  # noqa: E402

FALLOS = []


def comprobar(ok: bool, que: str) -> None:
    print(("  OK    " if ok else "  FALLO ") + que)
    if not ok:
        FALLOS.append(que)


def main_() -> None:
    tm = ToolManager(RiskEngine(lambda e: None))
    base = len(tm.describe_for_prompt("hola").split("[riesgo:")) - 1
    n = len(tm.describe_for_prompt("explícame qué es una VPN y para qué sirve").split("[riesgo:")) - 1
    comprobar(n <= base + _MAX_DESCRITAS, f"una pregunta corriente no mete medio catálogo ({n}, base {base})")

    ruta = os.path.join(_DATOS, "nota.txt")
    st._write_file({"path": ruta, "content": "uno"})
    r = st._write_file({"path": ruta, "content": "dos"})
    comprobar(st._read_file({"path": ruta})["content"] == "dos", "escribe y lee")
    comprobar(bool(r["copia"]) and os.path.exists(r["copia"]), "al sobrescribir deja copia")
    for mala in (os.path.join(_DATOS, "keys.env"), os.path.join(_DATOS, "..", "fuera.txt")):
        try:
            st._write_file({"path": mala, "content": "x"})
            comprobar(False, f"no debería escribir {mala}")
        except PermissionError:
            comprobar(True, f"rechaza {os.path.basename(mala)}")
    os.environ["PRUEBA_API_KEY"] = "secreto-123"
    salida = asyncio.run(st._run_command_en_hilo({"command": "echo hola; echo $env:PRUEBA_API_KEY$PRUEBA_API_KEY"}))["salida"]
    comprobar("hola" in salida and "secreto-123" not in salida, "ejecuta sin heredar las claves")
    comprobar(tm._registry["run_command"]["requires_confirmation"], "run_command pide confirmación")
    comprobar(tm._registry["write_file"]["requires_confirmation"], "write_file pide confirmación")

    vistos, respuestas = [], [
        json.dumps({"reply": "", "tool": "list_dir", "parameters": {"path": "."}}),
        "He encontrado el fichero, señor.",
    ]

    class _Router:
        def respond(self, messages, **kw):
            vistos.append(messages[-1]["content"])
            return {"reply": respuestas.pop(0), "provider": "prueba"}

    resultados = [{"status": "failed", "message": "no existe tal cosa"},
                  {"status": "success", "result": {"items": ["nota.txt"]}}]
    main.brain.router, main.brain.tools = _Router(), tm
    main._run_tool_sync = lambda name, params: resultados.pop(0)
    final = main._run_tool_loop([], {"tool": "memory_search", "parameters": {}, "reply": ""})
    comprobar("no existe tal cosa" in vistos[0], "el modelo ve el error y puede probar otra cosa")
    comprobar("nota.txt" in vistos[1], "el modelo ve el resultado")
    comprobar(final == "He encontrado el fichero, señor.", f"y contesta con él: {final!r}")

    for n in ("opencode_task_status", "opencode_task_list", "opencode_ask", "opencode_jobs"):
        comprobar(not tm._registry[n]["requires_confirmation"], f"mirar no pide permiso: {n}")
    for n in ("opencode_task_create", "opencode_fix", "opencode_build"):
        comprobar(tm._registry[n]["requires_confirmation"], f"cambiar sí lo pide: {n}")

    # Programar va por Claude Code, y con lo justo en cada caso.
    from orchestrator import claude_code
    from orchestrator.adapter import OpenCodeAdapter
    from tools import opencode_tools as oc

    pedidos = []

    def _falso(workdir, prompt, **kw):
        pedidos.append(kw.get("herramientas"))
        return {"ok": True, "error": "", "reply": "respuesta de claude"}

    claude_code.ejecutar_claude = _falso
    OpenCodeAdapter._usa_claude = staticmethod(lambda: True)
    comprobar(oc.opencode_ask("qué hace x") == "respuesta de claude", "consultar código va a Claude Code")
    comprobar(pedidos[-1] == ["Read", "Glob", "Grep"], "y solo puede leer")
    oc.opencode_fix("arregla y", workdir=tempfile.mkdtemp())
    comprobar(len(pedidos) == 2 and "Bash" not in pedidos[-1], "reparar va a Claude Code, sin terminal")
    main._encargar_al_taller = lambda idea, proy: f"encargado {proy}"
    r = oc.opencode_build_handler({"objetivo": "una web", "proyecto": "web"})
    comprobar(r["mensaje"] == "encargado web", "construir va al taller de Live")


if __name__ == "__main__":
    main_()
    print(f"\n{len(FALLOS)} fallo(s)")
    sys.stdout.flush()
    os._exit(1 if FALLOS else 0)
