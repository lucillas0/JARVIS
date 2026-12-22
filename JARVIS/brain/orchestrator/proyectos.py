"""Donde trabaja el agente: la carpeta del proyecto, y a quien no toca.

QUE HAY AQUI
------------
Tres funciones que son de MODULO, no de la clase:

  - `_nombre_de_proyecto`: el nombre corto de la carpeta de un proyecto.
  - `_es_codigo_de_jarvis`: si una ruta es codigo de JARVIS (a lo que el
    agente no debe tocar, porque se esta arreglando a si mismo).
  - `_a_carpeta_segura`: donde se mete el proyecto, para que NUNCA se
    trabaje fuera de la carpeta de proyectos. Esta es la primera linea de
    defensa del agente: si esta aqui, lo que viene despues ya no hace
    falta ni intentarlo.

Estaban en `manager.py`, en medio de 1.211 lineas.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger("brain.dev")


def _a_carpeta_segura(ruta: str, idea: str, del_usuario: bool = False) -> str:
    """La carpeta donde se trabaja, o "" si la que se pide no vale.

    Se distingue QUIEN la elige, porque no es lo mismo:

    · El USUARIO (la API, el panel) puede trabajar donde quiera de su
      equipo, mientras no sea dentro del codigo de JARVIS. El dueño de su
      equipo manda.

    · El AGENTE (el LLM, con una herramienta que es de riesgo bajo) NO
      puede elegir: solo la carpeta de proyectos. Antes le valia cualquier
      ruta (`C:/`, `/etc`, la carpeta de otro usuario), y escribia ahi.

    · El codigo de JARVIS esta protegido en los dos casos, salvo que la idea
      hable de modificar JARVIS (para eso esta `opencode_fix`).
    """
    if not ruta or not str(ruta).strip():
        return ""
    try:
        destino = os.path.abspath(os.path.expanduser(str(ruta).strip()))
    except Exception:
        return ""

    # 1) El codigo de JARVIS: fuera, salvo que la idea lo pida.
    if _es_codigo_de_jarvis(destino):
        _re = __import__("re")
        if not _re.search(
            r"\b(j|a)rvis\b|\bcerebro\b|\bnucleo\b|\bbrain\b|"
            r"\bplugin\b|\bherramienta\b|\btool\b|\bfuente\b",
            idea or "",
            _re.I,
        ):
            log.warning(
                "se pedia trabajar dentro del codigo de JARVIS (%s); "
                "se usa la carpeta de por defecto",
                destino,
            )
            return ""
        return destino

    # 2) Del usuario: vale, si no es el codigo de JARVIS (ya comprobado).
    if del_usuario:
        return destino

    # 3) Del agente: solo dentro de la carpeta de proyectos.
    #
    # OJO: antes valia tambien BRAIN_DIR/proyectos, y en el escritorio esa
    # esta DENTRO del repositorio (DATA_DIR = JARVIS/brain/db). O sea que
    # el agente podia escribir en el arbol de JARVIS. Medido: el agente
    # intento escribir JARVIS/brain/tools/github_tools.py y se comio las
    # barras de la ruta, dejando un fichero de 0 bytes en la raiz del repo.
    permitidas = []
    try:
        from carpeta_proyectos import carpeta_de_proyectos

        permitidas.append(os.path.abspath(str(carpeta_de_proyectos())))
    except Exception as exc:
        log.debug("no se pudo leer la carpeta de proyectos: %s", exc)
    for raiz in permitidas:
        if destino == raiz or destino.startswith(raiz + os.sep):
            return destino
    log.warning(
        "se pedia trabajar en %s, que esta fuera de la carpeta de "
        "proyectos; se usa la de por defecto",
        destino,
    )
    return ""


def _es_codigo_de_jarvis(ruta: str) -> bool:
    """¿Esta ruta está dentro del propio JARVIS?"""
    try:
        import config

        raices = []
        for nombre in ("ROOT_DIR", "BRAIN_DIR"):
            valor = getattr(config, nombre, None)
            if valor:
                raices.append(str(valor))
    except Exception:
        return False
    if not raices:
        return False
    try:
        objetivo = os.path.abspath(ruta)
    except Exception:
        return False
    for raiz in raices:
        try:
            if os.path.commonpath([objetivo, os.path.abspath(raiz)]) == os.path.abspath(
                raiz
            ):
                return True
        except (ValueError, OSError):
            continue
    return False


def _nombre_de_proyecto(idea: str) -> str:
    """Un nombre de carpeta corto y seguro a partir de la idea."""
    import re as _re
    import unicodedata as _ud

    if not idea:
        return ""
    t = _ud.normalize("NFKD", idea.lower())
    t = "".join(c for c in t if not _ud.combining(c))
    t = _re.sub(
        r"^(desarrollame|desarrolla|programame|programa|creame|crea|"
        r"hazme|haz|quiero|necesito|montame|monta|construye|construyeme|"
        r"una?|el|la|los|las|de|del|para|que|con)\b",
        " ",
        t,
    )
    # Palabras de relleno: no dicen qué proyecto es. Se quitan en cualquier
    # posición, no solo al principio, porque el nombre sale de una frase entera
    # («desarrollame una web para llevar los gastos» → "gastos").
    t = _re.sub(
        r"\b(una?|el|la|los|las|de|del|para|que|con|por|sin|"
        r"app|web|programa|script|proyecto|pagina|aplicacion|"
        r"herramienta|cosa|aplicacion)\b",
        " ",
        t,
    )
    t = _re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t[:40].strip("-")
