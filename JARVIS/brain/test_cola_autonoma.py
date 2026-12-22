"""Tests de la cola autónoma (autonomous_queue.py).

Verifica:
  - encolar / estado / cancelar
  - auto-ejecución de bajo riesgo (sin confirmación)
  - persistencia en SQLite (supervive a reinicios)
  - reintentos tras fallo

Uso:
    cd brain
    python test_cola_autonoma.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-aq-test-"))

from autonomous_queue import (
    _DB_PATH,
    AUTO_EXECUTE_LOW_RISK,
    ColaAutonoma,
)

_fallos = []


def comprobar(cond, texto):
    print(f"  {'OK ' if cond else 'FALLA'}  {texto}")
    if not cond:
        _fallos.append(texto)
    return bool(cond)


# --------------------------------------------------------------------------- #
# Fake ToolManager que simula ejecución sin riesgo
# --------------------------------------------------------------------------- #
class FakeTool:
    def __init__(self, nombre, riesgo="low"):
        self.name = nombre
        self.risk_level = riesgo
        self.requires_confirmation = False

    def __call__(self, params):
        return {"ok": True, "resultado": f"ejecutado {self.name}"}


class FakeToolManager:
    """Simula el ToolManager para tests sin risk_engine real."""

    def __init__(self, tools=None, fallar_en=None):
        self.tools = tools or {}
        self.fallar_en = fallar_en  # nombre de herramienta que debe fallar
        self.ejecutadas = []

    async def execute(self, name, params, auto_approved=False):
        self.ejecutadas.append((name, auto_approved))
        if self.fallar_en == name:
            return {"status": "failed", "message": f"fallo simulado {name}"}
        return {"status": "success", "result": f"ok {name}"}

    def get(self, name):
        return self.tools.get(name)


def test_encolar_estado_cancelar():
    """Encadenar, consultar estado y cancelar."""
    emit = lambda m: None
    tm = FakeToolManager()
    c = ColaAutonoma(emit=emit, tool_manager=tm)

    tid = c.encolar("Leer notas", "leer fichero", "memory_search", {"q": "x"})
    est = c.estado_cola()
    en_p = any(t["id"] == tid for t in est["pendientes"])
    en_e = any(t["id"] == tid for t in est["ejecutando"])
    comprobar(en_p or en_e, "tarea aparece en pendientes o ejecutando")

    # Cancelar
    ok = c.cancelar(tid)
    est2 = c.estado_cola()
    comprobar(
        ok and not any(t["id"] == tid for t in est2["pendientes"]),
        "tarea cancelada sale de pendientes",
    )
    comprobar(
        any(t["id"] == tid for t in est2["historial"]),
        "tarea cancelada va al historial",
    )


def test_auto_ejecucion_bajo_riesgo():
    """Las herramientas de bajo riesgo se auto-aprueban (auto_approved=True)."""
    import config as _cfg

    _cfg.Config.AUTO_EJECUTAR_BAJO_RIESGO = True  # activar para el test
    emit = lambda m: None
    tm = FakeToolManager(tools={"memory_search": FakeTool("memory_search")})
    c = ColaAutonoma(emit=emit, tool_manager=tm)

    _tid = c.encolar("buscar", "buscar memoria", "memory_search", {})
    # Procesar la cola
    c._disparar_procesamiento()
    import time as _t

    _t.sleep(1.5)

    ejecutadas = tm.ejecutadas
    comprobar(
        any(n == "memory_search" and ap is True for n, ap in ejecutadas),
        "herramienta de bajo riesgo se auto-aprueba",
    )


def test_no_auto_ejecucion_fuera_de_lista():
    """Herramientas NO en la lista no se auto-aprueban."""
    emit = lambda m: None
    tm = FakeToolManager(tools={"run_command": FakeTool("run_command", "high")})
    c = ColaAutonoma(emit=emit, tool_manager=tm)

    _tid = c.encolar("comando", "ejecutar comando", "run_command", {})
    c._disparar_procesamiento()
    import time as _t

    _t.sleep(1.5)

    ejecutadas = tm.ejecutadas
    # run_command no está en AUTO_EXECUTE_LOW_RISK → auto_approved False
    comprobar(
        any(n == "run_command" and ap is False for n, ap in ejecutadas),
        "herramienta fuera de lista no se auto-aprueba",
    )


def test_reintentos_tras_fallo():
    """Una tarea que falla se reintenta hasta max_reintentos."""
    emit = lambda m: None
    tm = FakeToolManager(fallar_en="web_search")
    c = ColaAutonoma(emit=emit, tool_manager=tm, max_concurrent=1)

    _tid = c.encolar("buscar web", "buscar", "web_search", {}, max_reintentos=2)
    c._disparar_procesamiento()
    import time as _t

    _t.sleep(3.0)

    _est = c.estado_cola()
    # Debe haber intentado varias veces (fallar_en siempre falla)
    ejecutadas = tm.ejecutadas
    n_veces = sum(1 for n, _ in ejecutadas if n == "web_search")
    comprobar(n_veces >= 2, f"se reintentó al menos 2 veces (veces={n_veces})")


def test_persistencia_sqlite():
    """Las tareas pendientes se guardan en SQLite y se recuperan."""
    emit = lambda m: None
    tm = FakeToolManager()
    c1 = ColaAutonoma(emit=emit, tool_manager=tm)

    tid = c1.encolar("persistida", "tarea persistente", "memory_search", {})

    # Crear nueva instancia (simula reinicio) → debe cargar la pendiente
    c2 = ColaAutonoma(emit=emit, tool_manager=tm)
    est = c2.estado_cola()
    comprobar(
        any(t["id"] == tid for t in est["pendientes"]),
        "tarea pendiente recuperada tras reinicio",
    )

    # Limpiar la BD de test
    try:
        os.remove(_DB_PATH)
    except OSError:
        pass


def test_lista_bajo_riesgo_no_vacia():
    """AUTO_EXECUTE_LOW_RISK tiene herramientas definidas."""
    comprobar(len(AUTO_EXECUTE_LOW_RISK) > 0, "lista de bajo riesgo no está vacía")


if __name__ == "__main__":
    print("TESTS · Cola autónoma\n")
    test_lista_bajo_riesgo_no_vacia()
    test_encolar_estado_cancelar()
    test_auto_ejecucion_bajo_riesgo()
    test_no_auto_ejecucion_fuera_de_lista()
    test_reintentos_tras_fallo()
    test_persistencia_sqlite()

    print()
    if _fallos:
        print(f"RESULTADO: {len(_fallos)} FALLO(S)")
        for f in _fallos:
            print(f"  - {f}")
        sys.exit(1)
    else:
        print("RESULTADO: TODOS LOS TESTS PASARON")
        sys.exit(0)
