"""Memoria persistente (Mem0 OSS) y sus APIs.

POR QUE ESTE MODULO
-------------------
Estaba en `main.py`, entre la pizarra y el asistente de instalacion: seis
endpoints que leen y borran todo lo que JARVIS sabe del señor, mezclados
con el WebSocket y el chat. Como la pizarra antes que el, se monta con su
propio router: si falla, JARVIS sigue sin memoria externa pero con todo
lo demas (la local de SQLite/Qdrant no vive aqui).

PIDE TOKEN siempre: quien entre aqui puede leer y borrar los recuerdos.
El token es el de brain/auth.py, el mismo que protege /api/config y el
WebSocket. La UI de administracion vive en la pestaña MEMORY de /config,
no aqui: no hay una segunda pagina que mantener.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("brain.memoria")
router = APIRouter()


def register(app) -> None:
    app.include_router(router)


def _mem_manager():
    from memory.manager import manager

    return manager()


@router.get("/api/memory")
async def api_memory_list(request: Request, q: str = "", limite: int = 200):
    """Todo lo que JARVIS recuerda, o lo que case con q."""
    from main import _exige_token  # perezoso: evita ciclo

    if not _exige_token(request):
        return JSONResponse({"ok": False, "error": "sin token"}, status_code=401)
    m = _mem_manager()
    try:
        if q:
            recs = m.search(q, limit=max(1, min(int(limite), 50)))
        else:
            recs = m.get_all(limit=max(1, min(int(limite), 500)))
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:160]}, status_code=500)
    return {"ok": True, "total": len(recs), "recuerdos": recs, "estado": m.estado()}


@router.post("/api/memory")
async def api_memory_add(request: Request, payload: dict):
    from main import _exige_token  # perezoso: evita ciclo

    if not _exige_token(request):
        return JSONResponse({"ok": False, "error": "sin token"}, status_code=401)
    m = _mem_manager()
    texto = (payload or {}).get("texto", "")
    r = m.add(texto, categoria=(payload or {}).get("categoria", ""))
    return JSONResponse(r, status_code=200 if r.get("ok") else 400)


@router.post("/api/memory/search")
async def api_memory_search(request: Request, payload: dict):
    from main import _exige_token  # perezoso: evita ciclo

    if not _exige_token(request):
        return JSONResponse({"ok": False, "error": "sin token"}, status_code=401)
    m = _mem_manager()
    q = (payload or {}).get("consulta") or (payload or {}).get("q") or ""
    try:
        limite = max(1, min(int((payload or {}).get("limite", 10) or 10), 50))
    except (TypeError, ValueError):
        limite = 10
    recs = m.search(q, limit=limite)
    return {"ok": True, "consulta": q, "total": len(recs), "recuerdos": recs}


@router.put("/api/memory/{memory_id}")
async def api_memory_update(request: Request, memory_id: str, payload: dict):
    from main import _exige_token  # perezoso: evita ciclo

    if not _exige_token(request):
        return JSONResponse({"ok": False, "error": "sin token"}, status_code=401)
    m = _mem_manager()
    r = m.update(memory_id, (payload or {}).get("texto", ""))
    return JSONResponse(r, status_code=200 if r.get("ok") else 400)


@router.delete("/api/memory/{memory_id}")
async def api_memory_delete(request: Request, memory_id: str):
    from main import _exige_token  # perezoso: evita ciclo

    if not _exige_token(request):
        return JSONResponse({"ok": False, "error": "sin token"}, status_code=401)
    m = _mem_manager()
    r = m.delete(memory_id)
    return JSONResponse(r, status_code=200 if r.get("ok") else 400)


@router.post("/api/memory/clear")
async def api_memory_clear(request: Request):
    """Borra TODA la memoria. Sin vuelta atrás, por eso es POST y no DELETE."""
    from main import _exige_token  # perezoso: evita ciclo

    if not _exige_token(request):
        return JSONResponse({"ok": False, "error": "sin token"}, status_code=401)
    m = _mem_manager()
    r = m.clear()
    return JSONResponse(r, status_code=200 if r.get("ok") else 400)
