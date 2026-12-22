"""La estructura del codigo: que no vuelva a ser un monolito.

    python test_estructura.py

QUE SE COMPRUEBA
----------------
1. Que `main.py` no vuelva a ser un fichero gigante. Empezo en 6.692
   lineas; hoy esta en unas 4.800.
2. Que no haya ninguna funcion de mas de 400 lineas. `_handle` eran 1.605
   lineas y era la razon de que main.py no se pudiera revisar.
3. Que las rutas estan en sus propios modulos (camara, WhatsApp,
   microfono) y no en medio de main.py.
4. Que las paginas HTML estan en ficheros de texto y no dentro de un
   modulo de Python.
5. Que el HTML de las paginas no tiene `</script>` sin escapar, que es lo
   que rompia el fichero entero sin que Python dijera nada.
"""

from __future__ import annotations

import ast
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


def main_() -> int:
    print("ESTRUCTURA · el codigo troceado y sin funciones monstruo")

    main_py = BRAIN / "main.py"
    src = main_py.read_text(encoding="utf-8")
    lineas = src.splitlines()
    arbol = ast.parse(src)

    # ------------------------------------------------------------------ #
    # 1. main.py no es un monolito
    # ------------------------------------------------------------------ #
    print()
    print("    · main.py")
    print(f"      {len(lineas)} lineas")
    comprobar(
        len(lineas) < 5200, f"main.py esta por debajo de 5.200 lineas ({len(lineas)})"
    )

    # ------------------------------------------------------------------ #
    # 2. Ninguna funcion gigante
    # ------------------------------------------------------------------ #
    print()
    print("    · ninguna funcion monstruo")
    grandes = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
            tam = (nodo.end_lineno or nodo.lineno) - nodo.lineno + 1
            if tam > 400:
                grandes.append((tam, nodo.name, nodo.lineno))
    grandes.sort(reverse=True)
    for tam, nombre, lin in grandes:
        print(f"      {tam:5} lineas  {nombre} (linea {lin})")
    comprobar(
        not grandes, f"ninguna funcion pasa de 400 lineas ({len(grandes)} la pasan)"
    )

    # ------------------------------------------------------------------ #
    # 3. Las rutas estan en sus modulos
    # ------------------------------------------------------------------ #
    print()
    print("    · las rutas estan en sus modulos")
    for modulo, rutas in (
        (
            "routes_camara.py",
            [
                "/api/camara/estado",
                "/api/camara/mjpeg",
                "/api/camara/cerrar",
                "/api/camara/foto.jpg",
            ],
        ),
        ("routes_wa.py", ["/wa"]),
        ("routes_voz.py", ["/mic", "/mic_audio"]),
    ):
        ruta = BRAIN / modulo
        comprobar(ruta.is_file(), f"existe {modulo}")
        if not ruta.is_file():
            continue
        texto = ruta.read_text(encoding="utf-8")
        for r in rutas:
            comprobar(f'"{r}"' in texto, f"  {modulo} trae {r}")
        # Y que en main.py NO esten.
        for r in rutas:
            comprobar(
                f'@app.get("{r}")' not in src and f'@app.post("{r}")' not in src,
                f"  y {r} ya no esta en main.py",
            )

    # ------------------------------------------------------------------ #
    # 4. Las paginas HTML en ficheros
    # ------------------------------------------------------------------ #
    print()
    print("    · las paginas HTML en ficheros de texto")
    paginas = BRAIN / "paginas"
    comprobar(paginas.is_dir(), "existe la carpeta brain/paginas/")
    for nombre in ("config.html", "setup.html", "modo.html"):
        ruta = paginas / nombre
        comprobar(ruta.is_file(), f"existe {nombre}")
        if ruta.is_file():
            html = ruta.read_text(encoding="utf-8")
            comprobar(len(html) > 200, f"  {nombre} no esta vacia")
    comprobar("_CONFIG_PAGE" not in src, "y el HTML ya no esta dentro de main.py")
    comprobar("_SETUP_HTML" not in src, "ni el del asistente inicial")
    comprobar("_MODO_HTML" not in src, "ni el del selector de modo")

    # ------------------------------------------------------------------ #
    # 5. Que el HTML este cerrado
    # ------------------------------------------------------------------ #
    print()
    print("    · el HTML esta bien cerrado")
    for nombre in ("config.html", "setup.html", "modo.html"):
        ruta = paginas / nombre
        if not ruta.is_file():
            continue
        html = ruta.read_text(encoding="utf-8")
        comprobar(
            html.count("<script") == html.count("</script>"),
            f"{nombre}: los <script> estan cerrados ({html.count('<script')})",
        )
        comprobar(html.rstrip().endswith("</html>"), f"{nombre}: termina en </html>")

    # ------------------------------------------------------------------ #
    # 6. Y que se LEAN de verdad
    # ------------------------------------------------------------------ #
    print()
    print("    · y que el modulo las sepa leer")
    # OJO: esto ya fallo una vez. El modulo esta DENTRO de brain/paginas/,
    # y buscaba los HTML en brain/paginas/paginas/. Los ficheros estaban
    # ahi, pero el servidor contestaba "la pagina no esta instalada".
    from paginas import config_page, modo_page, setup_page

    for nombre, fn in (
        ("config", config_page),
        ("setup", setup_page),
        ("modo", modo_page),
    ):
        try:
            html = fn()
        except Exception as exc:
            comprobar(False, f"la pagina {nombre} se lee ({exc})")
            continue
        comprobar(
            len(html) > 200 and "<html" in html.lower(),
            f"la pagina {nombre} se lee ({len(html)} bytes)",
        )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LA ESTRUCTURA ESTA TROCEADA: MAIN.PY ES SOLO EL SERVIDOR.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
