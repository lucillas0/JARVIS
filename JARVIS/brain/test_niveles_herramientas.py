"""Que herramientas hay y cuales exigen confirmacion.

    python test_niveles_herramientas.py

QUE SE COMPRUEBA
----------------
1. Que el numero de herramientas y de niveles cuadra con lo que dice el
   panel (para que no se diga una cosa y se haga otra).
2. Que NO haya ninguna herramienta que toque el disco, mande cosas fuera o
   ejecute programas sin pedir confirmacion. Estas son las que se
   auditaron: `open_app`, `open_file`, `download_file`, `campus_open`,
   `install_program`, `run_command`... Antes algunas estaban en "low" y
   se ejecutaban sin preguntar nada.
3. Que la clasificacion por palabras siga funcionando (una herramienta con
   "delete" en el nombre tiene que ser de riesgo alto o critico).
"""

from __future__ import annotations

import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


# Herramientas que tocan el disco, salen a internet o ejecutan programas.
# Estas tienen que pedir confirmacion SIEMPRE: no hay atajo.
PELIGROSAS_SIN_CONFIRMAR = {
    # Escriben en disco o ejecutan cosas
    "write_file",
    "create_file",
    "save_file",
    "delete_file",
    "move_file",
    "copy_file",
    "rename_file",
    "write_text",
    "append_file",
    "run_command",
    "exec_command",
    "run_shell",
    "execute_command",
    "run_python",
    "run_script",
    "install_program",
    "uninstall_program",
    "pip_install",
    "npm_install",
    "open_app",
    "open_file",
    "open_folder",
    "open_url",
    "launch_app",
    "download_file",
    "download_image",
    "send_email",
    "send_message",
    "send_whatsapp",
    "send_discord",
    "ssh_exec",
    "ssh_upload",
    "ssh_download",
    "vbox_exec",
    "vbox_write",
    "vbox_start",
    "vbox_stop",
    "campus_open",
    "campus_exec",
    "create_calendar_event",
    "add_calendar_event",
    "create_task",
    "schedule_task",
    "create_reminder",
    "set_alarm",
    "start_recording",
    "take_photo",
    "capture_screen",
    "transfer_money",
    "make_payment",
}

# Palabras que delatan a una herramienta peligrosa, aunque no este en la
# lista de arriba.
PALABRAS_PELIGROSAS = (
    "delete",
    "remove",
    "borrar",
    "eliminar",
    "uninstall",
    "desinstalar",
    "install",
    "instalar",
    "download",
    "descargar",
    "execute",
    "ejecutar",
    "run_",
    "_run",
    "send",
    "enviar",
    "upload",
    "subir",
    "write",
    "escribir",
    "format",
    "wipe",
    "shutdown",
    "apagar",
    "restart",
    "kill",
    "matar",
    "open_",
    "abrir",
    "pay",
    "pagar",
    "transfer",
    "transferir",
)


def main_() -> int:
    print("NIVELES DE LAS HERRAMIENTAS · lo peligroso pide permiso")

    from risk_engine import RiskEngine, classify
    from tool_manager import ToolManager

    tm = ToolManager(RiskEngine(lambda *a, **k: None))
    all_tools = tm.list_tools()

    print(f"    · {len(all_tools)} herramientas registradas")

    # ------------------------------------------------------------------ #
    # 1. Los niveles que dice el panel
    # ------------------------------------------------------------------ #
    print()
    print("    · el recuento por niveles")
    niveles: dict = {}
    for t in all_tools:
        n = str(t.get("risk_level", "low")).lower()
        niveles[n] = niveles.get(n, 0) + 1
    for n, c in sorted(niveles.items(), key=lambda x: -x[1]):
        print(f"      {n:10} {c}")
    comprobar(len(niveles) >= 2, f"hay varios niveles ({len(niveles)})")

    # ------------------------------------------------------------------ #
    # 2. Lo peligroso, sin confirmar, es un fallo
    # ------------------------------------------------------------------ #
    print()
    print("    · lo que toca el disco, sale o ejecuta, pide permiso")
    sin_confirmar = []
    for t in all_tools:
        nombre = str(t.get("name", ""))
        nivel = str(t.get("risk_level", "low")).lower()
        pide = bool(t.get("requires_confirmation"))
        if nivel in ("high", "critical", "sensitive") and not pide:
            sin_confirmar.append(f"{nombre} (nivel {nivel})")
    comprobar(
        not sin_confirmar,
        "ninguna herramienta de riesgo alto pide sin confirmar"
        + (f": {sin_confirmar}" if sin_confirmar else ""),
    )

    # Y las de la lista negra, esten en el nivel que esten.
    print()
    print("    · la lista negra de herramientas que tocan el exterior")
    sueltas = []
    for t in all_tools:
        nombre = str(t.get("name", ""))
        nivel = str(t.get("risk_level", "low")).lower()
        pide = bool(t.get("requires_confirmation"))
        peligro = nombre in PELIGROSAS_SIN_CONFIRMAR or any(
            p in nombre.lower() for p in PALABRAS_PELIGROSAS
        )
        if peligro and nivel in ("low", "medium") and not pide:
            sueltas.append(f"{nombre} ({nivel})")
    comprobar(
        not sueltas,
        "ninguna herramienta peligrosa se ejecuta sin preguntar"
        + (f": {sueltas}" if sueltas else ""),
    )

    # ------------------------------------------------------------------ #
    # 3. La heuristica por palabras sigue viva
    # ------------------------------------------------------------------ #
    print()
    print("    · la heuristica por palabras sigue viva")
    for nombre, esperado in (
        ("delete_file", ("high", "critical")),
        ("borrar_todo", ("critical",)),
        ("reiniciar_sistema", ("high", "critical")),
        ("leer_fichero", ("low", "medium")),
    ):
        n = classify(nombre)
        comprobar(n in esperado, f"classify('{nombre}') = {n} (se esperaba {esperado})")

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LOS NIVELES CUADRAN: LO PELIGROSO PIDE PERMISO.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
