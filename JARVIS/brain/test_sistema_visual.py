"""Los tres sistemas visuales leen la MISMA paleta.

    python test_sistema_visual.py

QUE SE COMPRUEBA
----------------
1. Que existe `brain/tokens.css` y que define la paleta.
2. Que los tres sitios que se ven (el centro de mando, la pizarra y la app
   de escritorio) lo leen. Antes cada uno tenia su paleta escrita a mano:
   26, 42 y 12 colores distintos, con los mismos tonos repetidos y
   derivas entre pantallas.

3. Que la paleta really esta en los tokens y no repetida en las hojas: los
   tonos del nucleo (fondo, panel, tinta, acento...) tienen que estar
   DEFINIDOS una sola vez, en los tokens.

4. Que GZip sigue puesto en el servidor: sin el, three.js (1,26 MB) baja
   sin comprimir.
"""

from __future__ import annotations

import re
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
    print("SISTEMA VISUAL · una sola paleta para las tres pantallas")

    tokens = BRAIN / "tokens.css"

    # ------------------------------------------------------------------ #
    # 1. Los tokens existen y definen la paleta
    # ------------------------------------------------------------------ #
    print()
    print("    · la paleta esta en un solo sitio")
    comprobar(tokens.is_file(), "existe brain/tokens.css")
    if not tokens.is_file():
        return 1
    texto = tokens.read_text(encoding="utf-8")
    nucleo = [
        "--t-fondo",
        "--t-panel",
        "--t-texto",
        "--t-texto-2",
        "--t-texto-3",
        "--t-acento",
        "--t-ok",
        "--t-aviso",
        "--t-error",
        "--t-radio",
        "--t-ui",
        "--t-mono",
    ]
    for t in nucleo:
        comprobar(
            re.search(re.escape(t) + r"\s*:", texto) is not None,
            f"los tokens definen {t}",
        )

    # ------------------------------------------------------------------ #
    # 2. Los tres lo leen
    # ------------------------------------------------------------------ #
    print()
    print("    · las tres pantallas lo leen")
    hojas = [
        (BRAIN / "live" / "live.css", "../tokens.css", "el centro de mando"),
        (BRAIN / "webboard" / "overlay.css", "../tokens.css", "la pizarra"),
        (
            BRAIN.parent / "app" / "ui" / "styles.css",
            "./tokens.css",
            "la app de escritorio",
        ),
    ]
    # OJO: la app de escritorio NO esta en la imagen del servidor (la imagen
    # solo se lleva brain/), asi que ahi sus comprobaciones no se pueden
    # hacer. No es un fallo: es que aqui no hay nada que mirar.
    hay_app = (BRAIN.parent / "app" / "ui" / "styles.css").is_file()
    for ruta, esperado, nombre in hojas:
        if not hay_app and "escritorio" in nombre:
            print(
                f"    · la {nombre} no esta en este entorno "
                "(la imagen del servidor solo lleva brain/)"
            )
            continue
        comprobar(ruta.is_file(), f"existe {ruta.name} ({nombre})")
        if not ruta.is_file():
            continue
        t = ruta.read_text(encoding="utf-8")
        comprobar(
            f'@import url("{esperado}")' in t,
            f"  {nombre} importa los tokens ({esperado})",
        )

    # ------------------------------------------------------------------ #
    # 3. La paleta no esta repetida en las hojas
    # ------------------------------------------------------------------ #
    print()
    print("    · y la paleta no se repite en las hojas")
    for ruta, _, nombre in hojas:
        if not ruta.is_file():
            continue
        if not hay_app and "escritorio" in nombre:
            continue
        t = ruta.read_text(encoding="utf-8")
        # Los valores del nucleo no pueden aparecer como hex sueltos en las
        # hojas: si aparecen, la paleta se ha desincronizado.
        repetidos = []
        for v in ("#070a11", "#0c111b", "#e6edf8", "#38bdf8", "#64748b"):
            # Se busca como VALOR (despues de dos puntos), no como parte de
            # un alfa (rgba(...)) ni de otro color mas largo.
            if re.search(r":\s*" + re.escape(v) + r"\s*[;}]", t):
                repetidos.append(v)
        comprobar(
            not repetidos,
            f"  {nombre} no repite los tonos del nucleo"
            + (f" ({repetidos})" if repetidos else ""),
        )

    # ------------------------------------------------------------------ #
    # 4. Y que los tokens esten en el sitio de las tres
    # ------------------------------------------------------------------ #
    print()
    print("    · y los tokens llegan a donde hacen falta")
    # La app de escritorio se empaqueta SOLA (solo se lleva app/ui), asi que
    # los tokens tienen que copiarse al compilar, como three.js.
    generador = BRAIN.parent / "app" / "scripts" / "generar-vendor.mjs"
    if not generador.is_file():
        print(
            "    · el generador de la app no esta en este entorno "
            "(la imagen del servidor solo lleva brain/)"
        )
        generador = None
    if generador is not None:
        comprobar(generador.is_file(), "existe el generador de ficheros de la app")
    if generador is not None:
        g = generador.read_text(encoding="utf-8")
        comprobar(
            "tokens.css" in g, "el generador copia los tokens a la app de escritorio"
        )

    # Y el servidor los sirve: /ui y /board tienen que poder leerlos.
    main_py = (BRAIN / "main.py").read_text(encoding="utf-8")
    comprobar(
        "tokens.css" in main_py,
        "y el servidor sirve los tokens (o los deja junto a la pagina)",
    )

    # ------------------------------------------------------------------ #
    # 5. GZip, que es la otra mitad de la mejora
    # ------------------------------------------------------------------ #
    print()
    print("    · y el GZip sigue puesto")
    comprobar(
        "GZipMiddleware" in main_py,
        "el servidor comprime (three.js: 1.326.016 -> 258.874 bytes)",
    )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("UNA SOLA PALETA PARA LAS TRES PANTALLAS.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
