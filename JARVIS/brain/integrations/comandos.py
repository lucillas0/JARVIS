"""Los comandos de texto de JARVIS en Discord.

Se implementan aqui, y no con el framework de comandos, por dos razones:

  · `discord.app_commands` (los comandos de barra) no existe en py-cord 2.8.1,
    que es la libreria instalada. Habria que cambiar de framework.
  · Asi son funciones puras: se pueden PROBAR sin tener la libreria
    instalada, que es justo lo que pasa en el contenedor (donde `discord` no
    esta) y en muchos equipos.

El prefijo es "!" (o el que se ponga en DISCORD_PREFIX). El puente los
reconoce antes de pasar el mensaje al cerebro, para que "!estado" no se
convierta en una pregunta mas para el modelo.
"""

from __future__ import annotations

AYUDA = """**JARVIS**
`!ayuda` - esto
`!estado` - como estoy ahora
`!tareas` - las misiones en marcha
`!permisos` - lo que espera tu decision
`!clima [ciudad]` - el tiempo
`!vbox` - las maquinas virtuales
`!gastos` - los gastos guardados
`!abrir <programa>` - abrir algo
`!idea <idea>` - encargar un desarrollo"""


def es_comando(texto: str, prefijo: str = "!") -> bool:
    """¿Este mensaje es un comando y no una pregunta?"""
    t = (texto or "").strip()
    if not t or not prefijo:
        return False
    return t.startswith(prefijo) and len(t) > len(prefijo)


def interpretar(texto: str, prefijo: str = "!") -> tuple:
    """(nombre, argumentos). El nombre va en minusculas y sin el prefijo."""
    t = (texto or "").strip()
    if prefijo and t.startswith(prefijo):
        t = t[len(prefijo) :].strip()
    if not t:
        return "", ""
    partes = t.split(None, 1)
    nombre = partes[0].lower()
    argumentos = partes[1].strip() if len(partes) > 1 else ""
    return nombre, argumentos
