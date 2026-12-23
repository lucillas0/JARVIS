"""Las paginas HTML sueltas del servidor, en su propia carpeta.

POR QUE
-------
`main.py` tenia dentro tres paginas completas: la de configuracion (518
lineas), la del asistente inicial y la del modo. HTML dentro de un modulo
de Python es bytecode que no se puede revisar, y un `</script>` mal
colocado rompe el fichero entero sin que Python diga nada.

Aqui estan en `paginas/`, como texto plano. Se leen con un `importlib` y
se cachean.
"""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger("brain.paginas")
# Este modulo ESTA en brain/paginas/, asi que la carpeta de los HTML es
# esta misma. (Con `... / "paginas"` se buscaba brain/paginas/paginas/, que
# no existe, y el servidor contestaba "la pagina no esta instalada".)
DIR = Path(__file__).resolve().parent

_cache: dict = {}


def pagina(nombre: str) -> str:
    """El HTML de una pagina, leido del disco y cacheado."""
    if nombre in _cache:
        return _cache[nombre]
    ruta = DIR / f"{nombre}.html"
    if not ruta.is_file():
        log.warning("no encuentro la pagina %s", ruta)
        return (
            "<h1>La pagina no esta instalada</h1>"
            "<p>Falta el fichero de la pagina en brain/paginas/.</p>"
        )
    try:
        texto = ruta.read_text(encoding="utf-8")
    except Exception as exc:
        log.error("no pude leer la pagina %s: %s", nombre, exc)
        return "<h1>Error leyendo la pagina</h1>"
    _cache[nombre] = texto
    return texto


def config_page() -> str:
    return pagina("config")


def setup_page() -> str:
    return pagina("setup")


def modo_page() -> str:
    return pagina("modo")


def estado_page() -> str:
    return pagina("estado")
