"""Herramientas de ofimática para el LLM (LibreOffice headless).

office_convert crea un fichero nuevo: pide permiso como todo lo que
escribe. office_info solo informa.
"""

import logging

log = logging.getLogger("tools.office")


def office_convert_handler(params: dict) -> dict:
    from integrations import office as _of

    ruta = (params.get("ruta") or "").strip()
    if not ruta:
        raise RuntimeError("Pasa la ruta del documento a convertir.")
    return _of.convertir(
        ruta,
        formato=params.get("formato", "pdf"),
        destino_dir=params.get("destino_dir", ""),
    )


def office_info_handler(params: dict) -> dict:
    from integrations import office as _of

    if _of.disponible():
        return {"ok": True, "disponible": True, "binario": _of.binario()}
    return {
        "ok": True,
        "disponible": False,
        "motivo": (
            "Sin LibreOffice aquí. En Docker viene en la imagen; "
            "en el escritorio hay que instalarlo."
        ),
    }


OFFICE_TOOLS = [
    {
        "name": "office_convert",
        "risk_level": "medium",
        "requires_confirmation": True,
        "parameters": {
            "ruta": "str ruta del documento dentro del servidor",
            "formato": "str opcional: pdf (defecto), docx, xlsx, pptx, odt, ods, odp, txt, html, csv",
            "destino_dir": "str opcional: carpeta de salida",
        },
        "description": "Convierte un documento de ofimática a otro formato con LibreOffice (p. ej. a PDF).",
        "label": "Convirtiendo documento",
        "handler": office_convert_handler,
    },
    {
        "name": "office_info",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Dice si hay LibreOffice disponible para convertir documentos.",
        "label": "Comprobando LibreOffice",
        "handler": office_info_handler,
    },
]
