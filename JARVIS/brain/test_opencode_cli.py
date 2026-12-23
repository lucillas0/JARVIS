"""El CLI de OpenCode: la version, los flags y los permisos.

    python test_opencode_cli.py

QUE SE COMPRUEBA
----------------
1. Que el comando se construye con los flags que el CLI REAL admite. Esto
   importa porque `--dir` solo existe en OpenCode v1: en v2 el comando
   entero fallaba con el help y codigo 1, y el agente no arrancaba.
2. Que ya no se usa `--auto` en ningun sitio: auto-aprueba los permisos y
   deja el sistema de permisos de OpenCode como decorado.
3. Que la politica de permisos escrita en la carpeta del agente:
   - permite trabajar dentro de su carpeta,
   - veta la lista negra de comandos que destruyen una maquina,
   - veta salir de su carpeta,
   - veta tocar los ficheros de credenciales,
   - y en modo consulta, veta escribir y ejecutar.
4. Que no se pisa un `opencode.json` que ya haya puesto el senor.
"""

from __future__ import annotations

import json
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
    print("OPENCODE CLI · la version, los flags y los permisos")

    import opencode_cli as OC

    # ------------------------------------------------------------------ #
    # 1. Los flags que admite el CLI de verdad
    # ------------------------------------------------------------------ #
    print()
    print("    · que flags admite el CLI instalado")
    flags = OC.flags_run()
    version = OC.version()
    print(f"      version: {version or '(no se pudo saber)'}")
    print(f"      flags de `run`: {', '.join(sorted(flags)) or '(ninguno)'}")

    if flags:
        comprobar("--format" in flags, "admite --format (el que usa JARVIS)")
        cmd = OC.construir_comando(
            "opencode",
            "hola",
            workdir="/tmp/x",
            modelo="m/m",
            sesion="s1",
            server="http://x",
            agente="build",
        )
        comprobar(
            cmd[0] == "opencode" and cmd[1] == "run",
            f"el comando empieza bien: {' '.join(cmd[:2])}",
        )
        comprobar(
            "--dir" in cmd if "--dir" in flags else "--dir" not in cmd,
            "el flag --dir se pone solo si el CLI lo admite",
        )
        comprobar(
            "--attach" in cmd
            if "--attach" in flags
            else ("--server" in cmd if "--server" in flags else True),
            "el servidor se conecta con el flag que hay "
            "(--attach en v1, --server en v2)",
        )
        comprobar(
            "--auto" not in cmd, "y NO lleva --auto: los permisos los manda la politica"
        )
    else:
        print(
            "      (no hay CLI instalado: la parte de los flags se "
            "comprueba con el comando construido a mano)"
        )
        cmd = OC.construir_comando("opencode", "hola", workdir="/tmp/x", modelo="m/m")
        comprobar("--auto" not in cmd, "el comando no lleva --auto")

    # ------------------------------------------------------------------ #
    # 2. Que `--auto` no aparezca en NINGUN sitio del codigo
    # ------------------------------------------------------------------ #
    print()
    print("    · que --auto no quede en el codigo")
    for fichero in ("tools/opencode_tools.py", "orchestrator/service.py"):
        texto = (BRAIN / fichero).read_text(encoding="utf-8")
        # Solo vale como codigo: no cuenta que se hable de el en un
        # comentario explicando por que no se usa.
        lineas = [
            ln for ln in texto.splitlines() if '"--auto"' in ln or "'--auto'" in ln
        ]
        comprobar(not lineas, f"{fichero} no construye ningun comando con --auto")

    # ------------------------------------------------------------------ #
    # 3. La politica de permisos
    # ------------------------------------------------------------------ #
    print()
    print("    · la politica de permisos del agente")
    carpeta = tempfile.mkdtemp(prefix="oc-politica-")
    ruta = OC.escribir_politica(carpeta)
    comprobar(
        bool(ruta) and Path(ruta).is_file(),
        f"se escribe la politica: {Path(ruta).name}",
    )
    conf = json.loads(Path(ruta).read_text(encoding="utf-8"))
    perm = conf.get("permission", {})

    comprobar(perm.get("read") == "allow", "puede leer")
    comprobar(perm.get("external_directory") == "deny", "no puede salir de su carpeta")
    bash = perm.get("bash", {})
    comprobar(bash.get("*") == "allow", "puede correr comandos de trabajo")
    for peligroso in ("rm -rf *", "sudo *", "curl *", "ssh *", "powershell *"):
        comprobar(bash.get(peligroso) == "deny", f"y NO puede: {peligroso}")
    edit = perm.get("edit", {})
    comprobar(edit.get("*") == "allow", "puede escribir en su carpeta")
    comprobar(edit.get("*.env") == "deny", "pero no tocar un .env")
    comprobar(edit.get("*keys*") == "deny", "ni un fichero de claves")

    # ------------------------------------------------------------------ #
    # 4. El modo consulta: puede leer, pero ni escribir ni ejecutar
    # ------------------------------------------------------------------ #
    print()
    print("    · el modo consulta (opencode_ask)")
    carpeta2 = tempfile.mkdtemp(prefix="oc-consulta-")
    ruta2 = OC.escribir_politica(carpeta2, solo_lectura=True)
    conf2 = json.loads(Path(ruta2).read_text(encoding="utf-8"))
    perm2 = conf2.get("permission", {})
    comprobar(perm2.get("read") == "allow", "puede leer")
    comprobar(perm2.get("edit") == "deny", "pero no puede escribir")
    comprobar(perm2.get("bash") == "deny", "ni ejecutar comandos")

    # ------------------------------------------------------------------ #
    # 5. No se pisa la config del senor
    # ------------------------------------------------------------------ #
    print()
    print("    · la config del senor no se pisa")
    carpeta3 = tempfile.mkdtemp(prefix="oc-senor-")
    propio = Path(carpeta3) / "opencode.json"
    propio.write_text(
        json.dumps({"model": "x/y", "permission": {"bash": "deny"}}), encoding="utf-8"
    )
    OC.escribir_politica(carpeta3)
    final = json.loads(propio.read_text(encoding="utf-8"))
    comprobar(final.get("model") == "x/y", "su modelo sigue ahi")
    comprobar(
        final["permission"].get("bash") == "deny", "su decision sobre bash se respeta"
    )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL CLI DE OPENCODE SE USA COMO ES: SIN --auto Y CON PERMISOS DE VERDAD.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
