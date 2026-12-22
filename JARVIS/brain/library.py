"""Biblioteca local de apuntes: indexa carpetas con PDF/DOCX/TXT/MD y responde
con su contenido (colección Qdrant separada `jarvis_docs`).

- Roots persistentes en DATA_DIR/docs_library.json (+ manifiesto mtime/size).
- Indexado incremental en hilo de fondo; búsqueda local rápida por mensaje.
- Si los apuntes no cubren la pregunta, el modelo usa la web (ya tiene tool).
"""

import hashlib
import json
import logging
import os
import threading
import time

from config import DATA_DIR
from errores import silenciado

log = logging.getLogger("library")

# Nombre y ancho historicos (modo lexico). Con embeddings de verdad se usa
# una coleccion por motor y dimension: un vector de 384 y otro de 768 no se
# pueden mezclar en la misma coleccion sin romper la busqueda.
_COLECCION_HISTORICA = "jarvis_docs"
_DIM_HISTORICA = 384


def _docs_espacio() -> tuple[str, int]:
    """Coleccion y ancho de vector de los apuntes, segun el motor activo."""
    try:
        from memory.semantic import semantic_memory

        return semantic_memory.espacio(_COLECCION_HISTORICA)
    except Exception:
        return _COLECCION_HISTORICA, _DIM_HISTORICA


_CHUNK = 1000
_OVERLAP = 120
_MAX_FILES = 500
_MAX_BYTES = 50 * 1024 * 1024
_DOC_EXTS = {".pdf", ".docx", ".odt", ".txt", ".md", ".markdown", ".rtf"}

_manifest_path = os.path.join(str(DATA_DIR), "docs_library.json")
_lock = threading.Lock()
_indexing = {"running": False, "done": 0, "total": 0}


def _load_manifest() -> dict:
    try:
        with open(_manifest_path, encoding="utf-8") as f:
            d = json.load(f)
            if isinstance(d, dict):
                d.setdefault("roots", [])
                d.setdefault("nc_roots", [""])
                d.setdefault("files", {})
                return d
    except Exception as e:
        log.debug("manifest corrupto, defaults: %s", e)
    return {"roots": [], "nc_roots": [""], "files": {}}


def _save_manifest(d: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_manifest_path), exist_ok=True)
        tmp = _manifest_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, _manifest_path)
    except Exception as e:
        log.debug("manifest: %s", e)


def get_roots() -> list[str]:
    return [r for r in _load_manifest().get("roots", []) if isinstance(r, str)]


def set_roots(roots: list[str]) -> list[str]:
    clean = []
    for r in roots:
        r = os.path.abspath(os.path.expandvars(str(r or "").strip().strip('"')))
        if r and os.path.isdir(r) and r not in clean:
            clean.append(r)
    with _lock:
        m = _load_manifest()
        m["roots"] = clean
        _save_manifest(m)
    return clean


def stats() -> dict:
    m = _load_manifest()
    files = m.get("files", {})
    return {
        "roots": m.get("roots", []),
        "files": len(files),
        "chunks": sum(
            int(v.get("chunks", 0)) for v in files.values() if isinstance(v, dict)
        ),
        "categorias": categorias_stats(),
        "indexador": estado_indexador(),
    }


# --------------------------------------------------------------------------- #
# Categorías (FASE 6).
# El índice vectorial sigue siendo el de siempre; esto es lo que responde a
# "¿qué hay de Docker?" o "muéstrame la documentación de este proyecto".
#
# La categoría se deduce de la RUTA del documento con reglas explícitas, no
# con un modelo: es determinista, se puede explicar y no depende de que haya
# un LLM. Y es revisable: `reasignar_categoria()` la cambia a mano y esa
# gana, porque lo que dijo una persona manda sobre lo que deduce una regla.
# --------------------------------------------------------------------------- #
CATEGORIAS = (
    "arquitectura",
    "configuracion",
    "docker",
    "red",
    "servicios",
    "convenciones",
    "troubleshooting",
    "seguridad",
    "infraestructura",
    "proyecto",
    "documentacion",
    "otras",
)

# (categoria, palabras que la identifican en la ruta o el nombre).
_REGLAS = (
    ("docker", ("docker", "compose", "dockerfile", "container")),
    (
        "infraestructura",
        ("infra", "kubernetes", "k8s", "terraform", "ansible", "nginx", "systemd"),
    ),
    (
        "red",
        ("red", "network", "firewall", "dns", "vpn", "proxy", "puerto", "networking"),
    ),
    (
        "seguridad",
        (
            "seguridad",
            "security",
            "auth",
            "permiso",
            "permission",
            "firewall",
            "secret",
            "cve",
        ),
    ),
    (
        "troubleshooting",
        (
            "troubleshoot",
            "diagnostico",
            "diagnostic",
            "error",
            "fallo",
            "problema",
            "faq",
            "solucion",
        ),
    ),
    ("configuracion", ("config", "settings", ".env", "variables", "ajustes")),
    (
        "arquitectura",
        (
            "arquitectura",
            "architecture",
            "design",
            "diseño",
            "diagrama",
            "modelo",
            "schema",
        ),
    ),
    ("servicios", ("servicio", "service", "api", "endpoint", "servidor")),
    (
        "convenciones",
        (
            "convencion",
            "convencion",
            "estilo",
            "style",
            "guide",
            "guia",
            "normas",
            "linter",
            "reglas",
        ),
    ),
    ("documentacion", ("readme", "doc", "manual", "guia", "guía", "wiki", "changelog")),
)

# Extensiones que delatan documentación.
_ES_DOC = (".md", ".rst", ".txt", ".adoc", ".pdf", ".docx")


def deducir_categoria(ruta: str) -> str:
    """Categoría deducida de la ruta. Determinista y explicable."""
    r = (ruta or "").replace("\\", "/").lower()
    nombre = r.rsplit("/", 1)[-1]
    for categoria, claves in _REGLAS:
        for clave in claves:
            if clave in nombre:
                return categoria
    for categoria, claves in _REGLAS:
        for clave in claves:
            if clave in r:
                return categoria
    # Un .md suelto dentro de una carpeta de proyecto es de ese proyecto.
    if nombre.endswith(_ES_DOC):
        partes = [p for p in r.split("/") if p]
        if len(partes) > 1:
            return "proyecto"
    if r.endswith(_ES_DOC):
        return "documentacion"
    return "proyecto"


def registrar_documento(
    ruta: str,
    categoria: str = "",
    proyecto: str = "",
    estado: str = "ok",
    detalle: str = "",
) -> dict:
    """Anota un documento: su categoría, de qué proyecto es y si se pudo leer.

    Se llama al indexar. Si el documento no se pudo leer, se guarda con
    estado='ilegible' y su motivo: es preferible que se vea que hay algo que
    no entró en el índice a que falte sin explicación.
    """
    if not ruta:
        return {"ok": False, "error": "Falta la ruta."}
    cat = categoria or deducir_categoria(ruta)
    if cat not in CATEGORIAS:
        cat = "otras"
    try:
        from memory import sqlite_store as db

        with db.get_conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO knowledge_docs "
                "(ruta, categoria, proyecto, mtime, estado, detalle, indexado) "
                "VALUES (?,?,?,?,?,?,?)",
                (ruta, cat, proyecto, time.time(), estado, detalle[:300], time.time()),
            )
            c.commit()
        return {"ok": True, "ruta": ruta, "categoria": cat}
    except Exception as exc:
        log.debug("no pude registrar el documento %s: %s", ruta, exc)
        return {"ok": False, "error": str(exc)[:120]}


def listar_documentos(
    categoria: str = "", proyecto: str = "", estado: str = "", limite: int = 100
) -> list[dict]:
    cond, vals = [], []
    if categoria:
        cond.append("categoria = ?")
        vals.append(categoria)
    if proyecto:
        cond.append("proyecto = ?")
        vals.append(proyecto)
    if estado:
        cond.append("estado = ?")
        vals.append(estado)
    donde = ("WHERE " + " AND ".join(cond)) if cond else ""
    vals.append(max(1, min(1000, int(limite))))
    try:
        from memory import sqlite_store as db

        with db.get_conn() as c:
            filas = c.execute(
                f"SELECT * FROM knowledge_docs {donde} ORDER BY ruta LIMIT ?",
                tuple(vals),
            ).fetchall()
        return [dict(f) for f in filas]
    except Exception as exc:
        log.debug("listar documentos: %s", exc)
        return []


def reasignar_categoria(ruta: str, categoria: str, proyecto: str = "") -> dict:
    """Cambia la categoría a mano. Lo decided una personas gana a la regla."""
    if categoria not in CATEGORIAS:
        return {
            "ok": False,
            "error": f"Categoría no válida. Usa: {', '.join(CATEGORIAS)}",
        }
    try:
        from memory import sqlite_store as db

        with db.get_conn() as c:
            c.execute(
                "UPDATE knowledge_docs SET categoria=?, proyecto=COALESCE(?,proyecto) "
                "WHERE ruta=?",
                (categoria, proyecto or None, ruta),
            )
            c.commit()
        return {"ok": True, "ruta": ruta, "categoria": categoria}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}


def buscar_por_categoria(categoria: str, limite: int = 5) -> list[dict]:
    """Documentos de una categoría. Si hay índice vectorial, con su texto."""
    docs = listar_documentos(categoria=categoria, limite=limite * 3)
    salida = []
    for d in docs:
        item = {
            "name": d["ruta"].rsplit("/", 1)[-1],
            "path": d["ruta"],
            "categoria": d["categoria"],
            "proyecto": d["proyecto"],
            "text": "",
            "score": 0.0,
            "origen": "indice_documentos",
        }
        if d.get("detalle"):
            item["text"] = d["detalle"]
        salida.append(item)
        if len(salida) >= limite:
            break
    return salida


def categorias_stats() -> dict:
    """Cuántos documentos hay por categoría (y cuáles están ilegibles)."""
    salida = {c: 0 for c in CATEGORIAS}
    ilegibles = 0
    for d in listar_documentos(limite=5000):
        salida[d["categoria"]] = salida.get(d["categoria"], 0) + 1
        if d["estado"] != "ok":
            ilegibles += 1
    return {"por_categoria": salida, "ilegibles": ilegibles}


def estado_indexador() -> dict:
    """Lo que está indexando ahora mismo, para verlo en el centro de mando."""
    return {
        "corriendo": bool(_indexing.get("running")),
        "hechos": int(_indexing.get("done") or 0),
        "total": int(_indexing.get("total") or 0),
    }


def limpiar_categorias() -> int:
    """Olvida las categorías de documentos que ya no están en el manifiesto."""
    m = _load_manifest()
    archivos = set((m.get("files") or {}).keys())
    try:
        from memory import sqlite_store as db

        with db.get_conn() as c:
            filas = c.execute("SELECT ruta FROM knowledge_docs").fetchall()
            borrados = 0
            for (ruta,) in filas:
                if ruta not in archivos:
                    c.execute("DELETE FROM knowledge_docs WHERE ruta=?", (ruta,))
                    borrados += 1
            c.commit()
        return borrados
    except Exception as exc:
        log.debug("limpiar categorías: %s", exc)
        return 0


def _embed(text: str) -> list[float]:
    from memory.semantic import semantic_memory

    return semantic_memory._embed(text)


def _preparar(client):
    """Devuelve el nombre ACTUAL de la coleccion, creandola si hace falta.

    Se llama antes de cada upsert y no solo al abrir el cliente: si Gemini
    falla a mitad de indexado, la memoria baja a lexico y cambia de coleccion.
    Sin esto, el siguiente trozo se escribiria en una coleccion que no existe
    (o, peor, con 384 dimensiones en la de 768).
    """
    nombre, ancho = _docs_espacio()
    try:
        if not client.collection_exists(nombre):
            from qdrant_client.models import Distance, VectorParams

            client.create_collection(
                collection_name=nombre,
                vectors_config=VectorParams(size=ancho, distance=Distance.COSINE),
            )
    except Exception as e:
        log.debug("docs collection: %s", e)
    return nombre


def _client():
    from memory.semantic import _HAS_QDRANT, semantic_memory

    if not _HAS_QDRANT:
        return None
    c = semantic_memory._ensure()
    if not c:
        return None
    _preparar(c)
    return c


def _extract_text(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".txt", ".md", ".markdown"):
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return f.read(60000)
    # PDF/DOCX/ODT/RTF vía file_reader del overlay (texto; sin imágenes aquí).
    import file_reader

    res = file_reader.preview(path)
    if isinstance(res, dict) and res.get("ok"):
        return str(res.get("text", ""))[:60000]
    return ""


def _chunks(text: str) -> list[str]:
    paras = [p.strip() for p in text.replace("\r", "").split("\n\n") if p.strip()]
    if not paras:
        return []
    out, cur = [], ""
    for p in paras:
        if len(cur) + len(p) + 2 <= _CHUNK:
            cur = (cur + "\n\n" + p).strip()
        else:
            if cur:
                out.append(cur)
            while len(p) > _CHUNK:
                out.append(p[:_CHUNK])
                p = p[_CHUNK - _OVERLAP :]
            cur = p
    if cur:
        out.append(cur)
    return [c for c in out if len(c.strip()) > 40]


def _point_id(path: str, idx: int) -> int:
    h = hashlib.md5(f"{path}#{idx}".encode()).hexdigest()[:12]
    return int(h, 16) % (1 << 63)


def _iter_files(roots: list[str]):
    seen = 0
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                if seen >= _MAX_FILES:
                    return
                ext = os.path.splitext(fn)[1].lower()
                if ext not in _DOC_EXTS:
                    continue
                fp = os.path.join(dirpath, fn)
                try:
                    if os.path.getsize(fp) > _MAX_BYTES:
                        continue
                except Exception as _exc:
                    silenciado(_exc, "library.py._iter_files")
                    continue
                seen += 1
                yield fp


def index_roots(
    roots: list[str] | None = None, force: bool = False, progress_cb=None
) -> dict:
    """Indexa (incremental salvo force). Devuelve resumen."""
    client = _client()
    if client is None:
        return {"ok": False, "reason": "Qdrant no disponible"}
    roots = roots if roots is not None else get_roots()
    roots = [r for r in roots if os.path.isdir(r)]
    if not roots:
        return {"ok": False, "reason": "Sin carpetas configuradas"}
    with _lock:
        manifest = _load_manifest()
    indexed = manifest.get("files", {})
    try:
        from qdrant_client.models import PointStruct
    except Exception as e:
        return {"ok": False, "reason": f"Qdrant models: {e}"}

    files = list(_iter_files(roots))
    _indexing.update(running=True, done=0, total=len(files))
    added_files, added_chunks, skipped = 0, 0, 0
    current_paths = set()
    try:
        for fp in files:
            current_paths.add(fp)
            try:
                st = os.stat(fp)
                sig = {"mtime": st.st_mtime, "size": st.st_size}
            except Exception as _exc:
                silenciado(_exc, "library.py.index_roots")
                continue
            old = indexed.get(fp)
            if (
                not force
                and isinstance(old, dict)
                and old.get("mtime") == sig["mtime"]
                and old.get("size") == sig["size"]
            ):
                skipped += 1
                _indexing["done"] += 1
                if progress_cb:
                    progress_cb(_indexing["done"], _indexing["total"])
                continue
            try:
                text = _extract_text(fp)
            except Exception as e:
                log.debug("index %s: %s", fp, e)
                continue
            chs = _chunks(text)
            if not chs:
                continue
            pts = []
            for i, ch in enumerate(chs):
                try:
                    vec = _embed(ch)
                except Exception as _exc:
                    silenciado(_exc, "library.py.index_roots")
                    continue
                if not vec:
                    continue
                pts.append(
                    PointStruct(
                        id=_point_id(fp, i),
                        vector=vec,
                        payload={
                            "path": fp,
                            "name": os.path.basename(fp),
                            "text": ch[:1500],
                        },
                    )
                )
            if pts:
                try:
                    client.upsert(_preparar(client), pts)
                except Exception as e:
                    log.debug("upsert %s: %s", fp, e)
                    continue
            indexed[fp] = {
                "mtime": sig["mtime"],
                "size": sig["size"],
                "chunks": len(pts),
            }
            added_files += 1
            added_chunks += len(pts)
            _indexing["done"] += 1
            if progress_cb:
                progress_cb(_indexing["done"], _indexing["total"])
        # Purgar archivos que ya no existen
        try:
            from qdrant_client.models import FieldCondition, Filter, MatchValue

            for fp in [k for k in indexed if k not in current_paths]:
                try:
                    client.delete(
                        _preparar(client),
                        points_filter=Filter(
                            must=[
                                FieldCondition(key="path", match=MatchValue(value=fp))
                            ]
                        ),
                    )
                except Exception as e:
                    log.debug("purge local %s: %s", fp, e)
                indexed.pop(fp, None)
        except Exception as e:
            log.debug("purge: %s", e)
        with _lock:
            manifest = _load_manifest()
            manifest["files"] = indexed
            _save_manifest(manifest)
    finally:
        _indexing["running"] = False
    return {
        "ok": True,
        "files": added_files,
        "chunks": added_chunks,
        "skipped": skipped,
        "total": len(files),
    }


def index_in_background(roots=None, force=False, emit=None) -> bool:
    """Lanza indexado en daemon thread. False si ya corre."""
    if _indexing["running"]:
        return False

    def _run():
        def _prog(done, total):
            if emit and total and done in (1, total // 2, total):
                try:
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": f"Indexando apuntes, señor: {done}/{total} archivos…",
                        }
                    )
                except Exception as e:
                    log.debug("emit progreso: %s", e)

        try:
            res = index_roots(roots, force, _prog)
            if emit:
                if res.get("ok"):
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": f"Biblioteca lista, señor: {res['files']} archivos nuevos "
                            f"({res['chunks']} fragmentos, {res['skipped']} ya estaban).",
                        }
                    )
                else:
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": f"No pude indexar, señor: {res.get('reason', 'error')}.",
                        }
                    )
        except Exception as e:
            log.debug("index bg: %s", e)
            if emit:
                try:
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": f"El indexado falló, señor: {e}",
                        }
                    )
                except Exception as e2:
                    log.debug("emit fallo: %s", e2)

    threading.Thread(target=_run, daemon=True, name="docs-index").start()
    return True


def search_docs(query: str, limit: int = 3) -> list[dict]:
    """Trozos relevantes: [{name, path, text, score}]."""
    client = _client()
    if client is None:
        return []
    try:
        vec = _embed(query)
        hits = client.query_points(
            collection_name=_preparar(client), query=vec, limit=limit
        ).points
        out = []
        for p in hits:
            pl = p.payload or {}
            if pl.get("text"):
                out.append(
                    {
                        "name": pl.get("name", "?"),
                        "path": pl.get("path", ""),
                        "text": pl.get("text", "")[:1500],
                        "score": round(float(p.score), 4),
                    }
                )
        return out
    except Exception as e:
        log.debug("search docs: %s", e)
        return []


def forget_all() -> None:
    """Olvida roots e índice (la próxima indexación parte de cero)."""
    try:
        client = _client()
        if client is not None:
            try:
                client.delete_collection(_preparar(client))
            except Exception as e:
                log.debug("forget drop collection: %s", e)
    finally:
        with _lock:
            old = _load_manifest()
            _save_manifest(
                {"roots": [], "nc_roots": old.get("nc_roots", [""]), "files": {}}
            )


# --------------------------------------------------------------------------- #
# Nextcloud como fuente de la biblioteca: indexado incremental + auto-refresh.
# Las entradas viven en el mismo manifiesto (clave "nc://ruta", firma
# modified+size de WebDAV) y en la misma colección Qdrant, así el modelo
# responde con su contenido igual que con los apuntes locales.
# --------------------------------------------------------------------------- #
_NC_MAX_DEPTH = 4
_NC_MAX_FILES = 300
_NC_MAX_BYTES = 20 * 1024 * 1024
_NC_AUTO_EVERY_SEC = 30 * 60
_nc_loop_started = False


def get_nc_roots() -> list[str]:
    roots = _load_manifest().get("nc_roots", [""])
    out = []
    for r in roots:
        if not isinstance(r, str):
            continue
        r = r.strip().strip("/")
        if r not in out:
            out.append(r)
    return out or [""]


def set_nc_roots(roots: list[str]) -> list[str]:
    clean = []
    for r in roots or []:
        if not isinstance(r, str):
            continue
        r = r.strip().strip("/")
        if r not in clean:
            clean.append(r)
    if not clean:
        clean = [""]
    with _lock:
        m = _load_manifest()
        m["nc_roots"] = clean
        _save_manifest(m)
    return clean


def nc_stats() -> dict:
    files = _load_manifest().get("files", {})
    nc = {
        k: v
        for k, v in files.items()
        if isinstance(k, str) and k.startswith("nc://") and isinstance(v, dict)
    }
    return {
        "roots": get_nc_roots(),
        "files": len(nc),
        "chunks": sum(int(v.get("chunks", 0)) for v in nc.values()),
    }


def _nc_walk(nc_root: str, _depth: int = 0, _out=None, _count=None):
    """Recorre WebDAV en profundidad limitada. Devuelve [(path, size, modified)]."""
    from urllib.parse import unquote

    from integrations.raspberry import nextcloud_list

    if _out is None:
        _out = []
    if _count is None:
        _count = [0]
    if _depth > _NC_MAX_DEPTH or _count[0] >= _NC_MAX_FILES:
        return _out
    try:
        res = nextcloud_list(nc_root)
    except Exception as e:
        log.debug("nc walk %s: %s", nc_root, e)
        return _out
    if not isinstance(res, dict) or res.get("error"):
        return _out
    base = (nc_root or "").strip().strip("/")
    for it in res.get("items") or []:
        if not isinstance(it, dict):
            continue
        try:
            name = unquote(it.get("name") or "")
        except Exception:
            name = it.get("name") or ""
        if not name:
            continue
        if base and name.strip().lower() == base.split("/")[-1].strip().lower():
            continue  # la propia carpeta viene como primer item
        rel = f"{base}/{name}" if base else name
        if it.get("type") == "folder":
            _nc_walk(rel, _depth + 1, _out, _count)
        else:
            _count[0] += 1
            _out.append((rel, int(it.get("size") or 0), it.get("modified") or ""))
            if _count[0] >= _NC_MAX_FILES:
                return _out
    return _out


def _nc_cache_path(nc_path: str, ext: str) -> str:
    h = hashlib.md5(nc_path.encode("utf-8", errors="ignore")).hexdigest()[:16]
    d = os.path.join(str(DATA_DIR), "nc_cache")
    os.makedirs(d, exist_ok=True)
    safe_ext = "".join(c for c in (ext or "")[:6] if c.isalnum() or c == ".") or ".bin"
    return os.path.join(d, f"{h}{safe_ext}")


def index_nextcloud(
    paths: list[str] | None = None, force: bool = False, progress_cb=None
) -> dict:
    """Indexa Nextcloud (incremental salvo force). Devuelve resumen."""
    client = _client()
    if client is None:
        return {"ok": False, "reason": "Qdrant no disponible"}
    roots = paths if paths is not None else get_nc_roots()
    with _lock:
        manifest = _load_manifest()
    indexed = manifest.get("files", {})
    try:
        from qdrant_client.models import PointStruct
    except Exception as e:
        return {"ok": False, "reason": f"Qdrant models: {e}"}

    cands = []
    for r in roots:
        cands.extend(_nc_walk(r))
    if not cands:
        # ¿sin credenciales o raíz vacía? distinguir para no mentir.
        try:
            from integrations.raspberry import nextcloud_list

            probe = nextcloud_list(roots[0] if roots else "")
            if isinstance(probe, dict) and probe.get("error"):
                return {"ok": False, "reason": probe["error"]}
        except Exception as e:
            return {"ok": False, "reason": str(e)}
        return {
            "ok": True,
            "files": 0,
            "chunks": 0,
            "skipped": 0,
            "total": 0,
            "note": "Nextcloud sin documentos indexables",
        }
    _indexing.update(running=True, done=0, total=len(cands))
    added_files, added_chunks, skipped = 0, 0, 0
    current_keys = set()
    try:
        from integrations.raspberry import nextcloud_download_bytes

        for nc_path, size, modified in cands:
            key = f"nc://{nc_path}"
            current_keys.add(key)
            if size and size > _NC_MAX_BYTES:
                _indexing["done"] += 1
                continue
            ext = os.path.splitext(nc_path)[1].lower()
            if ext not in _DOC_EXTS:
                _indexing["done"] += 1
                continue
            old = indexed.get(key)
            if (
                not force
                and isinstance(old, dict)
                and old.get("mtime") == modified
                and old.get("size") == size
            ):
                skipped += 1
                _indexing["done"] += 1
                if progress_cb:
                    progress_cb(_indexing["done"], _indexing["total"])
                continue
            try:
                dl = nextcloud_download_bytes(nc_path)
            except Exception as e:
                log.debug("nc dl %s: %s", nc_path, e)
                _indexing["done"] += 1
                continue
            if not isinstance(dl, dict) or dl.get("error") or not dl.get("data"):
                _indexing["done"] += 1
                continue
            try:
                local = _nc_cache_path(nc_path, ext)
                with open(local, "wb") as f:
                    f.write(dl["data"])
                text = _extract_text(local)
            except Exception as e:
                log.debug("nc extract %s: %s", nc_path, e)
                _indexing["done"] += 1
                continue
            chs = _chunks(text)
            if not chs:
                _indexing["done"] += 1
                continue
            pts = []
            for i, ch in enumerate(chs):
                try:
                    vec = _embed(ch)
                except Exception as _exc:
                    silenciado(_exc, "library.py.index_nextcloud")
                    continue
                if not vec:
                    continue
                pts.append(
                    PointStruct(
                        id=_point_id(key, i),
                        vector=vec,
                        payload={
                            "path": key,
                            "name": os.path.basename(nc_path),
                            "text": ch[:1500],
                            "source": "nextcloud",
                        },
                    )
                )
            if pts:
                try:
                    client.upsert(_preparar(client), pts)
                except Exception as e:
                    log.debug("nc upsert %s: %s", nc_path, e)
                    _indexing["done"] += 1
                    continue
            indexed[key] = {"mtime": modified, "size": size, "chunks": len(pts)}
            added_files += 1
            added_chunks += len(pts)
            _indexing["done"] += 1
            if progress_cb:
                progress_cb(_indexing["done"], _indexing["total"])
        # Purgar lo que ya no está en Nextcloud
        try:
            from qdrant_client.models import FieldCondition, Filter, MatchValue

            for fp in [
                k
                for k in indexed
                if isinstance(k, str)
                and k.startswith("nc://")
                and k not in current_keys
            ]:
                try:
                    client.delete(
                        _preparar(client),
                        points_filter=Filter(
                            must=[
                                FieldCondition(key="path", match=MatchValue(value=fp))
                            ]
                        ),
                    )
                except Exception as e:
                    log.debug("purge nc %s: %s", fp, e)
                indexed.pop(fp, None)
        except Exception as e:
            log.debug("nc purge: %s", e)
        with _lock:
            manifest = _load_manifest()
            manifest["files"] = indexed
            _save_manifest(manifest)
    finally:
        _indexing["running"] = False
    return {
        "ok": True,
        "files": added_files,
        "chunks": added_chunks,
        "skipped": skipped,
        "total": len(cands),
    }


def index_nextcloud_background(emit=None, force: bool = False) -> bool:
    """Indexa Nextcloud en hilo daemon. False si ya hay un indexado en curso."""
    if _indexing["running"]:
        return False

    def _run():
        try:
            res = index_nextcloud(force=force)
            if emit:
                if res.get("ok"):
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": f"Nextcloud indexado, señor: {res['files']} archivos nuevos "
                            f"({res['chunks']} fragmentos, {res['skipped']} ya estaban).",
                        }
                    )
                else:
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": f"No pude indexar el Nextcloud, señor: {res.get('reason', 'error')}.",
                        }
                    )
        except Exception as e:
            log.debug("nc index bg: %s", e)
            if emit:
                try:
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": f"El indexado del Nextcloud falló, señor: {e}",
                        }
                    )
                except Exception as e2:
                    log.debug("emit nc fail: %s", e2)

    threading.Thread(target=_run, daemon=True, name="nc-index").start()
    return True


def start_nc_auto_loop(every_sec: int = _NC_AUTO_EVERY_SEC) -> bool:
    """Bucle daemon: re-indexa Nextcloud (incremental) cada `every_sec`.
    Así los cambios nuevos se detectan solos."""
    global _nc_loop_started
    if _nc_loop_started:
        return True
    _nc_loop_started = True

    def _loop():
        time.sleep(60)  # deja asentarse al arranque
        while True:
            try:
                index_nextcloud()
            except Exception as e:
                log.debug("nc auto loop: %s", e)
            time.sleep(every_sec)

    threading.Thread(target=_loop, daemon=True, name="nc-auto-index").start()
    return True
