"""Que ningun modulo use un nombre que no ha importado.

    python test_nombres.py

POR QUE
-------
En Python, un nombre que no se ha importado no falla hasta que se USA y
se ejecuta esa linea. Con un `if os.name == "nt"` al lado, el `sys.platform`
de la otra rama no se mira nunca en Windows, y el bug pasa inadvertido
hasta que el fichero se ejecuta en Linux.

EL CASO REAL
------------
`tools/system_tools.py` usaba `sys.platform` sin haber hecho `import sys`.
En Windows no reventaba (la rama del "nt" cortocircuita). En el
contenedor, si: NameError, y como las herramientas se registran al
arrancar, el contenedor se caia.

Y el escaner tambien encontro dos mas: un `Path(p)` en tiempo de ejecucion
sin el import, y un `Optional[...]` en una anotacion.

Que ademas avise de los falsos positivos que se puede (los `__file__`, que
son globales del modulo) para no marear.
"""

from __future__ import annotations

import ast
import builtins
import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

fallos: list = []

# Los que el modulo da, y que no hay que buscar.
GLOBALES_MODULO = {
    "__file__",
    "__name__",
    "__doc__",
    "__package__",
    "__loader__",
    "__spec__",
    "__builtins__",
    "__debug__",
}


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def _no_definidos_de(ruta: Path) -> dict:
    """Los nombres que se LEEN y no estan definidos ni importados."""
    try:
        src = ruta.read_text(encoding="utf-8")
        arbol = ast.parse(src)
    except Exception as exc:
        return {"__error__": str(exc)}

    definidos = set(dir(builtins)) | GLOBALES_MODULO
    for nodo in ast.walk(arbol):
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            definidos.add(nodo.name)
        elif isinstance(nodo, ast.Name) and isinstance(nodo.ctx, ast.Store):
            definidos.add(nodo.id)
        elif isinstance(nodo, ast.arg):
            definidos.add(nodo.arg)
        elif isinstance(nodo, ast.alias):
            definidos.add((nodo.asname or nodo.name).split(".")[0])
        elif isinstance(nodo, ast.ExceptHandler) and nodo.name:
            definidos.add(nodo.name)
        elif isinstance(nodo, (ast.Global, ast.Nonlocal)):
            definidos.update(nodo.names)
        elif isinstance(nodo, ast.comprehension):
            for x in ast.walk(nodo.target):
                if isinstance(x, ast.Name):
                    definidos.add(x.id)
        elif isinstance(nodo, ast.withitem) and nodo.optional_vars is not None:
            for x in ast.walk(nodo.optional_vars):
                if isinstance(x, ast.Name):
                    definidos.add(x.id)

    leidos: dict = {}
    for nodo in ast.walk(arbol):
        if (
            isinstance(nodo, ast.Name)
            and isinstance(nodo.ctx, ast.Load)
            and nodo.id not in definidos
        ):
            leidos.setdefault(nodo.id, nodo.lineno)
    return leidos


def main_() -> int:
    print("NOMBRES · nada se usa sin haberlo importado")

    modulos = [
        p
        for p in sorted(BRAIN.rglob("*.py"))
        if "__pycache__" not in str(p)
        and not p.name.startswith("test_")
        and p.name != "__init__.py"
    ]

    print(f"    · {len(modulos)} modulos mirados")
    problematicos = []
    for ruta in modulos:
        hallados = _no_definidos_de(ruta)
        if "__error__" in hallados:
            print(f"      (no se pudo analizar {ruta.name}: {hallados['__error__']})")
            continue
        for nombre, linea in sorted(hallados.items()):
            problematicos.append(
                f"{ruta.relative_to(BRAIN).as_posix()}:{linea} "
                f"usa «{nombre}» sin importarlo"
            )

    for p in problematicos[:20]:
        print(f"      {p}")
    comprobar(
        not problematicos,
        f"ningun modulo usa un nombre sin importar ({len(problematicos)} problemas)",
    )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("TODOS LOS NOMBRES ESTAN DEFINIDOS.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
