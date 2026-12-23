"""Pruebas del panel JARVIS Live (boton «Lanzar tests»).

POR QUE ESTE MODULO
-------------------
Estaba en `live_dashboard.py`: el historial de pruebas, su ejecucion y su
endpoint, mezclados con el estado, el chat y las aprobaciones. Se monta con
su propio router desde `live_dashboard.register()`: si falla, el panel
sigue sin pruebas pero con todo lo demas.

Son comprobaciones rapidas y reales: nada de LLM, nada destructivo.
"""

from __future__ import annotations

import asyncio
import logging
import time

from errores import silenciado
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("brain.live_tests")
router = APIRouter()

_ULTIMOS_TESTS: dict = {"t": 0.0, "tests": []}


def register(app) -> None:
    app.include_router(router)


def _ejecutar_selftests(brain) -> list[dict]:
    """Comprobaciones rapidas y reales: nada de LLM, nada destructivo."""
    import socket as _red

    from live_dashboard import _agent_states  # perezoso: evita ciclo

    pruebas: list[dict] = []

    def _check(nombre: str, fn):
        import time as _t

        t0 = _t.monotonic()
        try:
            detalle = fn() or ""
            pruebas.append(
                {
                    "n": nombre,
                    "st": "ok",
                    "d": f"{_t.monotonic() - t0:.1f} s",
                    "t": "ahora",
                    "err": detalle,
                }
            )
            if detalle:
                pruebas[-1]["d"] += f" · {detalle}"[:60]
        except AssertionError as exc:
            pruebas.append(
                {
                    "n": nombre,
                    "st": "skip",
                    "d": f"{_t.monotonic() - t0:.1f} s",
                    "t": "ahora",
                    "err": str(exc)[:200],
                }
            )
        except Exception as exc:
            pruebas.append(
                {
                    "n": nombre,
                    "st": "fail",
                    "d": f"{_t.monotonic() - t0:.1f} s",
                    "t": "ahora",
                    "err": str(exc)[:200],
                }
            )

    def _hay_clave() -> str:
        try:
            from config import Config as _Cfg

            try:
                _Cfg.recargar_claves()
            except Exception as _exc:
                silenciado(_exc, "routes_tests.py._hay_clave")
            import os as _os3

            for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
                if str(getattr(_Cfg, k, "") or _os3.environ.get(k, "") or "").strip():
                    return k.replace("_API_KEY", "")
        except Exception as _exc:
            silenciado(_exc, "routes_tests.py._hay_clave")
        raise AssertionError("Ningún proveedor tiene clave")

    def _sqlite() -> str:
        from memory import sqlite_store as _db

        _db.list_audit(1)
        return "responde"

    def _jarvis() -> str:
        if brain is None:
            raise RuntimeError("sin cerebro")
        return f"PID {__import__('os').getpid()}"

    def _disco() -> str:
        import tempfile as _tf

        with _tf.NamedTemporaryFile(
            dir="/data", prefix=".live-probe", delete=True
        ) as f:
            f.write(b"ok")
        return "/data escribible"

    def _opencode() -> str:
        for host in ("agente", "127.0.0.1"):
            try:
                with _red.create_connection((host, 4096), timeout=2):
                    return f"{host}:4096"
            except OSError:
                continue
        raise AssertionError("Agente no alcanzable en esta red")

    def _detectado() -> str:
        estados = _agent_states()
        if any(str(a.get("name", "")) == "JARVIS" for a in estados):
            return f"{len(estados)} conocidos"
        raise RuntimeError("sin agentes")

    _check("Cerebro en marcha", _jarvis)
    _check("Base de datos", _sqlite)
    _check("JARVIS detectado", _detectado)
    _check("Proveedor de IA con clave", _hay_clave)
    _check("Disco escribible", _disco)
    _check("OpenCode alcanzable", _opencode)
    return pruebas


@router.post("/api/tests/run")
async def api_tests_run(request: Request):
    """Lanza las comprobaciones reales y guarda el resultado."""
    from live_dashboard import _authorized, _not_authorized  # perezoso

    if not _authorized(request):
        return _not_authorized()
    from main import brain

    try:
        pruebas = await asyncio.to_thread(_ejecutar_selftests, brain)
    except Exception:
        log.exception("fallo /api/tests/run")
        return JSONResponse(
            {"ok": False, "error": "No se pudieron lanzar."}, status_code=500
        )
    _ULTIMOS_TESTS["t"] = time.time()
    _ULTIMOS_TESTS["tests"] = pruebas
    ok = sum(1 for p in pruebas if p.get("st") == "ok")
    return JSONResponse(
        {"ok": True, "aprobados": ok, "total": len(pruebas), "tests": pruebas}
    )
