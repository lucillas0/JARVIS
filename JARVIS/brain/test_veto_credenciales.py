"""El veto de credenciales, comprobado de verdad.

Se simula lo que hace el agente: tocar `keys.env` y dejar el resto igual.
Despues se comprueba que el fichero vuelve a estar como estaba.

    python test_veto_credenciales.py
"""

from __future__ import annotations

import os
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
    print("VETO DE CREDENCIALES · lo que el agente toque, se restaura")

    # Un directorio de datos de mentira, con un keys.env dentro.
    datos = Path(tempfile.mkdtemp(prefix="veto-"))
    (datos / "keys.env").write_text("GROQ_API_KEY=la-buena\n", encoding="utf-8")
    (datos / "jarvis.db").write_text("base de datos\n", encoding="utf-8")
    os.environ["JARVIS_DATA_DIR"] = str(datos)

    from tools import opencode_tools as T

    # --- 1. Se listan los ficheros de credenciales de verdad -----------
    sensitive = T._ficheros_sensibles()
    nombres = {Path(p).name for p in sensitive}
    comprobar(
        "keys.env" in nombres, f"detecta el keys.env de verdad: {sorted(nombres)}"
    )
    comprobar("jarvis.db" in nombres, "y la base de datos")

    # --- 2. La foto se hace ---------------------------------------------
    foto = T._foto_sensibles()
    comprobar(len(foto) >= 2, f"fotografia los ficheros sensibles ({len(foto)})")

    # --- 3. Se tocan, como haria el agente ----------------------------
    (datos / "keys.env").write_text("GROQ_API_KEY=LA_MALA\n", encoding="utf-8")
    (datos / "jarvis.db").write_text("BASE MODIFICADA\n", encoding="utf-8")
    comprobar(
        (datos / "keys.env").read_text(encoding="utf-8") == "GROQ_API_KEY=LA_MALA\n",
        "el agente ha tocado las credenciales",
    )

    # --- 4. El veto las restaura --------------------------------------
    restaurados = T._veto_sensibles(foto)
    comprobar(
        len(restaurados) >= 2,
        f"el veto restaura los que se tocaron ({len(restaurados)})",
    )
    comprobar(
        (datos / "keys.env").read_text(encoding="utf-8") == "GROQ_API_KEY=la-buena\n",
        "keys.env vuelve a estar como estaba",
    )
    comprobar(
        (datos / "jarvis.db").read_text(encoding="utf-8") == "base de datos\n",
        "y la base de datos tambien",
    )

    # --- 5. Si no se toca nada, no restaura nada ----------------------
    restaurados2 = T._veto_sensibles(foto)
    comprobar(
        not restaurados2, f"si no se toca nada, no restaura nada ({restaurados2})"
    )

    # --- 6. Y el entorno de OpenCode va sin las claves ---------------
    print()
    print("    · y el entorno del agente va sin las claves de la casa")
    os.environ["GROQ_API_KEY"] = "gsk_SECRETO"
    os.environ["GEMINI_API_KEY"] = "AQ_SECRETO"
    from entorno_opencode import entorno_minimo

    env = entorno_minimo()
    comprobar("GROQ_API_KEY" not in env, "Groq no esta en su entorno")
    comprobar("GEMINI_API_KEY" not in env, "ni Gemini")
    comprobar("PATH" in env, "pero si lo que necesita para funcionar")
    os.environ["OPENCODE_KEYS"] = "1"
    env2 = entorno_minimo()
    comprobar("GROQ_API_KEY" in env2, "y si el senor lo pide a proposito, si se le dan")

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL VETO FUNCIONA: LO QUE EL AGENTE TOQUE, SE RESTAURA.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
