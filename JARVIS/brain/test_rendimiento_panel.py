"""El panel y el orbe: que no machaquen el servidor ni la bateria.

    python test_rendimiento_panel.py

QUE SE COMPRUEBA
----------------
1. Que el centro de mando hace UNA peticion por refresco y no ocho.
   Medido antes: ocho en paralelo, dos veces cada 15 segundos = 72
   peticiones por minuto y por pestana. Con tres pestanas, 216 por minuto
   para pintar lo mismo.
2. Que existe `/api/cmd/panel`, que devuelve todo de una vez y que sigue
   exigiendo el token (no se puede abrir en plancha solo porque se haya
   juntado todo).
3. Que el orbe tiene FRENO: se para con la pestaña oculta, cuando el canvas
   no se ve, y cuando el señor apaga el orbe.
4. Que el orbe no crea 1700 texturas (cada sprite es una textura y una
   llamada de dibujo).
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
    print("RENDIMIENTO · el panel no pide nueve veces lo mismo")

    # ------------------------------------------------------------------ #
    # 1. El panel pide una vez
    # ------------------------------------------------------------------ #
    print()
    print("    · el panel hace una sola peticion")
    live = (BRAIN / "live" / "live.js").read_text(encoding="utf-8")
    dentro = re.search(
        r"async function refrescar\(forzar = false\) \{(.*?)\n  \}", live, re.DOTALL
    )
    comprobar(dentro is not None, "se encuentra la funcion refrescar()")
    if dentro:
        cuerpo = dentro.group(1)
        peticiones = re.findall(r"get\('(/api/[^']+)'", cuerpo)
        comprobar(
            len(peticiones) == 1,
            f"refrescar() hace {len(peticiones)} peticion(es): {peticiones}",
        )
        comprobar(
            "/api/cmd/panel" in cuerpo, "y es la del panel unico (/api/cmd/panel)"
        )

    # ------------------------------------------------------------------ #
    # 2. El endpoint existe y pide el token
    # ------------------------------------------------------------------ #
    print()
    print("    · el endpoint del panel")
    rutas = (BRAIN / "command" / "routes.py").read_text(encoding="utf-8")
    comprobar('@router.get("/panel")' in rutas, "existe GET /api/cmd/panel")
    for bloque in (
        "estado",
        "actividad",
        "permisos",
        "agentes",
        "ia",
        "agentes_estado",
        "recursos_decisiones",
        "voz",
        "preguntas",
    ):
        comprobar(f'"{bloque}"' in rutas, f"y devuelve el bloque '{bloque}'")
    comprobar(
        "if not _authorized(request):"
        in rutas.split('@router.get("/panel")')[1][:2600],
        "y exige el token como los demas",
    )

    # ------------------------------------------------------------------ #
    # 3. El orbe tiene freno
    # ------------------------------------------------------------------ #
    print()
    print("    · el orbe tiene freno")
    orb = (BRAIN / "webboard" / "ultron-orb.js").read_text(encoding="utf-8")
    comprobar("visibilitychange" in orb, "se para cuando la pestaña se oculta")
    comprobar("IntersectionObserver" in orb, "y cuando el canvas no se ve en pantalla")
    comprobar("setVisible" in orb, "y el señor puede apagarlo desde la configuracion")
    comprobar(
        "cancelAnimationFrame(rafId)" in orb, "y cancela de verdad el bucle de dibujado"
    )
    comprobar(
        "isPaused" in orb and "getFrames" in orb,
        "y se puede COMPROBAR que esta parado (cuadros y isPaused)",
    )

    # Y que el panel llame a esa funcion cuando se apaga el orbe.
    app = (BRAIN / "webboard" / "app.js").read_text(encoding="utf-8")
    comprobar(
        "__jarvisOrb.setVisible" in app, "y la configuracion del orbe lo para de verdad"
    )

    # ------------------------------------------------------------------ #
    # 4. Las texturas del orbe
    # ------------------------------------------------------------------ #
    print()
    print("    · las texturas del orbe")
    numeros = [
        int(n)
        for n in re.findall(r"scatterText\(\s*lite \? (\d+) : (\d+)", orb)
        for n in n
    ]
    total_fuerte = sum(n for n in numeros[1::2]) if numeros else 0
    total_lite = sum(n for n in numeros[0::2]) if numeros else 0
    print(f"      modo fuerte: {total_fuerte} sprites")
    print(f"      modo lite:   {total_lite} sprites")
    comprobar(total_fuerte > 0, "se cuentan los sprites")
    comprobar(
        total_fuerte <= 600,
        f"el modo fuerte no pasa de 600 sprites (son {total_fuerte})",
    )
    comprobar(
        total_lite <= 300, f"el modo lite no pasa de 300 sprites (son {total_lite})"
    )

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL PANEL PIDE UNA VEZ Y EL ORBE TIENE FRENO.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
