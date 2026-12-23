"""Un proveedor de modelos de mentira, para las pruebas.

    python -m ai_gateway.proveedor_prueba

POR QUE
-------
La bateria de pruebas necesita un modelo. Y el modelo de verdad (Groq) tiene
CUOTA DIARIA. Medido: hoy la bateria fallo dos veces seguidas porque se
habia acabado la cuota (200.000 tokens), no porque hubiera un fallo. Y en
la CI, si no hay `GROQ_API_KEY` en los secrets, la suite completa no se
ejecuta: 42 suites de las cuales 8 no llegan a correr.

Con este proveedor, las pruebas usan un modelo que:
  - no gasta cuota,
  - no necesita internet,
  - y contesta SIEMPRE lo mismo, asi que el resultado de la prueba es
    el mismo en todas las maquinas y en todos los dias.

LO QUE NO ES
------------
No simula a un modelo bueno. Contesta con un texto plausible y ya. Para
probar la logica de JARVIS (el bucle de herramientas, la planificacion, el
estado) es lo que hace falta. Para medir la calidad de las respuestas de
un modelo, no: para eso hay que usar el modelo de verdad.

COMO SE USA
-----------
    JARVIS_PROVEEDOR_PRUEBA=1 python todas_las_pruebas.py

Y en la CI, el workflow lo pone solo.
"""

from __future__ import annotations

import os

# Cuantas veces se ha llamado, para que las pruebas puedan comprobarlo.
LLAMADAS = {"total": 0, "por_tarea": {}}


def activo() -> bool:
    """Si este proveedor es el que se tiene que usar."""
    v = (os.environ.get("JARVIS_PROVEEDOR_PRUEBA") or "").strip().lower()
    return v in ("1", "true", "si", "yes")


# La forma que pide el planificador del orquestador. Si el prompt del
# sistema la nombra, se devuelve con esas claves: el planificador valida
# el JSON con su propio parser, y si faltan claves da error.
_PLAN = {
    "objetivo": "Lo que el senor ha pedido, en una frase.",
    "analisis": "El proyecto esta vacio y hay que crearlo desde cero. "
    "No hay datos que condicionen el trabajo.",
    "arquitectura": ["Una sola pieza, sin dependencias."],
    "componentes": [
        {
            "nombre": "principal",
            "ruta": "main.py",
            "descripcion": "El punto de entrada.",
        }
    ],
    "dependencias": [
        {"nombre": "ninguna", "motivo": "No hace falta.", "ya_existe": False}
    ],
    "pasos": [
        {
            "titulo": "Hacer la cosa",
            "detalle": "Escribir el fichero.",
            "archivos": ["main.py"],
        }
    ],
    "riesgos": [
        {
            "nivel": "bajo",
            "titulo": "Pode no funcionar",
            "impacto": "Algo va mal",
            "mitigacion": "Probarlo",
        }
    ],
    "permisos": [{"accion": "edit", "motivo": "Escribir el fichero."}],
    "tests": ["Comprobar que hace lo que tiene que hacer."],
    "criterios": ["Funciona."],
    "restricciones": ["No tocar nada de fuera."],
    "incertidumbres": [],
}


def _respuesta(mensajes: list, tarea: str = "") -> dict:
    LLAMADAS["total"] += 1
    LLAMADAS["por_tarea"][tarea] = LLAMADAS["por_tarea"].get(tarea, 0) + 1

    # El prompt del sistema dice QUE se espera. Se mira y se contesta con
    # esa forma, para que los parsers de verdad (el del planificador, el
    # del bucle de herramientas)_NO se enteren de que el modelo es de
    # mentira.
    sistema = ""
    for m in mensajes:
        if m.get("role") == "system":
            sistema = str(m.get("content", ""))[:3000]

    import json as _json

    # 1) El plan del orquestador.
    if "objetivo" in sistema and "pasos" in sistema:
        return {
            "ok": True,
            "reply": _json.dumps(_PLAN, ensure_ascii=False),
            "provider": "prueba",
            "model": "proveedor-de-prueba",
            "usage": {"tokens_prompt": 10, "tokens_completion": 20},
        }

    # 2) El bucle de herramientas: {"reply", "tool", "parameters"}.
    if ("tool" in sistema and "parameters" in sistema) or (
        "JSON" in sistema and "tool" in sistema
    ):
        return {
            "ok": True,
            "reply": _json.dumps(
                {"reply": "Entendido, señor. Hecho.", "tool": "", "parameters": {}},
                ensure_ascii=False,
            ),
            "provider": "prueba",
            "model": "proveedor-de-prueba",
            "usage": {"tokens_prompt": 10, "tokens_completion": 8},
        }

    # 3) Cualquier otra cosa: una frase.
    return {
        "ok": True,
        "reply": "Entendido, señor. Esto es una respuesta de prueba, "
        "determinista y sin coste.",
        "provider": "prueba",
        "model": "proveedor-de-prueba",
        "usage": {"tokens_prompt": 10, "tokens_completion": 8},
    }


class Cliente:
    """El cliente que usa el gateway cuando este proveedor esta activo."""

    def __init__(self, router=None, **kw):
        self.router = router
        self.nombre = "prueba"

    def completar(
        self,
        mensajes,
        modelo=None,
        temperature=None,
        max_tokens=None,
        vision=None,
        tools=None,
        timeout=None,
    ):
        r = _respuesta(mensajes, modelo or "")
        return {
            "texto": r["reply"],
            "modelo": r["model"],
            "usage": {"tokens_prompt": 10, "tokens_completion": 5},
        }

    def chat(self, mensajes, tarea="general", vision=None, segundos=0.0, **kw):
        return _respuesta(mensajes, tarea)


def instalar() -> bool:
    """Se engancha al gateway. Devuelve si se pudo."""
    if not activo():
        return False
    try:
        from ai_gateway import gateway as _g

        _g._PROVEEDOR_PRUEBA = Cliente
    except Exception:
        return False
    return True


if __name__ == "__main__":
    print("PROVEEDOR DE PRUEBAS · determinista y sin coste")
    print(f"  activo: {activo()}")
    r = _respuesta([{"role": "user", "content": "hola"}])
    print(f"  respuesta: {r['reply']}")
