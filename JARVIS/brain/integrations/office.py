"""LibreOffice headless: convertir documentos (a PDF y otros formatos).

En Docker viene instalado en la imagen (ver Dockerfile). En el escritorio
se usa el que haya instalado; si no hay ninguno, se dice y punto.
Sin shell: la ruta va como argumento, nunca concatenada.
"""

import logging
import os
import shutil
import subprocess
import tempfile

log = logging.getLogger("integrations.office")

_FORMATOS = {"pdf", "docx", "xlsx", "pptx", "odt", "ods", "odp", "txt", "html", "csv"}
_EXTS = {
    ".doc",
    ".docx",
    ".odt",
    ".rtf",
    ".txt",
    ".html",
    ".htm",
    ".xls",
    ".xlsx",
    ".ods",
    ".csv",
    ".ppt",
    ".pptx",
    ".odp",
    ".pdf",
}


def binario():
    """Ruta de soffice/libreoffice o cadena vacía."""
    for nombre in ("soffice", "libreoffice"):
        ruta = shutil.which(nombre)
        if ruta:
            return ruta
    return ""


def disponible():
    return bool(binario())


def convertir(origen, formato="pdf", destino_dir=""):
    """Convierte un documento. Devuelve dict con 'ruta' o con 'error'.

    Si destino_dir no se da, el PDF sale junto al original cuando se
    puede escribir ahí (en el NAS los montajes son de solo lectura y
    entonces cae a un temporal del contenedor y se avisa).
    """
    if not disponible():
        return {
            "error": (
                "Sin LibreOffice en este equipo: en Docker viene "
                "en la imagen; reconstrúyela. En el escritorio, "
                "instala LibreOffice."
            )
        }
    if not origen or not os.path.isfile(origen):
        return {"error": f"No existe ese fichero: {origen}"}
    formato = (formato or "pdf").lower().strip().lstrip(".")
    if formato not in _FORMATOS:
        return {
            "error": (
                f"Formato '{formato}' no soportado: {', '.join(sorted(_FORMATOS))}."
            )
        }
    base, ext = os.path.splitext(os.path.basename(origen))
    if ext.lower() not in _EXTS:
        return {"error": f"No convierto '{ext}': solo documentos de ofimática."}
    if ext.lower() == "." + formato and formato in ("pdf",):
        return {"error": "Ya está en ese formato."}
    salida = (destino_dir or "").strip()
    if salida:
        try:
            os.makedirs(salida, exist_ok=True)
        except Exception as e:
            return {"error": f"No puedo crear {salida}: {e}"}
    else:
        propia = os.path.dirname(os.path.abspath(origen))
        try:
            with tempfile.TemporaryFile(dir=propia):
                pass
            salida = propia
        except Exception:
            salida = os.path.join(tempfile.gettempdir(), "jarvis-office")
            os.makedirs(salida, exist_ok=True)
    cmd = [
        binario(),
        "--headless",
        "--norestore",
        "--convert-to",
        formato,
        "--outdir",
        salida,
        origen,
    ]
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, timeout=180, check=False
        )
    except subprocess.TimeoutExpired:
        return {"error": "LibreOffice tardó demasiado (>3 min)."}
    excepto = f"{formato}"
    esperada = os.path.join(salida, base + "." + excepto)
    if p.returncode != 0 or not os.path.isfile(esperada):
        detalle = ((p.stderr or "") + (p.stdout or "")).strip()[-300:]
        return {"error": (f"LibreOffice no pudo convertirlo. {detalle}")}
    return {
        "ok": True,
        "ruta": esperada,
        "bytes": os.path.getsize(esperada),
        "temporal": os.path.dirname(os.path.abspath(origen)) != salida,
    }
