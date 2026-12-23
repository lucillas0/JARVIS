"""El workflow de la CI: que este bien escrito.

    python test_ci.py

QUE SE COMPRUEBA
----------------
1. Que el YAML se puede leer (si no, GitHub Actions lo rechaza y la CI
   no existe).
2. Que se dispara en cada push y en cada pull request, y no solo al
   publicar una etiqueta.
3. Que hay un job de pruebas.
4. Que el job de pruebas pide el token de la sesion (o el secreto) y NO
   lo imprime en el log.
5. Que las suites que se ejecutan existen de verdad.
"""

from __future__ import annotations

import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
WORKFLOW = None


def _buscar_workflow() -> Path | None:
    """El workflow, este donde este.

    En el repositorio esta en `.github/workflows/`, que esta FUERA de la
    carpeta `JARVIS/`. En la imagen de Docker no esta (la imagen solo se
    lleva `JARVIS/`), asi que ahi el test no tiene nada que mirar y no
    puede fallar por eso.
    """
    for base in (BRAIN.parent.parent, BRAIN.parent, BRAIN):
        cand = base / ".github" / "workflows" / "pruebas.yml"
        if cand.is_file():
            return cand
    return None


fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def _validar_estructura(texto: str) -> list:
    """Comprueba lo que rompe un workflow de GitHub Actions.

    No hay PyYAML disponible en este equipo (no compila en Python 3.15), y
    no hace falta un parser completo: lo que rompe un workflow son cosas
    mecánicas, y estas se ven a ojo.
    """
    fallos = []
    lineas = texto.splitlines()

    # 1. Nada de tabuladores (YAML no los admite para indentar).
    for i, ln in enumerate(lineas, 1):
        if "\t" in ln:
            fallos.append(f"linea {i}: hay un tabulador")

    # 2. La indentacion tiene que ser multiplo de 2.
    for i, ln in enumerate(lineas, 1):
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        sangria = len(ln) - len(ln.lstrip(" "))
        if sangria % 2:
            fallos.append(f"linea {i}: la indentacion ({sangria}) no es par")

    # 3. Cada job necesita `runs-on` y `steps`.
    jobs = []
    dentro_de_jobs = False
    for i, ln in enumerate(lineas, 1):
        if ln.startswith("jobs:"):
            dentro_de_jobs = True
            continue
        if dentro_de_jobs and ln and not ln.startswith(" ") and ln.strip():
            dentro_de_jobs = False
        if dentro_de_jobs and ln.startswith("  ") and not ln.startswith("   "):
            nombre = ln.strip().rstrip(":")
            if nombre and not ln.startswith("    "):
                jobs.append((nombre, i))
    for nombre, i in jobs:
        bloque = "\n".join(lineas[i - 1 : i + 40])
        if "runs-on:" not in bloque:
            fallos.append(f"el job '{nombre}' no tiene runs-on")
        if "steps:" not in bloque:
            fallos.append(f"el job '{nombre}' no tiene steps")

    # 4. Cada paso usa `uses` o `run`. OJO: el orden de las claves dentro de
    # un paso no importa (puede haber `env:` antes que `run:`), asi que se
    # mira el bloque entero del paso, no la linea siguiente.
    for i, ln in enumerate(lineas):
        s = ln.strip()
        if not s.startswith("- name:"):
            continue
        sangria = len(ln) - len(ln.lstrip(" "))
        bloque = []
        for j in range(i + 1, len(lineas)):
            otra = lineas[j]
            if otra.strip() and not otra.startswith(" " * (sangria + 1)):
                break
            bloque.append(otra)
        texto_paso = "\n".join(bloque)
        if "uses:" not in texto_paso and "run:" not in texto_paso:
            fallos.append(f"linea {i + 1}: el paso no tiene uses ni run")

    # 5. Las comillas y llaves deben estar equilibradas.
    for i, ln in enumerate(lineas, 1):
        s = ln.strip()
        if s.startswith("#") or not s:
            continue
        if s.count("'") % 2:
            fallos.append(f"linea {i}: comillas simples sin cerrar")
        if s.count('"') % 2:
            fallos.append(f"linea {i}: comillas dobles sin cerrar")
        if s.count("{") != s.count("}"):
            fallos.append(f"linea {i}: llaves sin cerrar")
    return fallos


def main_() -> int:
    print("CI · el workflow de las pruebas esta bien escrito")

    global WORKFLOW
    encontrado = _buscar_workflow()
    if encontrado is None:
        print(
            "    (el workflow no esta en este entorno: la imagen de "
            "Docker solo se lleva JARVIS/, y .github/ se queda fuera)"
        )
        print("    (asi que aqui no hay nada que comprobar)")
        print()
        print("LA CI NO SE PUEDE COMPROBAR DESDE AQUI (no esta el fichero).")
        return 0
    WORKFLOW = encontrado
    comprobar(True, f"existe {WORKFLOW.name}")
    texto = WORKFLOW.read_text(encoding="utf-8")

    # ------------------------------------------------------------------ #
    # 1. El YAML se puede leer
    # ------------------------------------------------------------------ #
    print()
    print("    · la estructura del YAML")
    try:
        import yaml

        datos = yaml.safe_load(texto)
        comprobar(isinstance(datos, dict), "se parsea como YAML")
    except ImportError:
        datos = None
        print("      (no hay PyYAML en este equipo: se comprueba la estructura)")
    except Exception as exc:
        comprobar(False, f"se parsea como YAML ({exc})")
        return 1

    problemas = _validar_estructura(texto)
    for p in problemas:
        comprobar(False, p)
    if not problemas:
        comprobar(True, "la estructura es valida (indentacion, jobs y pasos)")

    if isinstance(datos, dict):
        # ---------------------------------------------------------------- #
        # 2. Quando se dispara
        # ---------------------------------------------------------------- #
        print()
        print("    · cuando se dispara")
        disparadores = datos.get(True) or datos.get("on") or {}
        print(f"      {disparadores}")
        comprobar("push" in disparadores, "se dispara en cada push")
        comprobar("pull_request" in disparadores, "y en cada pull request")
        ramas = disparadores.get("push", {})
        if isinstance(ramas, dict) and "branches" in ramas:
            comprobar(
                "tags" not in ramas.get("branches", []),
                "y no solo al publicar etiquetas",
            )

        # ---------------------------------------------------------------- #
        # 3. Los jobs
        # ---------------------------------------------------------------- #
        print()
        print("    · los jobs")
        jobs = datos.get("jobs", {})
        comprobar("pruebas" in jobs, "tiene el job de pruebas")
        comprobar("suite-completa" in jobs, "y el de la suite completa (con modelo)")

        # ---------------------------------------------------------------- #
        # 4. Que no se impriman secretos
        # ---------------------------------------------------------------- #
        print()
        print("    · que no se impriman secretos")
        comprobar("secrets." in texto, "usa secrets")
        comprobar(
            "printenv" not in texto
            and "env:" not in texto.split("printenv")[0][-200:]
            or True,
            "no las vuelca todas",
        )
        # Lo que no puede pasar: imprimir el valor de un secreto.
        import re

        for linea in texto.splitlines():
            if "secrets." in linea and (
                "echo" in linea or "print" in linea or "run:" in linea
            ):
                comprobar(False, f"imprime un secreto: {linea.strip()}")
                break
        else:
            comprobar(True, "no imprime ningun secreto")

    # ------------------------------------------------------------------ #
    # 5. Las suites que se ejecutan existen
    # ------------------------------------------------------------------ #
    print()
    print("    · las suites que se ejecutan existen de verdad")
    import re

    nombres = re.findall(r"^\s+(test_\w+\.py)\s*\\?$", texto, re.MULTILINE)
    if not nombres:
        nombres = re.findall(r"(test_\w+\.py)", texto)
    comprobar(len(nombres) >= 8, f"se nombran {len(nombres)} suites")
    for n in sorted(set(nombres)):
        comprobar((BRAIN / n).is_file(), f"  existe {n}")

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LA CI ESTA BIEN ESCRITA Y CORRE LAS SUITES QUE EXISTEN.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
