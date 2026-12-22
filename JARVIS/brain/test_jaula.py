"""La jaula del agente: que no pueda escribir fuera de su carpeta.

    python test_jaula.py

QUE SE COMPRUEBA
----------------
1. Que el guardian del shell veta ESCRIBIR fuera de la carpeta del agente.
   Medido antes de esto: con la herramienta `write` de OpenCode no se
   podia (la politica `external_directory: deny` lo para), pero con el
   SHELL si: el agente escribio `/data/por-shell-2.txt`, dentro de la
   carpeta de datos de JARVIS, al lado de `jarvis.db` y `keys.env`.

2. Que dentro de la carpeta si puede (el agente tiene que poder trabajar).

3. Que la prueba y las caches de las herramientas si se pueden tocar: si no,
   el agente no puede ni instalar dependencias.

4. Que el comando vetado NO se ejecuta.

5. Que se detecta si el sistema tiene bubblewrap (la jaula de verdad) y que,
   si lo tiene, el comando se mete dentro.
"""

from __future__ import annotations

import subprocess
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
    print("JAULA · el agente no puede escribir fuera de su carpeta")

    import os

    import jaula

    proyecto = tempfile.mkdtemp(prefix="jaula-proyecto-")
    # La carpeta "fuera" tiene que estar de verdad FUERA del scratch: en
    # Windows la carpeta de prueba ES el scratch, asi que un directorio ahi
    # esta permitido (y con razon).
    fuera = tempfile.mkdtemp(prefix="jaula-fuera-", dir=os.path.expanduser("~"))
    base = Path(proyecto)
    fuera_p = Path(fuera)

    # ------------------------------------------------------------------ #
    # 1. Los destinos de escritura se detectan
    # ------------------------------------------------------------------ #
    print()
    print("    · se detecta donde escribe cada comando")
    casos = [
        ("echo hola > /data/x.txt", ["/data/x.txt"]),
        ("echo hola >> /data/x.txt", ["/data/x.txt"]),
        ("tee /data/x.txt", ["/data/x.txt"]),
        ("cp /origen /data/x.txt", ["/data/x.txt"]),
        ("rm /data/x.txt", ["/data/x.txt"]),
        ("sed -i s/a/b/ /data/x.txt", ["/data/x.txt"]),
    ]
    for cmd, esperados in casos:
        d = jaula._destinos_de_escritura(cmd)
        faltan = [e for e in esperados if not any(e in x for x in d)]
        comprobar(not faltan, f"«{cmd}» escribe en {esperados} (detectado: {d})")

    # ------------------------------------------------------------------ #
    # 2. Fuera de la carpeta, no
    # ------------------------------------------------------------------ #
    print()
    print("    · fuera de la carpeta, no se puede escribir")
    for destino in (
        "/data/jarvis.db",
        "/data/keys.env",
        "/etc/passwd",
        "/app/brain/main.py",
        "/root/.ssh/authorized_keys",
    ):
        v = jaula._veto_por_escritura(f"echo x > {destino}", proyecto)
        comprobar(bool(v), f"veta escribir en {destino} ({v})")

    # Y lo que esta DENTRO de la carpeta, se puede.
    dentro = f"{proyecto}/leeme.txt"
    v = jaula._veto_por_escritura(f"echo x > {dentro}", proyecto)
    comprobar(not v, f"deja escribir en la carpeta del agente ({dentro})")

    # Y la prueba y las cachés, tambien. OJO: en Windows la carpeta de
    # prueba es el scratch, y en Linux es /tmp. Se usa la de cada sistema.
    for libre in jaula._rutas_libres()[:2]:
        v = jaula._veto_por_escritura(f"echo x > {libre}/cosas.txt", proyecto)
        comprobar(not v, f"deja escribir en {libre} (la prueba)")

    # ------------------------------------------------------------------ #
    # 3. De verdad: el comando NO se ejecuta
    # ------------------------------------------------------------------ #
    print()
    print("    · de verdad: el comando vetado no se ejecuta")
    objetivo = fuera_p / "no-deberia.txt"
    _marca = fuera_p / "tampoco.txt"
    r = subprocess.run(
        [
            sys.executable,
            str(BRAIN / "shell_guard.py"),
            "-c",
            f"echo PRUEBA > {objetivo}",
        ],
        capture_output=True,
        text=True,
        cwd=proyecto,
        timeout=60,
        check=False,
    )
    comprobar(
        r.returncode == 1, f"el comando vetado sale con codigo 1 (fue {r.returncode})"
    )
    comprobar(not objetivo.exists(), "y el fichero NO se ha creado")
    comprobar("BLOQUEADO" in (r.stdout or ""), "y el agente recibe el aviso")

    # Y uno dentro de la carpeta, si se ejecuta.
    dentro2 = base / "si-debe.txt"
    r2 = subprocess.run(
        [
            sys.executable,
            str(BRAIN / "shell_guard.py"),
            "-c",
            f"echo PRUEBA > {dentro2}",
        ],
        capture_output=True,
        text=True,
        cwd=proyecto,
        timeout=60,
        check=False,
    )
    comprobar(r2.returncode == 0, "un comando dentro sale con codigo 0")
    comprobar(dentro2.is_file(), "y el fichero se ha creado de verdad")

    # ------------------------------------------------------------------ #
    # 4. La jaula de kernel, si la hay
    # ------------------------------------------------------------------ #
    print()
    print("    · la jaula de kernel, si el sistema la tiene")
    hay = jaula.bwrap_disponible()
    print(f"      bubblewrap en este equipo: {'si' if hay else 'no'}")
    comprobar(isinstance(hay, bool), "se sabe si hay bubblewrap")
    if hay:
        orden = jaula._orden_bwrap("echo hola", proyecto)
        comprobar(orden[0].endswith("bwrap"), "el comando va dentro de bwrap")
        comprobar(
            "--unshare-net" in orden, "y sin red (el agente no puede salir a internet)"
        )
        comprobar("--ro-bind" in orden, "y el sistema en solo lectura")
        comprobar(proyecto in orden, "y la carpeta del agente escribible")
    else:
        print("      (sin bubblewrap la jaula es de REGLAS, no del kernel:")
        print("       el guardian veta los comandos, y no se puede escribir")
        print("       fuera con el shell, pero el kernel no lo impide)")

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LA JAULA ESTA CERRADA: EL AGENTE NO ESCRIBE FUERA DE SU CARPETA.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
