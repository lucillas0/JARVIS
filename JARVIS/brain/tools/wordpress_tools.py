"""Herramientas de WordPress para el LLM (REST API + contraseña de aplicación).

Lecturas sin confirmación; crear/actualizar/borrar/subir piden permiso,
como todo lo que cambia algo fuera.
"""

import logging

log = logging.getLogger("tools.wordpress")


def _wp():
    from integrations import wordpress as _w

    return _w


def wp_info_handler(params: dict) -> dict:
    return _wp().info()


def wp_listar_posts_handler(params: dict) -> dict:
    return _wp().listar_posts(
        estado=params.get("estado", "publish"),
        busqueda=params.get("busqueda", ""),
        limite=params.get("limite", 10),
    )


def wp_leer_post_handler(params: dict) -> dict:
    try:
        pid = int(params.get("id"))
    except Exception:
        raise RuntimeError("Pasa el id numérico de la entrada.")
    return _wp().leer_post(pid)


def wp_crear_post_handler(params: dict) -> dict:
    return _wp().crear_post(
        params.get("titulo", ""),
        params.get("contenido", ""),
        estado=params.get("estado", "draft"),
        slug=params.get("slug", ""),
        extracto=params.get("extracto", ""),
        categorias=params.get("categorias") or (),
        etiquetas=params.get("etiquetas") or (),
    )


def wp_actualizar_post_handler(params: dict) -> dict:
    try:
        pid = int(params.get("id"))
    except Exception:
        raise RuntimeError("Pasa el id numérico de la entrada.")
    return _wp().actualizar_post(
        pid,
        titulo=params.get("titulo"),
        contenido=params.get("contenido"),
        estado=params.get("estado"),
        slug=params.get("slug"),
        extracto=params.get("extracto"),
    )


def wp_borrar_post_handler(params: dict) -> dict:
    try:
        pid = int(params.get("id"))
    except Exception:
        raise RuntimeError("Pasa el id numérico de la entrada.")
    return _wp().borrar_post(pid)


def wp_listar_paginas_handler(params: dict) -> dict:
    return _wp().listar_paginas(
        busqueda=params.get("busqueda", ""), limite=params.get("limite", 10)
    )


def wp_listar_medios_handler(params: dict) -> dict:
    return _wp().listar_medios(
        busqueda=params.get("busqueda", ""), limite=params.get("limite", 10)
    )


def wp_subir_medio_handler(params: dict) -> dict:
    ruta = (params.get("ruta_local") or "").strip()
    if not ruta:
        raise RuntimeError("Pasa la ruta del fichero dentro del servidor.")
    return _wp().subir_medio(ruta, titulo=params.get("titulo", ""))


def wp_buscar_handler(params: dict) -> dict:
    texto = (params.get("texto") or "").strip()
    if not texto:
        raise RuntimeError("Pasa el texto a buscar.")
    return _wp().buscar(texto, limite=params.get("limite", 10))


WORDPRESS_TOOLS = [
    {
        "name": "wp_info",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Datos del WordPress configurado en WORDPRESS_URL (título y dirección).",
        "label": "Mirando el WordPress",
        "handler": wp_info_handler,
    },
    {
        "name": "wp_listar_posts",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {
            "estado": "str opcional: publish, draft, pending, private, any",
            "busqueda": "str opcional",
            "limite": "int opcional 1-50",
        },
        "description": "Lista entradas del WordPress (por defecto publicadas; usa estado draft para borradores).",
        "label": "Listando entradas",
        "handler": wp_listar_posts_handler,
    },
    {
        "name": "wp_leer_post",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"id": "int id de la entrada"},
        "description": "Lee una entrada completa del WordPress en texto plano.",
        "label": "Leyendo entrada",
        "handler": wp_leer_post_handler,
    },
    {
        "name": "wp_crear_post",
        "risk_level": "medium",
        "requires_confirmation": True,
        "parameters": {
            "titulo": "str",
            "contenido": "str HTML o texto",
            "estado": "str opcional: draft (defecto), pending, publish, private",
            "slug": "str opcional",
            "extracto": "str opcional",
            "categorias": "lista de ids opcional",
            "etiquetas": "lista de ids opcional",
        },
        "description": "Crea una entrada en el WordPress (en borrador salvo que se pida publicar).",
        "label": "Creando entrada",
        "handler": wp_crear_post_handler,
    },
    {
        "name": "wp_actualizar_post",
        "risk_level": "medium",
        "requires_confirmation": True,
        "parameters": {
            "id": "int",
            "titulo": "str opcional",
            "contenido": "str opcional",
            "estado": "str opcional",
            "slug": "str opcional",
            "extracto": "str opcional",
        },
        "description": "Actualiza una entrada del WordPress (solo lo que se pase).",
        "label": "Actualizando entrada",
        "handler": wp_actualizar_post_handler,
    },
    {
        "name": "wp_borrar_post",
        "risk_level": "medium",
        "requires_confirmation": True,
        "parameters": {"id": "int id de la entrada"},
        "description": "Manda una entrada del WordPress a la papelera.",
        "label": "Borrando entrada",
        "handler": wp_borrar_post_handler,
    },
    {
        "name": "wp_listar_paginas",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"busqueda": "str opcional", "limite": "int opcional 1-50"},
        "description": "Lista páginas del WordPress.",
        "label": "Listando páginas",
        "handler": wp_listar_paginas_handler,
    },
    {
        "name": "wp_listar_medios",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"busqueda": "str opcional", "limite": "int opcional 1-50"},
        "description": "Lista ficheros de la biblioteca de medios del WordPress.",
        "label": "Mirando medios",
        "handler": wp_listar_medios_handler,
    },
    {
        "name": "wp_subir_medio",
        "risk_level": "medium",
        "requires_confirmation": True,
        "parameters": {
            "ruta_local": "str ruta del fichero dentro del servidor",
            "titulo": "str opcional",
        },
        "description": "Sube un fichero del servidor a la biblioteca de medios del WordPress.",
        "label": "Subiendo medio",
        "handler": wp_subir_medio_handler,
    },
    {
        "name": "wp_buscar",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"texto": "str", "limite": "int opcional 1-50"},
        "description": "Busca en todo el WordPress (entradas, páginas y medios).",
        "label": "Buscando en WordPress",
        "handler": wp_buscar_handler,
    },
]
