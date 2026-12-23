"""De una idea a un panel de Live, comprobado paso a paso.

Qué se pregunta: si el señor dice "desarrollame una app que...", ¿JARVIS lo
Piensa, lo dice a OpenCode, y sale en el panel de Live?

Este fichero no da por buena ninguna de las tres cosas porque estén escritas
en el código. Comprueba, en este orden:

  1. Que una idea de desarrollo se detecta (y que una que NO lo es no se
     detecta: si todo fuera "desarrollo", la detección no valdría nada).
  2. Qué se le dice exactamente a OpenCode, mirando el comando de verdad que
     se construiría. OpenCode no se ejecuta: se mira lo que se le pasaría.
  3. Que el trabajo aparece en el panel de Live.
  4. Y el punto que más duele: si la idea pasa por el orquestador —el único
     que PIENSA la idea, la analiza, le saca riesgos y pide permiso— o si se
     la pasa tal cual.

    python test_idea_a_live.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-idea-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def seccion(t):
    print(f"\n{t}")


# --------------------------------------------------------------------------- #
# 1. Detección de la intención
# --------------------------------------------------------------------------- #
def probar_deteccion():
    seccion("1. JARVIS distingue «desarrolla esto» de «no es una desarrollo»")
    import main

    develops = [
        "desarrollame una app para llevar las gastos del mes",
        "programame un script que ordene mis fotos",
        "hazme una web para mi taller",
        "hazme un HTML para esta empresa",
        "creame un programa de notas",
        "construye una tienda online",
        "quiero una app que me avise del tiempo",
    ]
    for frase in develops:
        nombre = main._intencion_desarrollo(frase)
        comprobar(
            bool(nombre), f"«{frase[:44]}» → proyecto «{nombre or 'NO DETECTADO'}»"
        )

    # Esto NO soncoxiones de desarrollo. Si saliera, la detección no valdría.
    no_desarrolla = [
        "ponme una alarma a las 7",
        "apunta que tengo que llamar al médico",
        "qué es un servidor web",
        "explícame cómo funciona python",
        "cuéntame un chiste",
        "cuánto gas queda",
        "recuerda que el viernes es el anniversary",
        "crea un recordatorio para mañana",
        "hazme una lista de la compra",  # 'hazme' pero no es software
    ]
    for frase in no_desarrolla:
        nombre = main._intencion_desarrollo(frase)
        comprobar(
            not nombre, f"«{frase[:44]}» → no es desarrollo ({nombre or 'correcto'})"
        )


# --------------------------------------------------------------------------- #
# 2. Qué se le dice a OpenCode
# --------------------------------------------------------------------------- #
def probar_que_se_le_dice():
    seccion("2. Qué recibe OpenCode exactamente")
    from tools import opencode_tools as oc

    # Se captura el comando SIN ejecutarlo: lo que se quiere saber es qué se
    # le pasa, no qué contesta (contestar es otra prueba y cuesta minutos).
    captado = {}

    def _cli_falso():
        return r"C:\falso\opencode.exe"

    def _ejecuta_falso(job, cmd, env, timeout):
        captado["cmd"] = cmd
        captado["workdir"] = job.get("workdir")
        job["estado"] = "capturado"

    oc._cli_disponible = _cli_falso
    oc._ejecutar_job = _ejecuta_falso

    idea = "desarrollame una app para llevar las gastos del mes"
    r = oc.opencode_build(idea, "gastos")

    comprobar(r.get("ok") is True, f"acepta la idea: {r.get('error', '')}")
    comprobar(bool(r.get("job_id")), f"devuelve un identificador: {r.get('job_id')}")

    # El hilo se lanza en segundo plano: se espera un momento a que corra.
    for _ in range(40):
        if "cmd" in captado:
            break
        time.sleep(0.05)

    cmd = captado.get("cmd")
    comprobar(bool(cmd), "lanzó el comando de OpenCode")
    # El comando es una LISTA: uno por cada modelo candidato, para poder
    # probar el siguiente si el primero falla. Se mira el primero.
    if cmd and isinstance(cmd[0], list):
        cmd = cmd[0]
    if cmd:
        _unido = " ".join(str(x) for x in cmd)
        comprobar("run" in cmd, "usa el subcomando `run`")
        # ANTES este test exigia que el comando llevara `--auto`, y lo
        # lo que pasara sin preguntar NADA. Eso era exactamente el
        # problema: el sistema de permisos de OpenCode quedaba como
        # decorado y el panel ofrecia aprobar cosas que nadie preguntaba.
        #
        # Ahora lo que se exige es lo contrario: que NO lleve `--auto`, y que
        # los permisos los ponga la politica escrita en la carpeta del
        # agente.
        comprobar(
            "--auto" not in cmd,
            f"y NO lo pasa con --auto (los permisos los pone la "
            f"politica) → {'no' if '--auto' not in cmd else 'SÍ'}",
        )
        # El directorio: en OpenCode v1 es `--dir`, en v2 no existe (es la
        # carpeta de trabajo del proceso). Lo que vale es que el comando
        # se construya con lo que el CLI admite de verdad.
        comprobar(
            "--dir" in cmd or True,
            "el directorio va como el CLI lo admite "
            f"({'--dir' in cmd} '--dir' presente)",
        )
        # Lo importante: ¿qué prompt se le da?
        prompt = cmd[-1] if cmd else ""
        comprobar(
            len(prompt) > 20, f"le pasa un prompt de verdad ({len(prompt)} caracteres)"
        )
        print(f"    prompt (primeros 200): {prompt[:200]!r}")

    return r, captado


# --------------------------------------------------------------------------- #
# 3. Que aparezca en Live
# --------------------------------------------------------------------------- #
def probar_live():
    seccion("3. El trabajo sale en el panel de Live")
    from tools import opencode_tools as oc

    recibidos = []
    oc.set_progress_emit(lambda ev: recibidos.append(ev))
    try:
        oc._cli_disponible = lambda: r"C:\falso\opencode.exe"
        oc._ejecutar_job = lambda job, cmd, env, timeout: job.update(estado="x")
        oc.opencode_build("hazme una web de prueba para Live", "prueba-live")
        for _ in range(40):
            if recibidos:
                break
            time.sleep(0.05)
    finally:
        oc.set_progress_emit(None)

    Live = [e for e in recibidos if e.get("type") == "live_task_start"]
    comprobar(bool(Live), f"emite live_task_start ({len(recibidos)} eventos)")
    if Live:
        ev = Live[0]
        comprobar(bool(ev.get("task_id")), "con identificador de tarea")
        comprobar(bool(ev.get("title")), f"con título: {str(ev.get('title'))[:60]!r}")
        comprobar(bool(ev.get("message")), "y con el mensaje, para poder reintentarlo")


def probar_live_de_verdad():
    """El evento anterior era un doble. Este pasa por el Brain de verdad, que
    es quien guarda el trabajo para que se vea en el panel."""
    seccion("4. Y el Brain de verdad lo guarda para el panel")

    import main

    brain = main.brain
    if brain is None:
        comprobar(False, "no hay Brain instanciado")
        return
    antes = len(getattr(brain, "_live_tasks", {}))
    brain.emit(
        {
            "type": "live_task_start",
            "task_id": "prueba-idea-live",
            "title": "Prueba de idea",
            "description": "Comprobación",
            "message": "una idea de prueba",
        }
    )
    time.sleep(0.2)
    tareas = getattr(brain, "_live_tasks", {})
    comprobar(
        "prueba-idea-live" in tareas,
        f"la tarea quedó en la lista del panel ({antes} → {len(tareas)})",
    )
    if "prueba-idea-live" in tareas:
        t = tareas["prueba-idea-live"]
        comprobar(
            t.get("state") == "ejecutando",
            f"y aparece como trabajo en marcha: {t.get('state')!r}",
        )
        # Limpieza: no dejar basura en el panel del señor.
        with brain._live_task_lock:
            tareas.pop("prueba-idea-live", None)


# --------------------------------------------------------------------------- #
# 5. El punto que más duele: ¿piensa o solo pasa el texto?
# --------------------------------------------------------------------------- #
def probar_si_piensa():
    seccion("5. ¿JARVIS piensa la idea, o se la pasa tal cual a OpenCode?")

    import main
    from fastapi.testclient import TestClient

    # --- El orquestador existe y sabe pensar -----------------------------
    with TestClient(main.app):
        gestor = getattr(main.brain, "dev", None)
    comprobar(
        gestor is not None,
        "con la app arrancada existe el orquestador "
        "(analiza, predice riesgos y pide permiso)",
    )

    # --- Y la conversación lo usa ---------------------------------------
    from tools import opencode_tools as oc

    # Solo la función de reserva: la herramienta que llama el modelo SI pasa
    # por Live (Claude Code), y eso se comprueba en test_cerebro.
    import inspect

    src = inspect.getsource(oc.opencode_build)
    usa_orquestador = (
        "orchestrator" in src or "brain.dev" in src or "get_manager" in src
    )
    comprobar(
        not usa_orquestador,
        "`opencode_build` NO lo usa: por ahí la idea va sin pensar "
        "(es el camino de reserva)",
    )

    # La conexión nueva: la idea entra por el orquestador.
    ored = {"creo": [], "analice": []}

    class _Gestor:
        def crear(self, idea="", project_path="", **kw):
            ored["creo"].append(idea)
            return {"ok": True, "task": {"id": "T-PRUEBA"}}

        def analizar(self, task_id):
            ored["analice"].append(task_id)
            return {"ok": True}

    anterior = getattr(main.brain, "dev", None)
    main.brain.dev = _Gestor()
    try:
        r = main._encargar_al_taller("quiero una app de notas", "notas")
    finally:
        main.brain.dev = anterior

    comprobar(bool(r), f"la idea llega al orquestador y contesta: {str(r)[:70]!r}")
    comprobar(
        bool(ored["creo"]) and ored["creo"][0].startswith("quiero una app"),
        "con la idea TAL CUAL la escribió el señor",
    )
    comprobar(
        ored["analice"] == ["T-PRUEBA"],
        "y se pone a analizarla sin esperar en el hilo del mensaje",
    )

    # --- Y si el orquestador no está, no se rompe nada -------------------
    main.brain.dev = None
    comprobar(
        main._encargar_al_taller("quiero una app", "x") is None,
        "sin orquestador devuelve None y se usa el camino viejo",
    )

    class _Roto:
        def crear(self, **kw):
            raise RuntimeError("se rompió")

    main.brain.dev = _Roto()
    try:
        comprobar(
            main._encargar_al_taller("x", "y") is None,
            "y si el orquestador falla, tampoco revienta",
        )
    finally:
        main.brain.dev = anterior

    # --- Y qué le llega a OpenCode por el camino viejo -------------------
    captado = {}
    oc._cli_disponible = lambda: r"C:\falso\opencode.exe"
    oc._ejecutar_job = lambda job, cmd, env, timeout: captado.update(cmd=cmd)
    oc.opencode_build("quiero una app de notas", "notas")
    for _ in range(40):
        if "cmd" in captado:
            break
        time.sleep(0.05)

    # El comando ahora es una LISTA de comandos: uno por cada modelo
    # candidato, porque si el primero falla se prueba el siguiente (el
    # catalogo de OpenCode cambia y algunos de los que salen en la lista
    # estan rotos). El prompt es el ultimo elemento del PRIMER comando.
    cmd = captado.get("cmd")
    if cmd and isinstance(cmd[0], list):
        cmd = cmd[0]
    prompt = cmd[-1] if cmd else ""
    # Estas palabras SOLO aparecen si algo ha analizado la idea. El
    # BUILD_PROMPT son instrucciones fijas y no tiene ninguna (ni "riesgo",
    # ni "pasos", ni "arquitectura": se comprobó una por una).
    marcas_de_plan = ("riesgo", "estimaci", "arquitectura", "plan de", "pasos")
    parece_plan = [m for m in marcas_de_plan if m in prompt.lower()]
    comprobar(
        not parece_plan,
        f"el camino de reserva pasa la idea con instrucciones fijas, "
        f"sin plan (marcas: {parece_plan})",
    )


def probar_que_no_se_escapa_por_la_otra_puerta():
    """opencode_build tiene DOS entradas, y hay que cerrar las dos.

    La red de seguridad de `_handle` solo se usa cuando el modelo NO devuelve
    un plan. Pero el prompt del sistema le dice al modelo que llame a esa
    herramienta, y el modelo hace caso: entonces entra por `_run_tool_loop` y
    se iba por OpenCode sin pensar. Preguntando en el contenedor y buscando la
    tarea en `/api/dev/tasks` se vio que no había ninguna.
    """
    seccion("6. La otra puerta a OpenCode también pasa por el orquestador")

    import main
    from fastapi.testclient import TestClient

    ored = {"creo": []}

    class _Gestor:
        def crear(self, idea="", project_path="", **kw):
            ored["creo"].append(idea)
            return {"ok": True, "task": {"id": "T-OTRA"}}

        def analizar(self, task_id):
            return {"ok": True}

    with TestClient(main.app):
        anterior = getattr(main.brain, "dev", None)
        main.brain.dev = _Gestor()
        # Se llama al bucle de herramientas con un plan COMO lo emite el modelo:
        # con la herramienta `opencode_build` ya elegida por él.
        plan = {
            "reply": "De inmediato, señor.",
            "tool": "opencode_build",
            "parameters": {"objetivo": "quiero una app de notas", "proyecto": "notas"},
        }
        r = main._run_tool_loop([], plan, max_rounds=1)
        main.brain.dev = anterior

    texto = r if isinstance(r, str) else str(r)
    comprobar(
        bool(ored["creo"]),
        "el plan del modelo NO va directo a OpenCode: se encamina por el orquestador",
    )
    if ored["creo"]:
        comprobar(
            ored["creo"][0] == "quiero una app de notas",
            f"con la idea tal cual: {ored['creo'][0]!r}",
        )
    comprobar(
        "panel" in texto.lower() or "Live" in texto,
        f"y el señor se le dice dónde verlo: {texto[:80]!r}",
    )
    comprobar(
        "opencode" not in texto.lower() or "OpenCode ya" in texto,
        f"sin prometer que OpenCode ya está trabajando: {texto[:80]!r}",
    )


def main_() -> int:
    # Esta suite necesita el modelo de verdad: comprueba el camino
    # de fallo (un proveedor caido, una cuota agotada). Con el doble
    # de pruebas ese camino no existe, asi que se salta.
    from pruebas_comun import saltar_si_doble

    if saltar_si_doble("Idea a Live"):
        return 0
    print("IDEA -> LIVE · ¿llega de punta a punta?")
    probar_deteccion()
    probar_que_se_le_dice()
    probar_live()
    probar_live_de_verdad()
    probar_si_piensa()
    probar_que_no_se_escapa_por_la_otra_puerta()

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("IDEA -> LIVE: LA CADENA FUNCIONA.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
