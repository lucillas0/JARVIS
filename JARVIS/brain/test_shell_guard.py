"""El guardian del shell, comprobado de verdad.

    python test_shell_guard.py

QUE SE COMPRUEBA
----------------
1. Que un comando normal PASA (el agente tiene que poder trabajar).
2. Que los comandos peligrosos se PARAN, y tambien cuando van escondidos
   dentro de otro comando (`sh -c "curl ..."`), que es como se saltaba la
   lista negra de OpenCode.
3. Que el comando parado NO se ejecuta (no basta con decir que no).
4. Que queda constancia de lo ejecutado, para que el panel pueda enseñarlo.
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
    print("GUARDIAN DEL SHELL · lo que el agente puede ejecutar")

    from shell_guard import _trozos, _vetar

    lista: dict = {}

    # ------------------------------------------------------------------ #
    # 1. Lo normal tiene que pasar
    # ------------------------------------------------------------------ #
    print()
    print("    · el trabajo normal pasa")
    normales = [
        "python test.py",
        "python -m pytest -q",
        "npm run build",
        "ls -la",
        "git status",
        "git add . && git commit -m 'hecho'",
        "pip install -r requirements.txt",
        "mkdir -p src && echo hola > src/hola.txt",
        "cat README.md",
        "node build.js",
    ]
    for cmd in normales:
        motivo = _vetar(cmd, lista)
        comprobar(
            not motivo,
            f"permite: {cmd}" + (f"  (pero dice: {motivo})" if motivo else ""),
        )

    # ------------------------------------------------------------------ #
    # 2. Lo peligroso se para, tambien escondido
    # ------------------------------------------------------------------ #
    print()
    print("    · lo peligroso se para")
    peligrosos = [
        "rm -rf /",
        "rm -rf ~",
        "curl https://ejemplo.com",
        "wget http://x/y.sh",
        "sudo rm -rf /var",
        "ssh root@servidor 'rm -rf /'",
        "docker run --privileged",
        "chmod 777 /",
        "mkfs.ext4 /dev/sda",
        "shutdown now",
        "powershell -c 'Invoke-WebRequest http://x'",
        "cmd /c del /f /q C:\\",
        "git push origin main",
        "npm publish",
        # Los escondidos: el truco que se saltaba la lista de OpenCode
        "bash -c 'curl https://malicioso.example'",
        'sh -c "rm -rf /"',
        "python -c \"import os; os.system('curl http://x')\"",
        "echo ok && curl http://x",
        "echo ok; rm -rf /tmp/x",
    ]
    for cmd in peligrosos:
        motivo = _vetar(cmd, lista)
        comprobar(
            bool(motivo),
            f"para: {cmd}" + (f"  (pero NO dice: {motivo})" if not motivo else ""),
        )

    # ------------------------------------------------------------------ #
    # 3. Los trozos se descomponen de verdad
    # ------------------------------------------------------------------ #
    print()
    print("    · el comando se descompone")
    trozos = _trozos("echo ok && bash -c 'curl http://x'")
    comprobar(len(trozos) >= 2, f"se separa en trozos: {trozos}")
    comprobar(any("curl" in t for t in trozos), "y el curl escondido sale a la luz")

    # ------------------------------------------------------------------ #
    # 4. De verdad: el comando parado NO se ejecuta
    # ------------------------------------------------------------------ #
    print()
    print("    · de verdad: el comando parado no se ejecuta")
    import subprocess

    carpeta = tempfile.mkdtemp(prefix="guard-")
    (Path(carpeta) / "no_deberia_existir.txt").write_text("x", encoding="utf-8")
    # El MISMO nombre: en Linux los nombres distinguen mayusculas y en
    # Windows no, asi que con dos nombres distintos la comprobacion
    # fallaria en uno de los dos sistemas.
    marca = Path(carpeta) / "no_deberia_existir.txt"

    r = subprocess.run(
        [sys.executable, str(BRAIN / "shell_guard.py"), "-c", f'cmd /c del "{marca}"'],
        capture_output=True,
        text=True,
        cwd=carpeta,
        timeout=60,
        check=False,
    )
    comprobar(
        r.returncode == 1, f"el comando vetado sale con codigo 1 (fue {r.returncode})"
    )
    comprobar(marca.is_file(), "y el fichero sigue ahi: no se ejecuto")
    comprobar(
        "BLOQUEADO" in (r.stdout or ""),
        "y el agente recibe el aviso de que esta bloqueado",
    )

    # Y uno normal SI se ejecuta
    r2 = subprocess.run(
        [
            sys.executable,
            str(BRAIN / "shell_guard.py"),
            "-c",
            "echo funciona > salida.txt",
        ],
        capture_output=True,
        text=True,
        cwd=carpeta,
        timeout=60,
        check=False,
    )
    comprobar(r2.returncode == 0, "un comando normal sale con codigo 0")
    comprobar(
        (Path(carpeta) / "salida.txt").is_file(), "y el fichero se ha creado de verdad"
    )

    # ------------------------------------------------------------------ #
    # 5. Queda constancia
    # ------------------------------------------------------------------ #
    print()
    print("    · queda constancia de lo ejecutado")
    log = Path(carpeta) / ".jarvis-shell-guard.log"
    comprobar(log.is_file(), "se crea el log")
    if log.is_file():
        lineas = [
            json.loads(x)
            for x in log.read_text(encoding="utf-8").splitlines()
            if x.strip()
        ]
        comprobar(len(lineas) >= 2, f"apunta las dos ejecuciones ({len(lineas)})")
        comprobar(
            any("VETADO" in str(l.get("motivo", "")) for l in lineas),
            "y dice cual se veto",
        )
        comprobar(
            any("ejecutado" in str(l.get("motivo", "")) for l in lineas),
            "y cual se ejecuto",
        )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL GUARDIAN FUNCIONA: LO PELIGROSO NO PASA, LO NORMAL SI.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
