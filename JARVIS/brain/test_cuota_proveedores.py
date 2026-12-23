"""Cuando un proveedor se queda sin cuota, se pasa al siguiente YA.

    python test_cuota_proveedores.py

QUE SE COMPRUEBA
----------------
1. Que se lee el "try again in 16m32" que deja Groq en el CUERPO del
   error (no solo en la cabecera Retry-After). Sin esto, el gateway no
   sabe que no hay caso hasta dentro de 16 minutos.

2. Que el gateway NO reintenta un proveedor que dice que no hay caso hasta
   mas tarde del plazo, y pasa al siguiente. Antes se comia el plazo
   reintentando y nunca llegaba a probar el otro proveedor, que estaba con
   una clave valida al lado.

3. Y que un 429 "normal" (sin espera larga) SI se reintenta, que es lo
   que se quiere para los limites por minuto.
"""

from __future__ import annotations

import sys
import time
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
    print("CUOTA DE PROVEEDORES · agotada la de uno, se usa el otro")

    from ai_gateway import errors

    # ------------------------------------------------------------------ #
    # 1. Se lee la espera del cuerpo
    # ------------------------------------------------------------------ #
    print()
    print("    · se lee lo que dice el proveedor")
    cuerpo = (
        "Rate limit reached for model `openai/gpt-oss-120b` ... "
        "Limit 200000, Used 199972, Requested 2426. "
        "Please try again in 17m15.936s. Need more tokens?"
    )
    e = errors.desde_http(429, cuerpo, "groq")
    comprobar(e.tipo == errors.RATE_LIMITED, "el 429 se clasifica como cuota")
    comprobar(
        abs(e.retry_after - 1035.936) < 1.0,
        f"y se lee la espera del cuerpo ({e.retry_after:.1f} s)",
    )

    # Una espera corta (por minuto) tambien.
    e2 = errors.desde_http(429, "Please try again in 12.5s", "groq")
    comprobar(
        abs(e2.retry_after - 12.5) < 0.1,
        f"y una espera corta tambien ({e2.retry_after})",
    )

    # Si no dice nada, no se inventa.
    e3 = errors.desde_http(429, "algo raro", "groq")
    comprobar(e3.retry_after == 0.0, "y si no dice nada, no se inventa una espera")

    # ------------------------------------------------------------------ #
    # 2. El gateway pasa al siguiente sin comerse el plazo
    # ------------------------------------------------------------------ #
    print()
    print("    · y el gateway no se come el plazo reintentando")

    from ai_gateway import gateway as G
    from config import Config
    from ai_gateway.providers import groq as _groq

    llmados = []
    modelos = []
    error_groq = {"error": None}

    def _completar_falso(
        mensajes,
        modelo,
        temperature=None,
        max_tokens=None,
        vision=None,
        tools=None,
        timeout=None,
    ):
        llmados.append("groq")
        modelos.append(modelo)
        if error_groq["error"] is not None:
            raise error_groq["error"]
        return {
            "texto": "respuesta de groq",
            "modelo": modelo,
            "usage": {"tokens_prompt": 10, "tokens_completion": 5},
        }

    def _gemini_falsa(mensajes, vision=None):
        llmados.append("gemini")
        return "respuesta del segundo proveedor"

    g = G.instancia() if hasattr(G, "instancia") else G.Gateway()
    g._cadena = lambda *a, **k: [("groq", "m/gpt"), ("gemini", "m/gemini")]
    if g.router is None:
        import model_router

        g.router = model_router.ModelRouter()
    g.router._chat_gemini = _gemini_falsa
    _groq_real = _groq.completar
    _groq.completar = _completar_falso

    largo = errors.AIError(
        errors.RATE_LIMITED,
        "cuota diaria agotada",
        "groq",
        estado=429,
        retry_after=1000.0,
    )
    error_groq["error"] = largo

    t0 = time.monotonic()
    r = g.chat([{"role": "user", "content": "hola"}], "general", segundos=20)
    dt = time.monotonic() - t0

    # El cupo de Groq va por modelo: se prueban los de relevo, una vez cada uno.
    esperados = ["m/gpt", *Config.GROQ_MODELOS_RESERVA]
    comprobar(
        llmados == ["groq"] * len(esperados) + ["gemini"],
        f"se prueban los dos, en orden ({llmados})",
    )
    comprobar(modelos == esperados, f"y ningún modelo se reintenta ({modelos})")
    comprobar(
        str(r.get("reply", "")).startswith("respuesta del segundo"),
        f"y contesta el segundo proveedor ({str(r.get('reply'))[:40]!r})",
    )
    comprobar(dt < 10, f"y se tarda {dt:.1f} s (no los 20 s del plazo)")

    # ------------------------------------------------------------------ #
    # 3. Un 429 normal SI se reintenta
    # ------------------------------------------------------------------ #
    print()
    print("    · pero un 429 normal si se reintenta")
    llmados.clear()
    corto = errors.AIError(
        errors.RATE_LIMITED, "muchas peticiones", "groq", estado=429, retry_after=0.1
    )
    error_groq["error"] = corto
    try:
        r2 = g.chat([{"role": "user", "content": "hola"}], "general", segundos=20)
        comprobar(
            llmados.count("groq") > 1,
            f"el primero se reintenta ({llmados.count('groq')} intentos)",
        )
        comprobar(
            str(r2.get("reply", "")).startswith("respuesta del segundo"),
            "y al final contesta el segundo",
        )
    finally:
        # El proveedor de mentira se devuelve al final de TODOS los casos.
        _groq.completar = _groq_real

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LA CUOTA DE UNO NO DEJA MUDO A JARVIS.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
