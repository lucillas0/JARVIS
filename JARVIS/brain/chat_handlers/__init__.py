"""Módulos divididos del cerebro de conversación (refactor de chat.py).

Cada submódulo agrupa una familia de intenciones para que `chat.py` no sea
un monolito de 1.600 líneas. Se importan perezosamente dentro de `_handle`
para no crear ciclos de imports con `main.py`.
"""

from __future__ import annotations

# Cada función de handler recibe (cleaned, brain, emit) y devuelve (str | None).
# Si devuelve None, no manejó esa intención y se prueba el siguiente módulo.
from . import (
    communications,
    control_pc,
    files,
    memory_docs,
    multimedia,
    personal_memory,
    projects,
    protocols,
    rapidas,
    research,
    self_heal,
    system_health,
    system_info,
    tasks,
    vision,
)

# Orden de prueba: los más específicos primero.
HANDLERS = [
    control_pc.handle,  # frases cortas y completas: pausa, volumen, música, Google
    rapidas.handle,  # hora, fecha, cuentas y fútbol al instante, sin modelo
    protocols.handle,
    vision.handle,
    memory_docs.handle,
    system_info.handle,
    personal_memory.handle,
    projects.handle,
    tasks.handle,
    multimedia.handle,
    system_health.handle,
    files.handle,
    communications.handle,
    research.handle,
    self_heal.handle,
]
