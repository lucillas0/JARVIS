"""El CLI de OpenCode: que version hay y que se le puede pedir.

POR QUE ESTE MODULO
-------------------
Habia tres cosas rotas a la vez, y las tres tenian el mismo origen: el codigo
de JARVIS daba por hecho un CLI de OpenCode que ya no existe.

1. `--dir`. En OpenCode v1 el directorio de trabajo era un flag (`--dir`).
   En v2 el flag desaparece: el directorio es la CARPETA DE TRABAJO del
   proceso. Medido: `opencode run --dir X "..."` en v2.0.31 imprime el help y
   sale con codigo 1. O sea: en el escritorio, con OpenCode v2, el agente NO
   arrancaba. En el contenedor (v1.19.0) si.

2. `--attach`, `-u` y `-p`. En v2 no existen: el equivalente a `--attach` es
   `--server`, y las credenciales se gestionan con `opencode auth`.

3. `--auto`. Auto-aprueba todo lo que no este explcitamente denegado. Con
   el, el sistema de permisos de OpenCode es decorativo: el agente puede
   borrar, descargar y ejecutar lo que quiera dentro de la carpeta. Y el
   panel de JARVIS ofrecia aprobar cosas que nadie preguntaba.

QUE HACE ESTE MODULO
--------------------
- Detecta QUE flags admite el CLI que hay instalado (no adivina por la
  version: lo lee del `--help`).
- Escribe una POLITICA DE PERMISOS REAL en la carpeta del agente, en vez de
  dejar que `--auto` lo autorice todo.
- Construye el comando bien para v1 y para v2.

LA POLITICA
-----------
El agente trabaja dentro de SU carpeta. Adentro puede hacer lo que quiera
(es su trabajo: escribir codigo, correr sus tests). Fuera, no. Y hay una
lista negra de comandos que ni dentro se admiten, porque son los que
destruyen una maquina o se llevan lo que hay dentro.

El formato es el de `permission`, que es el que respeta v2 aunque siga
marcado como antiguo: comprobado a mano que `{"permission": {"bash":
"deny"}}` le quita al agente la herramienta de shell, mientras que el
formato nuevo `permissions: [...]` con `resource: "shell"` NO lo hace.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

# Para registrar los fallos que se tragan a proposito.

# Cuanto se espera al CLI para que conteste al --help.
_AYUDA_TIMEOUT = 25

_cache_flags: dict = {}


# --------------------------------------------------------------------------- #
# Que flags admite el CLI
# --------------------------------------------------------------------------- #
def _cli() -> str:
    """El ejecutable de OpenCode, o "" si no esta."""
    try:
        from tools.opencode_tools import OC_CMD

        return OC_CMD or ""
    except Exception:
        return ""


def flags_run(cli: str = "") -> set:
    """Los flags que admite `opencode run`, leidos de su propio `--help`.

    No se adivinan por la version: se le pregunta al binario. Asi el mismo
    codigo sirve para el v1.19 del contenedor y para el v2 del escritorio, y
    para lo que haya en el futuro.
    """
    ruta = cli or _cli()
    if not ruta:
        return set()
    clave = f"{ruta}:{_cache_flags.get('v', '')}"
    if clave in _cache_flags:
        return _cache_flags[clave]
    try:
        r = subprocess.run(
            [ruta, "run", "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_AYUDA_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        texto = (r.stdout or "") + (r.stderr or "")
    except Exception:
        return set()
    flags = set(re.findall(r"--[a-z][a-z0-9-]*", texto))
    _cache_flags[clave] = flags
    _cache_flags["v"] = clave
    return flags


def flags_run_seguros(cli: str = "") -> set:
    """Los flags del CLI, probando el binario bueno si el dado no funciona.

    En Windows el ejecutable es `opencode.CMD` y no se puede lanzar como
    `opencode`. Si el CLI que nos pasan no arranca, se busca el de verdad.
    """
    flags = flags_run(cli)
    if flags:
        return flags
    otro = _cli()
    if otro and otro != cli:
        return flags_run(otro)
    return flags


def version(cli: str = "") -> str:
    """La version del CLI, o "" si no se puede saber."""
    ruta = cli or _cli()
    if not ruta:
        return ""
    try:
        r = subprocess.run(
            [ruta, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_AYUDA_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        m = re.search(r"(\d+\.\d+\.\d+)", r.stdout or "")
        return m.group(1) if m else ""
    except Exception:
        return ""


def soporta(flag: str, cli: str = "") -> bool:
    """Si el CLI admite ese flag."""
    return flag in flags_run(cli)


# --------------------------------------------------------------------------- #
# La politica de permisos
# --------------------------------------------------------------------------- #
# Comandos que ni dentro de la carpeta del agente se admiten. Son los que
# destruyen una maquina, se llevan lo que hay dentro o salen a Internet con
# lo puesto.
COMANDOS_NEGADOS = [
    "rm -rf *",
    "rm -fr *",
    "sudo *",
    "su *",
    "chmod *",
    "chown *",
    "mkfs*",
    "dd if=*",
    "shutdown *",
    "reboot *",
    "halt *",
    "curl *",
    "wget *",
    "ssh *",
    "scp *",
    "sftp *",
    "ftp *",
    "nc *",
    "ncat *",
    "telnet *",
    "reg *",
    "regedit *",
    "format *",
    "diskpart *",
    "bcdedit *",
    "cipher *",
    "netsh *",
    "Invoke-*",
    # Lanzar otro interprete es el camino clasico para saltarse una regla:
    # el shell de Windows YA es PowerShell, asi quenegarselo al comando
    # explicito no le quita nada util y cierra esa puerta.
    "powershell *",
    "pwsh *",
    "cmd /c *",
    "cmd.exe /c *",
    "python -c *",
    "python3 -c *",
    "node -e *",
    "docker *",
    "kubectl *",
    "helm *",
    "terraform *",
    "git push *",
    "git reset --hard*",
    "git clean -f*",
    "pip install --upgrade *",
    "npm publish *",
]


def politica_permisos(solo_lectura: bool = False, confirmar: bool = False) -> dict:
    """La configuracion que se escribe en la carpeta del agente.

    Con `solo_lectura` el agente puede LEER (el codigo de JARVIS, para
    responder una pregunta) pero no escribir ni ejecutar nada. Es el perfil
    de `opencode_ask`, que es solo una consulta.
    """
    if solo_lectura:
        return {
            "$schema": "https://opencode.ai/config.json",
            "permission": {
                "read": "allow",
                "edit": "deny",
                "bash": "deny",
                "external_directory": "allow",
                "webfetch": "allow",
                "websearch": "allow",
            },
        }
    return {
        "$schema": "https://opencode.ai/config.json",
        "permission": {
            # Leer y escribir dentro de la carpeta del agente: su trabajo.
            "read": "allow",
            "edit": {
                "*": "ask" if confirmar else "allow",
                # Los ficheros con credenciales ni se tocan: para eso esta
                # el veto de JARVIS, pero mejor no llegar.
                "*.env": "deny",
                "*keys*": "deny",
                "*.pem": "deny",
                "*.key": "deny",
                "id_rsa*": "deny",
            },
            # Correr comandos: todo menos la lista negra.
            "bash": dict(
                [("*", "ask" if confirmar else "allow")]
                + [(c, "deny") for c in COMANDOS_NEGADOS]
            ),
            # Fuera de la carpeta del agente, ni a mirar ni a escribir.
            "external_directory": "deny",
            "webfetch": "allow",
            "websearch": "allow",
        },
    }


def _guard_wrapper(carpeta: str) -> str:
    """Escribe el lanzador del guardian en la carpeta del agente.

    OpenCode ejecuta el shell que le digas con `-c "comando"`. El lanzador
    es un fichito que pasa por Python al guardian de verdad. Se escribe en
    la CARPETA del agente, que siempre se puede escribir, y no en el
    codigo, que puede ser de solo lectura.
    """
    import sys as _sys

    try:
        guard = Path(__file__).resolve().parent / "shell_guard.py"
        if not guard.is_file():
            return ""
        base = Path(carpeta)
        base.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            destino = base / "shell_guard.cmd"
            destino.write_text(
                f'@echo off\r\n"{_sys.executable}" "{guard}" %*\r\n', encoding="utf-8"
            )
        else:
            destino = base / "shell_guard.sh"
            destino.write_text(
                f'#!/bin/sh\nexec "{_sys.executable}" "{guard}" "$@"\n',
                encoding="utf-8",
            )
            try:
                os.chmod(destino, 0o755)
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "opencode_cli.py.modulo")
        return str(destino)
    except Exception:
        return ""


def escribir_politica(
    carpeta: str, solo_lectura: bool = False, confirmar: bool = False
) -> str:
    """Escribe la politica en la carpeta del agente. Devuelve la ruta.

    No pisa un `opencode.json` que ya haya puesto el senor: si existe, se
    respeta y solo se anade lo que falte. El cliente manda.
    """
    try:
        base = Path(carpeta)
        base.mkdir(parents=True, exist_ok=True)
        destino = base / "opencode.json"
        actual: dict = {}
        if destino.is_file():
            try:
                actual = json.loads(destino.read_text(encoding="utf-8"))
                if not isinstance(actual, dict):
                    actual = {}
            except Exception:
                actual = {}
        if "permission" in actual and "permissions" in actual:
            return str(destino)
        # La politica de JARVIS se MERGEA con la del senor: si el senor ha
        # puesto algo, se respeta; si no, se pone lo nuestro.
        permiso = politica_permisos(solo_lectura, confirmar)["permission"]
        previo = actual.get("permission")
        if isinstance(previo, dict):
            mezclado = dict(previo)
            for clave, valor in permiso.items():
                mezclado.setdefault(clave, valor)
            actual["permission"] = mezclado
        else:
            actual.setdefault("permission", permiso)
        actual.setdefault("$schema", "https://opencode.ai/config.json")

        # El guardian del shell: la lista negra de OpenCode se salta con
        # `sh -c "curl ..."`, asi que el comando pasa por un guardian de
        # verdad antes de ejecutarse.
        guard = _guard_wrapper(carpeta)
        if guard:
            actual["shell"] = guard
            try:
                (base / ".jarvis-shell-guard.json").write_text(
                    json.dumps(
                        {"binarios": list(COMANDOS_NEGADOS)},
                        indent=2,
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "opencode_cli.py.modulo")

        destino.write_text(
            json.dumps(actual, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return str(destino)
    except Exception:
        return ""


# --------------------------------------------------------------------------- #
# El comando
# --------------------------------------------------------------------------- #
def construir_comando(
    cli: str,
    prompt: str,
    workdir: str = "",
    modelo: str = "",
    sesion: str = "",
    server: str = "",
    usuario: str = "",
    password: str = "",
    agente: str = "",
    auto: bool = False,
) -> list:
    """El comando del CLI, valido para la version que haya instalada.

    `auto` es el flag que auto-aprueba los permisos. NO se usa: la politica
    de `escribir_politica` es la que manda. Se deja el parametro por si
    alguien lo necesita a proposito.
    """
    flags = flags_run_seguros(cli)
    cmd = [cli, "run", "--format", "json"]
    if modelo:
        cmd += ["-m", modelo]
    if auto and "--auto" in flags:
        cmd.append("--auto")
    if agente and "--agent" in flags:
        cmd += ["--agent", agente]
    if sesion and "--session" in flags:
        cmd += ["-s", sesion]
    # Conectarse a un servidor: v1 `--attach`, v2 `--server`.
    if server:
        if "--attach" in flags:
            cmd += ["--attach", server]
        elif "--server" in flags:
            cmd += ["--server", server]
    if usuario and "-u" in flags:
        cmd += ["-u", usuario]
    if password and "-p" in flags:
        cmd += ["-p", password]
    # El directorio: v1 lo tiene como flag, v2 no (es la carpeta del
    # proceso). Se pone solo si el CLI lo admite.
    if workdir and "--dir" in flags:
        cmd += ["--dir", workdir]
    cmd.append(prompt)
    return cmd


def nota_compatibilidad() -> str:
    """Lo que hay que saber de la version instalada, en una linea."""
    v = version()
    if not v:
        return "no se pudo saber la version de OpenCode"
    mayor = 0
    try:
        mayor = int(v.split(".")[0])
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "opencode_cli.py.modulo")
    if mayor >= 2:
        return (
            f"OpenCode v{v}: el directorio es la carpeta de trabajo, "
            "no hay flag --dir, y el servidor se conecta con --server"
        )
    return f"OpenCode v{v}: admite --dir y --attach"
