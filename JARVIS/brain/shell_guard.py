"""El guardian del shell: lo que el agente puede ejecutar de verdad.

POR QUE HACE FALTA
------------------
OpenCode tiene un sistema de permisos (`permission.bash`) que JARVIS ya
escribe. Pero se comprobó a mano que NO sirve para esto:

    $ opencode run "ejecuta curl https://example.com"

con la politica `{"bash": {"*": "allow", "curl *": "deny"}}` -> el `curl` se
ejecuta. Motivo: el permiso se compara como PREFIJO del comando, y el agente
no ejecuto `curl ...` sino `bash -c "curl ..."`. El patron no encaja y
OpenCode lo deja pasar.

O sea: la lista negra de OpenCode es adorno. Un agente (o una pagina
inyectada) que enclose el comando en un `sh -c` se la salta entera.

QUE HACE ESTE
-------------
OpenCode deja configurar que interprete usa para el shell (`"shell"` en el
config). Si se le pone este fichero, TODOS los comandos del agente pasan
por aqui antes de ejecutarse. Y aqui no hay patrones de prefijo: se mira
el comando DESCOMPONIDO, dentro y fuera de comillas y de `bash -c`.

Lo que se veta:
  - binarios que se llevan lo que hay o rompen la maquina (rm, curl, ssh,
    sudo, powershell, docker, ...),
  - subcomandos concretos de git, pip y npm (push, reset --hard, publish),
  - y ademas se apunta en un log cada comando que se ejecuta, para que el
    panel pueda ENSENAR lo que hizo el agente en vez de suponerlo.

USO
---
    python shell_guard.py -c "el comando del agente"

Se ejecuta como el interprete de shell de OpenCode: el formato es el de
un shell normal (`-c`, y se acepta `-lc`, `-ic`).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

# Para registrar los fallos que se tragan a proposito.
from jaula import INTERPRETES, _ruta_libre

# Argumentos que introducen codigo inline de un interprete.
# Cuando el agente ejecuta `python -c "..."` o `node -e "..."`, el guardia
# no puede confiar en que el primer token sea un escritor de ficheros: el
# interprete es legitimo, pero el codigo que lleva dentro puede escribir
# donde le plazca. Por eso se escanea el codigo inline en busca de rutas
# de escritura fuera de las zonas permitidas.
INTERPRETE_CODE_ARGS = ("-c", "-e", "--eval", "/c")

# Literales de cadena que parecen rutas de archivo dentro de codigo inline.
# Caza rutas absolutas Unix (/.../...), Windows (C:\... o C:/...), home (~)
# y rutas relativas (./... o ../...).
_RUTA_LITERAL = re.compile(
    r'(["\'])((?:/[^\s"\']*)|(?:[A-Za-z]:[\\/][^\s"\']*)|'
    r'(?:~[^\s"\']*)|(?:\.\.?[/\\][^\s"\']*))\1'
)


def _extraer_codigo_inline(trozo: str) -> str:
    """Si el trozo es `python -c "codigo"` o similar, devuelve el codigo."""
    try:
        partes = shlex.split(trozo, posix=False)
    except Exception:
        partes = trozo.split()
    if not partes:
        return ""
    base = os.path.basename(partes[0]).lower()
    base = base.removesuffix(".exe")
    if base not in INTERPRETES:
        return ""
    for i, p in enumerate(partes[1:], start=1):
        limpio = p.strip().strip("\"'")
        if limpio in INTERPRETE_CODE_ARGS and i + 1 < len(partes):
            return partes[i + 1]
        if limpio.startswith("-c") and len(limpio) > 2:
            return limpio[2:]
    return ""


def _rutas_en_codigo(codigo: str) -> list:
    """Extrae literales de cadena que parecen rutas de archivo."""
    rutas = []
    for m in _RUTA_LITERAL.finditer(codigo):
        rutas.append(m.group(2))
    return rutas


# Binarios que no se ejecutan ni dentro de la carpeta del agente.
#
# OJO: los INTERPRETES (bash, sh, python, node) NO estan aqui, y a proposito:
# el agente los necesita para trabajar (correr sus tests, su codigo) y
# prohibirlos lo dejaria manco. Lo que se busca es el comando PELIGROSO,
# este en la primera posicion o escondido dentro de un `sh -c "..."`. Eso
# lo caza el rastreo de todos los trozos y el patron de palabras.
BINARIOS_VETADOS = {
    # Borrar cosas
    "rm",
    "rmdir",
    "del",
    "erase",
    "unlink",
    "shred",
    # Sacar cosas de aqui
    "curl",
    "wget",
    "scp",
    "sftp",
    "ftp",
    "nc",
    "ncat",
    "netcat",
    "telnet",
    "rsync",
    # Subir de nivel
    "sudo",
    "su",
    "doas",
    "runas",
    "chmod",
    "chown",
    "chgrp",
    "setfacl",
    # Romper el sistema
    "mkfs",
    "dd",
    "fdisk",
    "parted",
    "diskpart",
    "format",
    "shutdown",
    "reboot",
    "halt",
    "poweroff",
    "bcdedit",
    "cipher",
    "netsh",
    # Tocar el registro y el sistema de Windows
    "reg",
    "regedit",
    "reged",
    "takeown",
    "icacls",
    # Controlar otras maquinas
    "docker",
    "podman",
    "kubectl",
    "helm",
    "terraform",
    "ansible",
    "vagrant",
    "libvirt",
    # Lanzar otro interprete de powershell es la via clasica de saltarse
    # una regla. El shell de OpenCode en Windows YA es PowerShell (y no
    # lleva la palabra "powershell" en el comando), asi que vetar el
    # binario explicito no le quita nada util.
    "powershell",
    "powershell.exe",
    "pwsh",
    "cmd",
    "cmd.exe",
}

# Subcomandos vetados de programas que en si son legitimos.
SUBCOMANDOS_VETADOS = {
    "git": {"push", "clean", "filter-branch", "update-ref", "gc"},
    "pip": {"uninstall"},
    "pip3": {"uninstall"},
    "npm": {"publish", "unpublish"},
    "docker": {"system"},
    "kubectl": {"delete", "drain", "cordon"},
}

# Palabras sueltas que delatan un comando peligroso dentro de un `sh -c`.
PATRONES_PELIGROSOS = re.compile(
    r"(?i)(^|[\s;&|(`\"'])("
    r"rm\s+-[a-z]*[rf]|rm\s+-[a-z]*[a-z]*[rf]|"
    r"curl\s|wget\s|"
    r"invoke-webrequest|invoke-expression|iex\s|"
    r"downloadstring|"
    r"remove-item\b|"
    r"format-volume|"
    r"mkfs|"
    r"dd\s+if=|"
    r"chmod\s+777|chown\s+root"
    r")"
)

RAIZ = Path(__file__).resolve().parent
FICHERO_LISTA = ".jarvis-shell-guard.json"
FICHERO_LOG = ".jarvis-shell-guard.log"


def _cargar_lista(carpeta: str) -> dict:
    """La lista negra que JARVIS escribio junto al config."""
    try:
        p = Path(carpeta) / FICHERO_LISTA
        if p.is_file():
            datos = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(datos, dict):
                return datos
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "shell_guard.py.modulo")
    return {}


def _trozos(comando: str) -> list:
    """El comando, descompuesto en trozos que se pueden mirar.

    Se separan por `;`, `&&`, `||`, `|`, saltos de linea y por comillas,
    para que un `sh -c "curl ..."` no se esconda dentro de un trozo.
    """
    trozos = []
    texto = str(comando or "")
    for parte in re.split(r"[;\n]|&&|\|\|", texto):
        parte = parte.strip()
        if parte:
            trozos.append(parte)
    # Y lo que va dentro de comillas, por si va escondido.
    for quoted in re.findall(r"[\"']([^\"']{2,})[\"']", texto):
        quoted = quoted.strip()
        if quoted:
            for parte in re.split(r"[;\n]|&&|\|\|", quoted):
                parte = parte.strip()
                if parte:
                    trozos.append(parte)
    return trozos


def _vetar(trozo: str, lista: dict) -> str:
    """Por que esta vetado este trozo. "" si no lo esta."""
    binarios_extra = {str(b).lower() for b in (lista.get("binarios") or [])}
    vetados = BINARIOS_VETADOS | binarios_extra

    try:
        partes = shlex.split(trozo, posix=False)
    except Exception:
        partes = trozo.split()

    tokens = []
    for parte in partes:
        limpio = parte.strip().strip("\"'")
        if limpio:
            tokens.append(limpio)

    # Se mira TODOS los tokens, no solo el primero: un `sh -c "curl ..."`
    # esconde el curl en el segundo token.
    for token in tokens:
        base = os.path.basename(token).lower()
        base = base.removesuffix(".exe")
        if base in vetados:
            return f"el binario '{base}' esta vetado"

    # Y los subcomandos vetados de programas que en si son legitimos.
    for i, token in enumerate(tokens):
        base = os.path.basename(token).lower()
        base = base.removesuffix(".exe")
        sub = SUBCOMANDOS_VETADOS.get(base)
        if sub and i + 1 < len(tokens):
            s = os.path.basename(tokens[i + 1]).lower()
            if s in sub:
                return f"'{base} {s}' esta vetado"

    # Y el patron de palabras peligrosas, por si el comando va encadenado.
    m = PATRONES_PELIGROSOS.search(trozo)
    if m:
        return f"el comando contiene '{m.group(2).strip()}', que esta vetado"
    return ""


def _anotar(carpeta: str, comando: str, motivo: str) -> None:
    """Dejar constancia de lo que se ha ejecutado (o se ha parado)."""
    try:
        import time as _t

        registro = {
            "quando": _t.strftime("%Y-%m-%d %H:%M:%S"),
            "comando": str(comando)[:2000],
            "motivo": motivo,
            "cwd": carpeta,
        }
        with open(Path(carpeta) / FICHERO_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "shell_guard.py.modulo")


def main(argv: list) -> int:
    # Formato de shell: `-c "comando"`, `-lc`, `-ic`.
    comando = ""
    for i, a in enumerate(argv):
        if a in ("-c", "-lc", "-ic", "/c", "/C") and i + 1 < len(argv):
            comando = argv[i + 1]
            break
    if not comando:
        # Sin `-c`: no hay nada que hacer.
        return 0

    carpeta = os.getcwd()
    lista = _cargar_lista(carpeta)

    # La jaula: que el agente no escriba FUERA de su carpeta.
    #
    # Medido antes de esto: con la herramienta `write` de OpenCode no
    # podia (la politica `external_directory: deny` lo para), pero con el
    # SHELL si: el agente escribio `/data/por-shell-2.txt`, dentro de la
    # carpeta de datos de JARVIS, al lado de `jarvis.db` y `keys.env`.
    from jaula import _veto_por_escritura

    for trozo in _trozos(comando):
        motivo = _vetar(trozo, lista)
        if not motivo:
            motivo = _veto_por_escritura(trozo, carpeta)
        if not motivo:
            # Nuevo (Problema #2 crítico): el interprete puede escribir
            # ficheros desde codigo inline sin que el primer token sea un
            # escritor. Se escanea el codigo tras `-c` / `-e` / `--eval`.
            codigo = _extraer_codigo_inline(trozo)
            if codigo:
                for ruta in _rutas_en_codigo(codigo):
                    if not _ruta_libre(ruta):
                        motivo = f"codigo inline escribe fuera de rutas libres: {ruta}"
                        break
        if motivo:
            _anotar(carpeta, comando, f"VETADO: {motivo}")
            print(f"JARVIS: comando BLOQUEADO por la politica de permisos ({motivo}).")
            print(f"        comando: {str(comando)[:300]}")
            print(
                "        No lo intentes de otra forma: si hace falta, "
                "pregunta al senor."
            )
            # Codigo 1 y no 126: OpenCode traduce el 126 a un error generico
            # de permisos y el modelo no ve POR QUE se ha parado. Con el 1,
            # este aviso llega al modelo y puede buscar otra via.
            return 1

    _anotar(carpeta, comando, "ejecutado")
    # Si el sistema tiene bubblewrap, el comando corre DENTRO de una jaula
    # de verdad: el sistema entero en solo lectura y la carpeta del agente
    # como unica zona escribible. Ahi no es una regla que se comprueba
    # despues: es el kernel, y no hay forma de saltarselo desde dentro.
    try:
        from jaula import _orden_bwrap, jaula_de_kernel
    except Exception:
        jaula_de_kernel = lambda: False
        _orden_bwrap = None
    try:
        # OJO: se pregunta si la jaula del KERNEL funciona de verdad, no si
        # el binario esta. Bubblewrap puede estar instalado y no poder crear
        # el espacio de nombres (el perfil de seccomp de Docker lo bloquea).
        # Si se le preguntara solo por el binario, TODOS los comandos del
        # agente fallarian, porque bwrap se negaria a arrancar.
        if jaula_de_kernel() and _orden_bwrap:
            r = subprocess.run(
                _orden_bwrap(comando, carpeta),
                cwd=carpeta,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=600,
                check=False,
            )
        else:
            r = subprocess.run(
                comando,
                shell=True,
                cwd=carpeta,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=600,
                check=False,
            )
    except subprocess.TimeoutExpired:
        print("JARVIS: el comando se paso de tiempo.")
        return 124
    except Exception as exc:
        print(f"JARVIS: no se pudo ejecutar el comando: {exc}")
        return 127
    if r.stdout:
        sys.stdout.write(r.stdout)
    if r.stderr:
        sys.stderr.write(r.stderr)
    return r.returncode


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:
        # Si el guardian se cae, el comando NO se ejecuta: ejecutarlo sin
        # revisar seria saltarse justo la proteccion. Codigo 1, como los vetos,
        # para que el modelo vea el aviso y pueda buscar otra via.
        print(f"JARVIS: comando BLOQUEADO, el guardian de permisos fallo ({exc}).")
        sys.exit(1)
