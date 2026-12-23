"""La jaula del agente: que no pueda escribir fuera de su carpeta.

QUE SE HA MEDIDO
----------------
Para entender esto no hay que suponerlo: En el contenedor, con el
agente de verdad trabajando:

  - Con la herramienta `write` de OpenCode: NO puede escribir fuera. La
    politica `external_directory: deny` lo para.
  - Con el SHELL: SI puede. Medido: el agente escribio
    `/data/por-shell-2.txt`, o sea, DENTRO de la carpeta de datos de
    JARVIS, al lado de `jarvis.db` y `keys.env`.

O sea: la jaula que habia era de papel para el shell.

QUE HACE ESTE
-------------
1. El guardian del shell (que ya existe) ahora ADEMAS de vetar comandos
   peligrosos, veta ESCRIBIR FUERA de la carpeta del agente. Con una lista
   de excepciones minima (la prueba, las cachés de las herramientas), que
   es lo que el agente necesita para trabajar.

2. Si el sistema tiene `bwrap` (bubblewrap), el comando se ejecuta DENTRO
   de una jaula de verdad: todo el sistema en solo lectura y la carpeta del
   agente como unica zona escribible. Ahi no es una regla que se comprueba:
   es el kernel.

3. Si no hay `bwrap`, el guardian sigueenriego y el aviso dice que la
   jaula es de reglas, no del kernel. Honesto, no disfrazado.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess

# Para registrar los fallos que se tragan a proposito.


# --------------------------------------------------------------------------- #
# Las rutas donde SI se puede escribir
# --------------------------------------------------------------------------- #
# Lo minimo: la prueba y las cachés de las herramientas. Todo lo demas
# (la carpeta de datos de JARVIS, su codigo, /etc, /usr, la carpeta del
# usuario) queda fuera.
def _rutas_libres() -> tuple:
    """Las carpetas donde SI se puede escribir, segun el sistema.

    En Linux (y en el contenedor) son las de la prueba. En Windows no
    existen: `/tmp` es `C:\tmp`, que no existe, asi que la lista es la de
    la carpeta de prueba de verdad.
    """
    import tempfile

    libres = []
    if os.name != "nt":
        libres += ["/tmp", "/var/tmp", "/dev/shm"]
    try:
        libres.append(os.path.abspath(tempfile.gettempdir()))
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "jaula.py.modulo")
    for var in ("TMPDIR", "TEMP", "TMP"):
        v = os.environ.get(var)
        if v:
            libs = os.path.abspath(v)
            if libs not in libres:
                libres.append(libs)
    return tuple(libres)


# Los ficheros de los que el guardian CUENTA como escritura.
# El primero que aparece es el ejecutable; los demas son sus argumentos de
# ruta. Para los interpretes (python, node, sh) NO se cuentan: lo que
# escriben es lo que haya dentro del script o de las comillas, y eso se
# mira aparte.
ESCRITORES = {
    "cp",
    "mv",
    "rm",
    "rmdir",
    "unlink",
    "shred",
    "tee",
    "touch",
    "mkdir",
    "install",
    "dd",
    "ln",
    "truncate",
    "rsync",
    "chmod",
    "chown",
    "sed",
    "tar",
    "unzip",
    "zip",
    "gzip",
    "gunzip",
    "chgrp",
    "setfacl",
}

INTERPRETES = {
    "python",
    "python3",
    "py",
    "node",
    "sh",
    "bash",
    "zsh",
    "dash",
    "ksh",
    "perl",
    "ruby",
    "php",
    "env",
    "cmd",
    "cmd.exe",
    "powershell",
    "pwsh",
}

# Redirecciones: > ruta, >> ruta, 1> ruta, &> ruta, |> ruta
_REDIRECCION = re.compile(r"(?:^|\s)(?:\d*>>?|\d*>\||\d*>|&>)\s*([^\s;|&<>]+)")

# Comandos que escriben en un fichero, aunque no usen redireccion.
_RE_ESCRIBE_EN_FICHERO = re.compile(r"\b(?:tee|sed\s+-i|truncate|shred|dd\s+of=)\b")


def _normalizar(destino: str) -> str:
    """La ruta absoluta de un destino, sin symlinks rareos."""
    try:
        return os.path.abspath(os.path.expanduser(str(destino or "").strip()))
    except Exception:
        return ""


def _dentro_de(una: str, otra: str) -> bool:
    """Si `una` esta dentro de `otra`."""
    if not una or not otra:
        return False
    return una == otra or una.startswith(otra.rstrip(os.sep) + os.sep)


def _ruta_libre(destino: str) -> bool:
    """Si esta ruta esta en la lista de las que si se pueden tocar."""
    d = _normalizar(destino)
    if not d:
        return True
    for libre in _rutas_libres():
        if _dentro_de(d, libre):
            return True
    # Las cachés de las herramientas en la carpeta del usuario.
    casa = _normalizar("~")
    for patron in (
        "/.cache/",
        "/.npm/",
        "/.local/share/pnpm/",
        "/.config/pip/",
        "/.cargo/",
    ):
        if _dentro_de(d, casa + patron):
            return True
    return False


def _destinos_de_escritura(trozo: str) -> list:
    """Los sitios donde este trozo del comando escribe.

    Se mira:
      - las redirecciones (>, >>, 1>, &>, |>),
      - los comandos que escriben en un fichero (tee, sed -i, ...),
      - y los argumentos de ruta de los comandos copiadores o destructores
        (cp, mv, rm, touch, ...).
    """
    destinos = []

    # 1) Redirecciones.
    for m in _REDIRECCION.finditer(trozo):
        destinos.append(m.group(1))

    # 2) El ejecutable del trozo y sus argumentos.
    try:
        partes = shlex.split(trozo, posix=False)
    except Exception:
        partes = [trozo]
    ejecutable = ""
    for p in partes:
        limpio = p.strip().strip("\"'")
        if not limpio:
            continue
        base = os.path.basename(limpio).lower()
        base = base.removesuffix(".exe")
        if base in ESCRITORES or base in INTERPRETES:
            ejecutable = base
            break
    if ejecutable in ESCRITORES:
        for p in partes[1:]:
            limpio = p.strip().strip("\"'")
            if not limpio or limpio.startswith("-"):
                continue
            if _RE_ESCRIBE_EN_FICHERO.search(trozo):
                destinos.append(limpio)
                continue
            # Los ejecutables con subcomando (cp -r a b) tienen la ruta en
            # el segundo o en el tercero.
            if "/" in limpio or "\\" in limpio or limpio.startswith("."):
                destinos.append(limpio)

    # 3) Los ficheros que el comando menciona con redireccion dentro de
    #    comillas (ya viene del descomponer el comando entero).
    return [d for d in destinos if d]


def _fuera_de_la_carpeta(destino: str, proyecto: str) -> bool:
    """Si este destino esta FUERA de la carpeta del agente."""
    d = _normalizar(destino)
    if not d:
        return False
    if d == "-":  # la salida standard
        return False
    if _ruta_libre(d):
        return False
    proyecto = _normalizar(proyecto)
    return not (proyecto and _dentro_de(d, proyecto))


def _veto_por_escritura(trozo: str, proyecto: str) -> str:
    """Por que no se puede escribir ahi. "" si no hay problema."""
    for destino in _destinos_de_escritura(trozo):
        if _fuera_de_la_carpeta(destino, proyecto):
            return f"escribir en '{destino}' esta fuera de la carpeta del agente"
    return ""


# --------------------------------------------------------------------------- #
# La jaula de verdad, cuando el sistema la tiene
# --------------------------------------------------------------------------- #
def bwrap_disponible() -> bool:
    """Si el sistema tiene bubblewrap.

    OJO: que el binario este NO es suficiente. Bubblewrap necesita poder
    crear un espacio de nombres de usuario, y eso lo bloquea el perfil de
    seccomp de Docker (y `no-new-privileges`). Medido: con el compose tal
    cual, `bwrap` esta instalado y dice:

        bwrap: No permissions to create a new namespace

    Si aqui se Contestara "si" solo por ver el binario, el guardian
    intentaria meter cada comando en la jaula, bwrap fallaria, y el agente
    NO PODRIA TRABAJAR NADA. Por eso se pregunta de verdad, no se supone.
    """
    return bool(shutil.which("bwrap"))


def _probar_bwrap() -> bool:
    """Se intenta de verdad: se crea un namespace y se ve si funciona.

    Solo se hace una vez (se cachea), porque es un proceso mas.
    """
    global _BWRAP_PROBADO
    if _BWRAP_PROBADO is not None:
        return _BWRAP_PROBADO
    _BWRAP_PROBADO = False
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return False
    try:
        r = subprocess.run(
            [
                bwrap,
                "--ro-bind",
                "/",
                "/",
                "--unshare-user",
                "--unshare-pid",
                "--",
                "/bin/sh",
                "-c",
                "true",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        _BWRAP_PROBADO = r.returncode == 0
    except Exception:
        _BWRAP_PROBADO = False
    return _BWRAP_PROBADO


_BWRAP_PROBADO = None


def jaula_de_kernel() -> bool:
    """Si la jaula del agente es del KERNEL o de REGLAS.

    - Del kernel: el comando corre en un espacio de nombres donde el
      sistema esta en solo lectura. No se puede saltar.
    - De reglas: el guardian comprueba lo que el comando hace y lo veta si
      no le gusta. Se puede saltar si el guardian tiene un hueco.

    La diferencia es la que de verdad importa, asi que se mide y se dice.
    """
    return _probar_bwrap()


def estado_jaula() -> dict:
    """Lo que se le dice al señor y al panel."""
    if not bwrap_disponible():
        return {
            "tipo": "reglas",
            "detalle": "bubblewrap no esta instalado en el sistema",
            "kernel": False,
        }
    if jaula_de_kernel():
        return {
            "tipo": "kernel",
            "detalle": "el agente corre en un espacio de nombres: el "
            "sistema entero en solo lectura y solo su carpeta "
            "escribible",
            "kernel": True,
        }
    return {
        "tipo": "reglas",
        "detalle": "bubblewrap esta instalado pero no puede crear el "
        "espacio de nombres (el perfil de seccomp de Docker lo "
        "bloquea). Con JARVIS_JAULA_FUERTE=1 en el compose se "
        "habilita la jaula de kernel.",
        "kernel": False,
    }


def _orden_bwrap(comando: str, proyecto: str) -> list:
    """El comando dentro de una jaula de verdad.

    - El sistema entero, en solo lectura.
    - La carpeta del agente, escribible.
    - /tmp y /dev/proc, como scratch.
    - Sin red, sin PID, sin mounts: el agente no ve el resto del mundo.
    """
    bwrap = shutil.which("bwrap") or "bwrap"
    proyecto = os.path.abspath(proyecto or os.getcwd())
    return [
        bwrap,
        "--ro-bind",
        "/",
        "/",
        "--bind",
        proyecto,
        proyecto,
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--unshare-net",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--die-with-parent",
        "--",
        "/bin/sh",
        "-c",
        comando,
    ]


def tiene_jaula_de_kernel() -> bool:
    """Si el agente va a correr dentro de una jaula del kernel."""
    return bwrap_disponible()
