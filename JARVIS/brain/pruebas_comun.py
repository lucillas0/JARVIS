"""Ayudas para las pruebas.

    from pruebas_comun import doble_activo, saltar_si_doble

EL DOBLE DE PRUEBAS
-------------------
Con `JARVIS_PROVEEDOR_PRUEBA=1` el gateway responde con un doble
determinista en vez de llamar a un proveedor de verdad. Eso permite que la
CI y la bateria se ejecuten sin cuota y sin internet.

PERO hay pruebas que NECESITAN el modelo de verdad, porque lo que comprueban
es el camino de fallo: que un 429 se clasifique como cuota, que un proveedor
que se cae no tumbe el cerebro. Con el doble, ese camino no existe.

Esas pruebas se saltan (y lo dicen), en vez de fallar.
"""

from __future__ import annotations

import os


def doble_activo() -> bool:
    """Si el doble de pruebas esta en marcha."""
    v = (os.environ.get("JARVIS_PROVEEDOR_PRUEBA") or "").strip().lower()
    return v in ("1", "true", "si", "yes")


def saltar_si_doble(nombre_suite: str) -> bool:
    """Si hay que saltarse esta suite. True = saltada.

    Manda un aviso claro, para que quede en el log que la suite NO se ha
    ejecutado y no parezca que todo esta bien.
    """
    if not doble_activo():
        return False
    print()
    print(
        f"    (SUITE SALTADA: «{nombre_suite}» necesita el modelo de "
        f"verdad, y con el doble de pruebas el camino de fallo no existe)"
    )
    print("    (para ejecutarla de verdad: quita JARVIS_PROVEEDOR_PRUEBA)")
    return True
