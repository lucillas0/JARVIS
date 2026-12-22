"""WordPress vía REST API + contraseña de aplicación (sin plugin necesario).

Lo que pide: gestionar el WordPress desde JARVIS esté donde esté el
cerebro (también desde Docker). La REST API viene en el núcleo desde
la 4.7 y las contraseñas de aplicación desde la 5.6: no hay que
instalar ningún plugin. Si un plugin de seguridad bloquea /wp-json,
hay que permitirlo ahí; JARVIS lo dice en el error.

Credenciales SOLO en .env (WORDPRESS_*), jamás en logs.
Crear la contraseña en el WordPress: Usuarios → Perfil → Contraseñas
de aplicación.
"""

import logging
import mimetypes
import os

log = logging.getLogger("integrations.wordpress")


def _cfg():
    try:
        from config import Config

        return {
            "url": (Config.WORDPRESS_URL or "").strip().rstrip("/"),
            "user": (Config.WORDPRESS_USER or "").strip(),
            "app_password": (Config.WORDPRESS_APP_PASSWORD or "").strip(),
        }
    except Exception:
        log.warning("WordPress: sin Config, usando env directo.")
        return {
            "url": os.environ.get("WORDPRESS_URL", "").strip().rstrip("/"),
            "user": os.environ.get("WORDPRESS_USER", "").strip(),
            "app_password": os.environ.get("WORDPRESS_APP_PASSWORD", "").strip(),
        }


def _base():
    c = _cfg()
    if not c["url"] or not c["user"] or not c["app_password"]:
        return None, (
            "WordPress sin configurar: faltan WORDPRESS_URL, "
            "WORDPRESS_USER o WORDPRESS_APP_PASSWORD en el .env."
        )
    return c["url"] + "/wp-json", ""


def _req(method, ruta, params=None, datos=None, fichero=None):
    """Petición autenticada. Devuelve (json, '') o (None, 'motivo')."""
    base, fallo = _base()
    if fallo:
        return None, fallo
    try:
        import requests
        from requests.auth import HTTPBasicAuth
    except Exception:
        return None, "Sin requests aquí: en Docker viene instalado."
    c = _cfg()
    try:
        kw = {
            "auth": HTTPBasicAuth(c["user"], c["app_password"].replace(" ", "")),
            "params": params or {},
            "timeout": 25,
        }
        if fichero is not None:
            nombre, contenido, tipo = fichero
            kw["data"] = contenido
            kw["headers"] = {
                "Content-Disposition": f"attachment; filename={nombre}",
                "Content-Type": tipo or "application/octet-stream",
            }
        elif datos is not None:
            kw["json"] = datos
        r = requests.request(method, base + ruta, **kw)
    except Exception as e:
        return None, f"No llego al WordPress ({e}). ¿URL mal o sin red?"
    if r.status_code == 401:
        return None, (
            "El WordPress dice 401: usuario o contraseña de aplicación incorrectos."
        )
    if r.status_code == 404:
        return None, (
            "El WordPress dice 404 en la REST API: revisa que la "
            "URL sea la raíz del sitio y que ningún plugin de "
            "seguridad bloquee /wp-json (o activa los permalinks)."
        )
    if r.status_code >= 400:
        return None, f"El WordPress devolvió {r.status_code}: {r.text[:200]}"
    try:
        return r.json(), ""
    except Exception:
        return None, "El WordPress no devolvió JSON."


def _limpio(html):
    import re as _re

    txt = _re.sub(r"<[^>]+>", " ", html or "")
    txt = txt.replace("&nbsp;", " ").replace("&amp;", "&")
    return _re.sub(r"\s+", " ", txt).strip()


def _resumen_post(p):
    titulo = p.get("title") or {}
    return {
        "id": p.get("id"),
        "titulo": _limpio(
            titulo.get("rendered") if isinstance(titulo, dict) else titulo
        ),
        "enlace": p.get("link", ""),
        "estado": p.get("status", ""),
        "fecha": (p.get("date") or "")[:10],
        "extracto": _limpio((p.get("excerpt") or {}).get("rendered", ""))[:220],
    }


def info():
    """Datos del sitio (título, descripción)."""
    j, err = _req("GET", "/")
    if err:
        return {"error": err}
    return {
        "ok": True,
        "sitio": str(j.get("name", "")),
        "descripcion": str(j.get("description", "")),
        "url": str(j.get("url", "")),
    }


def listar_posts(estado="publish", busqueda="", limite=10):
    """Últimas entradas (borradores con estado='draft')."""
    try:
        limite = max(1, min(50, int(limite or 10)))
    except Exception:
        limite = 10
    params = {"per_page": limite, "orderby": "date", "order": "desc"}
    if estado in ("publish", "draft", "pending", "private", "any"):
        params["status"] = estado
    if busqueda:
        params["search"] = busqueda
    j, err = _req("GET", "/wp/v2/posts", params=params)
    if err:
        return {"error": err}
    return {"ok": True, "total": len(j), "posts": [_resumen_post(p) for p in j]}


def leer_post(post_id):
    """Entrada completa (contenido en texto, sin HTML)."""
    j, err = _req("GET", f"/wp/v2/posts/{int(post_id)}")
    if err:
        return {"error": err}
    contenido = j.get("content") or {}
    r = _resumen_post(j)
    r["contenido"] = _limpio(contenido.get("rendered", ""))
    return {"ok": True, "post": r}


def crear_post(
    titulo, contenido, estado="draft", slug="", extracto="", categorias=(), etiquetas=()
):
    """Crea una entrada. Por defecto en borrador: publicar es explícito."""
    if not (titulo or "").strip() and not (contenido or "").strip():
        return {"error": "Sin título ni contenido no hay entrada."}
    if estado not in ("draft", "pending", "publish", "private"):
        estado = "draft"
    datos = {"title": titulo, "content": contenido, "status": estado}
    if slug:
        datos["slug"] = slug
    if extracto:
        datos["excerpt"] = extracto
    if categorias:
        datos["categories"] = list(categorias)
    if etiquetas:
        datos["tags"] = list(etiquetas)
    j, err = _req("POST", "/wp/v2/posts", datos=datos)
    if err:
        return {"error": err}
    r = _resumen_post(j)
    return {
        "ok": True,
        "post": r,
        "aviso": (
            "Publicada."
            if estado == "publish"
            else "Guardada en borrador, sin publicar."
        ),
    }


def actualizar_post(
    post_id, titulo=None, contenido=None, estado=None, slug=None, extracto=None
):
    """Cambia lo que se le pase (lo demás queda igual)."""
    datos = {}
    if titulo is not None:
        datos["title"] = titulo
    if contenido is not None:
        datos["content"] = contenido
    if estado in ("draft", "pending", "publish", "private"):
        datos["status"] = estado
    if slug:
        datos["slug"] = slug
    if extracto is not None:
        datos["excerpt"] = extracto
    if not datos:
        return {"error": "Nada que cambiar: pasa título, contenido o estado."}
    j, err = _req("POST", f"/wp/v2/posts/{int(post_id)}", datos=datos)
    if err:
        return {"error": err}
    return {"ok": True, "post": _resumen_post(j)}


def borrar_post(post_id):
    """Manda la entrada a la papelera (no la borra del todo)."""
    j, err = _req("DELETE", f"/wp/v2/posts/{int(post_id)}")
    if err:
        return {"error": err}
    return {
        "ok": True,
        "papelera": True,
        "id": int(post_id),
        "titulo": _resumen_post(j).get("titulo", ""),
    }


def listar_paginas(busqueda="", limite=10):
    """Páginas del sitio."""
    try:
        limite = max(1, min(50, int(limite or 10)))
    except Exception:
        limite = 10
    params = {"per_page": limite}
    if busqueda:
        params["search"] = busqueda
    j, err = _req("GET", "/wp/v2/pages", params=params)
    if err:
        return {"error": err}
    return {"ok": True, "total": len(j), "paginas": [_resumen_post(p) for p in j]}


def listar_medios(busqueda="", limite=10):
    """Ficheros de la biblioteca de medios."""
    try:
        limite = max(1, min(50, int(limite or 10)))
    except Exception:
        limite = 10
    params = {"per_page": limite}
    if busqueda:
        params["search"] = busqueda
    j, err = _req("GET", "/wp/v2/media", params=params)
    if err:
        return {"error": err}
    out = []
    for m in j:
        out.append(
            {
                "id": m.get("id"),
                "titulo": _limpio((m.get("title") or {}).get("rendered", "")),
                "tipo": m.get("mime_type", ""),
                "enlace": m.get("source_url", ""),
                "fecha": (m.get("date") or "")[:10],
            }
        )
    return {"ok": True, "total": len(out), "medios": out}


def subir_medio(ruta_local, titulo=""):
    """Sube un fichero del contenedor a la biblioteca de medios."""
    import os as _os

    if not ruta_local or not _os.path.isfile(ruta_local):
        return {"error": f"No existe ese fichero en el servidor: {ruta_local}"}
    if _os.path.getsize(ruta_local) > 50 * 1024 * 1024:
        return {"error": "Más de 50 MB no subo: el WordPress lo rechazaría."}
    nombre = _os.path.basename(ruta_local)
    tipo = mimetypes.guess_type(nombre)[0]
    with open(ruta_local, "rb") as f:
        contenido = f.read()
    j, err = _req("POST", "/wp/v2/media", fichero=(nombre, contenido, tipo))
    if err:
        return {"error": err}
    if titulo:
        _req("POST", f"/wp/v2/media/{j.get('id')}", datos={"title": titulo})
    return {"ok": True, "id": j.get("id"), "enlace": j.get("source_url", "")}


def buscar(texto, limite=10):
    """Busca en todo el sitio (entradas, páginas y medios)."""
    try:
        limite = max(1, min(50, int(limite or 10)))
    except Exception:
        limite = 10
    j, err = _req("GET", "/wp/v2/search", params={"search": texto, "per_page": limite})
    if err:
        return {"error": err}
    out = [
        {
            "id": r.get("id"),
            "tipo": r.get("subtype", r.get("type", "")),
            "titulo": _limpio(r.get("title", "")),
            "enlace": r.get("url", ""),
        }
        for r in j
    ]
    return {"ok": True, "total": len(out), "resultados": out}
