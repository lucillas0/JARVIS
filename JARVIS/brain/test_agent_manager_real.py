"""El Agent Manager: que la cola se use de verdad.

    python test_agent_manager_real.py

QUE SE COMPRUEBA
----------------
1. Que hay un manejador registrado. Antes NO habia ninguno:
   `registrar_manejador()` no se llamaba en ningun sitio del repositorio,
   asi que cualquier trabajo encolado volvia a la cola con el aviso
   "trabajo X sin manejador" y ahi se quedaba.

2. Que el worker TERMINA el trabajo. Antes llamaba a
   `terminar(..., detalle=...)`, y ese parametro no existe (se llama
   `error`): reventaba con TypeError en cada trabajo, el `except` se lo
   tragaba, y el trabajo se quedaba en "ejecutando" para siempre. O sea:
   el worker no podia acabar ni un trabajo.

3. Que encolar despierta al worker al instante (antes dormia 5 segundos
   entre trabajo y trabajo).

4. Que el orquestador mete el trabajo en la cola al aprobarlo. Antes lo
   lanzaba por su cuenta y la cola del Agent Manager se quedaba vacia
   para siempre: tenia worker, prioridades y limites, y no encolaba
   nadie.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-am-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def main_() -> int:
    print("AGENT MANAGER · la cola se usa de verdad")

    import agent_manager as am

    # ------------------------------------------------------------------ #
    # 1. Hay manejadores registrados
    # ------------------------------------------------------------------ #
    print()
    print("    · hay un manejador para el trabajo de programacion")
    am._registrar_manejadores_por_defecto()
    comprobar(bool(am._MANEJADORES), f"hay manejadores: {list(am._MANEJADORES)}")
    comprobar(
        "agent_opencode" in am._MANEJADORES, "el agente de programacion tiene manejador"
    )
    comprobar(
        callable(am._MANEJADORES.get("agent_opencode")),
        "y el manejador se puede llamar",
    )

    # ------------------------------------------------------------------ #
    # 2. El worker termina el trabajo
    # ------------------------------------------------------------------ #
    print()
    print("    · el worker termina el trabajo")
    ejecutados = []

    def _manejador_falso(trabajo):
        ejecutados.append(trabajo.get("id"))
        return "hecho"

    am.registrar_manejador("agent_opencode", _manejador_falso)
    am.registrar_manejador("opencode", _manejador_falso)
    am.registrar_manejador("jarvis", _manejador_falso)

    r = am.encolar("agent_opencode", {"task_id": "prueba"})
    comprobar(r.get("ok"), f"el trabajo se encola ({r.get('id')})")
    job_id = r.get("id", "")

    # El worker tiene que cogerlo y TERMINARLO. Antes se quedaba en
    # "ejecutando" para siempre.
    estado_final = ""
    for _ in range(60):
        trabajo = am.obtener(job_id)
        if trabajo:
            estado_final = str(trabajo.get("estado", ""))
            if estado_final in ("ok", "fallo"):
                break
        time.sleep(0.2)
    comprobar(
        estado_final == "ok", f"el trabajo termina en 'ok' (quedo en {estado_final!r})"
    )
    comprobar(bool(ejecutados), f"y el manejador se ejecuto ({ejecutados})")

    # ------------------------------------------------------------------ #
    # 3. Encolar despierta al worker
    # ------------------------------------------------------------------ #
    print()
    print("    · encolar despierta al worker al instante")
    ejecutados.clear()
    t0 = time.monotonic()
    r2 = am.encolar("agent_opencode", {"task_id": "prueba2"})
    job2 = r2.get("id", "")
    for _ in range(40):
        if job2 in ejecutados:
            break
        time.sleep(0.05)
    dt = time.monotonic() - t0
    comprobar(
        job2 in ejecutados,
        f"el worker lo cogio en {dt * 1000:.0f} ms (sin esperar 5 s)",
    )

    # ------------------------------------------------------------------ #
    # 4. El orquestador encola al aprobar
    # ------------------------------------------------------------------ #
    print()
    print("    · el orquestador encola el trabajo al aprobarlo")
    from orchestrator import manager as om

    fuente = (BRAIN / "orchestrator" / "manager.py").read_text(encoding="utf-8")
    # El formateador puede partir la llamada en varias líneas: se busca la
    # llamada aunque haya saltos entre el paréntesis y el argumento.
    import re

    comprobar(
        re.search(r"encolar\(\s*[\"']agent_opencode[\"']", fuente) is not None,
        "aprobar() mete el trabajo en la cola del Agent Manager",
    )
    comprobar(
        "def lanzar_tarea" in fuente, "y hay un metodo publico para lanzar la tarea"
    )
    comprobar(hasattr(om.TaskManager, "lanzar_tarea"), "que el orquestador expone")

    # Y el manejador usa ese metodo (no llama a lo privado).
    texto_am = (BRAIN / "agent_manager.py").read_text(encoding="utf-8")
    comprobar(
        "gestor.lanzar_tarea(task_id)" in texto_am,
        "el manejador lanza la tarea por la via publica",
    )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LA COLA DEL AGENT MANAGER SE USA DE VERDAD.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
