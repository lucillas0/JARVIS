"""Comprueba que TODOS los modulos de JARVIS importan.

Sirve para lo que me paso: un fichero puede compilar perfectamente y estar
ROTO, porque le falte una clase. Compilar no es lo mismo que funcionar.

    python test_imports.py
"""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-imp-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


MODULOS = [
    "main",
    "config",
    "auth",
    "authz",
    "risk_engine",
    "decision_engine",
    "context_engine",
    "model_router",
    "tool_manager",
    "agent_manager",
    "resource_manager",
    "verificacion",
    "file_reader",
    "file_analysis",
    "webboard_backend",
    "live_dashboard",
    "entorno_opencode",
    "utilidades_red",
    "utilidades_fichero",
    "setup_keys",
    "opencode_cli",
    "shell_guard",
    "datos_herramienta",
    # OJO: la lista esta COMPLETA a proposito. Antes faltaban 16
    # modulos, y entre ellos `tools.github_tools`, que es justo el que el
    # agente de codigo rompio en una prueba (cambio un dict por una lista
    # y dejo el fichero con un error de sintaxis). Compilar no es
    # funcionar, y aqui se comprueba que todo importa.
    "chat",
    "routes_camara",
    "routes_wa",
    "routes_voz",
    "paginas",
    "ai_gateway.doble_groq",
    "ai_gateway.providers.groq",
    "ai_gateway.routes",
    "carpeta_proyectos",
    "command.ai",
    "integrations.comandos",
    "intentos",
    "login_page",
    "orchestrator.ejecucion",
    "orchestrator.proyectos",
    "scripts.make_assets",
    "tools.campus_tools",
    "tools.git_tools",
    "tools.raspberry_tools",
    "tools.translate_tools",
    "vision.capture",
    "ai_gateway.gateway",
    "ai_gateway.registry",
    "ai_gateway.health",
    "ai_gateway.errors",
    "ai_gateway.stats",
    "command.routes",
    "command.centers",
    "command.services",
    "command.runner",
    "command.activity",
    "command.store",
    "command.notify",
    "command.briefing",
    "orchestrator.manager",
    "orchestrator.planner",
    "orchestrator.service",
    "orchestrator.adapter",
    "orchestrator.client",
    "orchestrator.inbox",
    "orchestrator.routes",
    "orchestrator.store",
    "memory.manager",
    "memory.recuerdos",
    "memory.semantic",
    "memory.mem0_client",
    "memory.sqlite_store",
    "memory.selfheal",
    "memory.filetree",
    "memory.profile",
    "memory.projects",
    "memory.protocols",
    "tools.system_tools",
    "tools.opencode_tools",
    "tools.web_tools",
    "tools.auto_tools",
    "tools.code_tools",
    "tools.custom_tools",
    "tools.virtualbox_tools",
    "tools.dev_task_tools",
    "tools.github_tools",
    "tools.install_tools",
    "tools.mobile_tools",
    "tools.syshealth_tools",
    "tools.diag_tools",
    "tools.camera_tools",
    "tools.memory_tools",
    "integrations.discord_bridge",
    "integrations.campus",
    "integrations.campus_index",
    "integrations.raspberry",
    "integrations.vms",
    "integrations.weather",
    "integrations.calendar",
    "integrations.spotify",
    "integrations.gmail",
    "integrations.web_intel",
    "integrations.atajos",
    "voice.audio",
    "voice.manager",
    "voice.stt",
    "voice.tts",
    "voice.wake_word",
    "voice.clap",
]


def main_() -> int:
    print("IMPORTES · todo el cerebro se puede importar")
    for nombre in MODULOS:
        try:
            importlib.import_module(nombre)
        except Exception as exc:
            comprobar(False, f"{nombre}: {type(exc).__name__}: {exc}")
    if not fallos:
        comprobar(True, f"los {len(MODULOS)} modulos importan sin fallo")

    print()
    if fallos:
        print(f"{len(fallos)} MODULOS NO IMPORTAN:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("TODO EL CEREBRO IMPORTA.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
