"""Rutas del panel JARVIS Live; reutiliza el cerebro y sus servicios actuales."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import subprocess
import time
from pathlib import Path
from threading import Lock

from auth import autenticado, origen_permitido
from config import BRAIN_DIR
from errores import silenciado
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from memory import sqlite_store as db

log = logging.getLogger("brain.live")
router = APIRouter()
LIVE_DIR = Path(__file__).resolve().parent / "live"
_SCHEDULE_LOCK = Lock()


def register(app) -> None:
    """Monta las rutas de JARVIS Live en el FastAPI existente."""
    app.include_router(router)
    # El ciclo de desarrollo con OpenCode cuelga de aquí, con su propio router
    # y su propio candado: si falla, JARVIS Live sigue funcionando igual.
    try:
        from orchestrator import routes as dev_routes

        app.include_router(dev_routes.router)
        log.info("Ciclo de desarrollo con OpenCode montado en /api/dev")
    except Exception:
        log.exception("no pude montar el ciclo de desarrollo con OpenCode")
    try:
        from command import routes as cmd_routes

        app.include_router(cmd_routes.router)
        log.info("Centro de mando montado en /api/cmd")
    except Exception:
        log.exception("no pude montar el centro de mando")
    try:
        from ai_gateway import routes as ai_routes

        app.include_router(ai_routes.router)
        log.info("AI Gateway montado en /api/ai")
    except Exception:
        log.exception("no pude montar el AI Gateway")
    try:
        from routes_tests import register as _registrar_tests

        _registrar_tests(app)
        log.info("Pruebas de Live montadas en /api/tests")
    except Exception:
        log.exception("no pude montar las pruebas de Live")
    log.info("Centro de operaciones JARVIS Live montado en /live")
    _arrancar_gestores()


def _arrancar_gestores() -> None:
    """Engancha Agent Manager y Resource Manager entre sí y con el bus.

    Se hace aquí porque este es el sitio donde ya se montan el resto de
    sistemas del centro de mando. El enganche es corto y, si algo falla, JARVIS
    sigue arrancando: un gestor que no está es un gestor que no decide, no un
    cerebro que no arranca.
    """
    try:
        import agent_manager as _agentes
        import resource_manager as _recursos

        try:
            from main import brain

            _agentes.conectar_bus(brain.emit)
            _recursos.conectar(brain.emit)
        except Exception as exc:
            log.debug("gestores sin bus por ahora: %s", exc)
            _agentes.conectar_bus(lambda _e: None)
            _recursos.conectar(lambda _e: None)

        # El Resource Manager puede BAJAR el tope de trabajos a la vez, pero
        # nunca subirlo por encima del que puso el señor.
        _agentes.conectar_limite(_recursos.limite_concurrencia)

        # Que se sepa qué se quedó a medias al reiniciar.
        recup = _agentes.recuperar_al_arrancar()
        if recup.get("marcados_atascados"):
            log.info(
                "Trabajos de agentes marcados como atascados al arrancar: %s",
                recup["marcados_atascados"],
            )
        _recursos.revisar(forzar=True)
        try:
            import resource_manager as _rm

            _rm.arrancar_revisor(60.0)
        except Exception as _e:
            log.debug("revisor de recursos: %s", _e)

        log.info(
            "Agent Manager y Resource Manager en marcha (nivel %s)", _recursos.nivel()
        )
    except Exception:
        log.exception("no pude arrancar los gestores; JARVIS sigue sin ellos")


def _authorized(request: Request) -> bool:
    """El mismo candado que el resto: cabecera, query o cookie de sesion.

    Antes solo miraba la cabecera y la query, asi que con la sesion por
    cookie (que es como entra el navegador ahora) el panel se cargaba y sus
    llamadas a la API contestaban 401.
    """
    return origen_permitido(request.headers.get("origin")) and autenticado(request)


def _not_authorized() -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": "Sesión no autorizada. Recarga JARVIS Live."},
        status_code=401,
        headers={"Cache-Control": "no-store"},
    )


def _agent_states() -> list[dict]:
    try:
        import apps

        states = apps.estado()
        names = {
            "jarvis": ("JARVIS", "Asistente"),
            "agent_opencode": ("OpenCode", "Agente de programación"),
            "integration_claude": ("Claude / editor", "Agente o editor"),
            "agent_codex": ("Codex", "Agente de programación"),
            "freebuff": ("Freebuff", "Agente de programación"),
            "agent_cursor": ("Cursor", "Editor"),
            "agent_amp": ("Amp", "Agente de programación"),
            "agent_hermes": ("Hermes", "Agente"),
            "agent_copilot": ("Copilot", "Agente de programación"),
            "agent_muse": ("Muse", "Agente"),
        }
        result = []
        for key, (name, description) in names.items():
            detected = states.get(key, {})
            active = (
                bool(detected.get("activa")) if isinstance(detected, dict) else False
            )
            result.append(
                {
                    "id": key,
                    "name": name,
                    "description": description,
                    "status": "activo" if active else "inactivo",
                    "processes": detected.get("procesos", []) if active else [],
                }
            )
        return result
    except Exception as exc:
        log.debug("No se pudo consultar la detección existente de agentes: %s", exc)
        return []


def _resource_state() -> dict:
    resources = {
        "cpu": None,
        "ram": None,
        "ram_used": None,
        "ram_total": None,
        "gpu": None,
        "vram": None,
        "temperature": None,
        "source": "psutil",
    }
    try:
        import psutil

        resources["cpu"] = round(psutil.cpu_percent(interval=None))
        memory = psutil.virtual_memory()
        resources["ram"] = round(memory.percent)
        resources["ram_used"] = round(memory.used / (1024**3), 1)
        resources["ram_total"] = round(memory.total / (1024**3), 1)
    except Exception as exc:
        log.debug("Métricas de sistema no disponibles: %s", exc)
        resources["source"] = "no_disponible"
    return resources


def _git_changes() -> list[dict]:
    """Lee el estado Git real sin asumir un repositorio ni modificarlo."""
    try:
        root = str(Path(BRAIN_DIR).resolve().parent)
        result = subprocess.run(
            [
                "git",
                "-C",
                root,
                "status",
                "--short",
                "--untracked-files=normal",
                "--",
                "brain",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
            check=False,
        )
        if result.returncode:
            return []
        changes = []
        for line in result.stdout.splitlines()[:20]:
            if len(line) < 4:
                continue
            code, path = line[:2].strip() or "?", line[3:].strip()
            changes.append({"path": path[:220], "action": code[:8]})
        return changes
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.debug("Estado Git no disponible: %s", exc)
        return []


def _approval_list(brain) -> list[dict]:
    pending: list[dict] = []
    try:
        engine = getattr(brain, "risk", None)
        if engine is not None:
            with getattr(engine, "_pending_lock", _SCHEDULE_LOCK):
                pending_risk = list(engine._pending.items())[-10:]
            for action_id, item in pending_risk:
                if (
                    item.result is not None
                    or time.monotonic() >= item.created_at + item.timeout_seconds
                ):
                    continue
                pending.append(
                    {
                        "id": action_id,
                        "kind": "confirmation",
                        "action": str(getattr(item, "tool_name", "Acción protegida"))[
                            :80
                        ],
                        "description": str(item.description)[:400],
                        "risk": str(getattr(item, "risk_level", "sensitive"))[:24],
                        "requester": "Tool Manager de JARVIS",
                        "task": "Acción protegida por el motor de permisos",
                        "remaining_seconds": max(
                            0,
                            int(
                                item.timeout_seconds
                                - (
                                    time.monotonic()
                                    - getattr(item, "created_at", time.monotonic())
                                )
                            ),
                        ),
                    }
                )
    except Exception as exc:
        log.debug("No se pudieron leer confirmaciones pendientes: %s", exc)
    try:
        from memory import selfheal

        pending_ids = list(getattr(selfheal, "_approvals", {}))[-10:]
        errors = selfheal.list_errors(50, only_pending=True)
        error_items = {item.get("id"): item for item in errors}
        for item_id in pending_ids:
            item = error_items.get(item_id, {})
            pending.append(
                {
                    "id": str(item_id),
                    "kind": "selfheal",
                    "action": "Permitir una reparación",
                    "description": str(
                        item.get("error", "JARVIS solicita reparar un error crítico.")
                    )[:400],
                    "risk": "sensitive",
                    "requester": str(item.get("source", "Autocorrector de JARVIS"))[
                        :100
                    ],
                    "task": str(selfheal._plan_for(item))[:240]
                    if item
                    else "Reparación del sistema",
                    "remaining_seconds": 90,
                }
            )
    except Exception as exc:
        log.debug("No se pudieron consultar permisos de autocorrección: %s", exc)
    return pending


def _safe_float(value, default: float = 0.0) -> float:
    try:
        number = float(value or 0)
        # NaN no es igual a si mismo: hay que cazarlo aparte (un NaN colado
        # en el panel valdria como 0 y descuadraria las graficas sin avisar).
        if math.isnan(number) or abs(number) == float("inf"):
            return default
        return number
    except (TypeError, ValueError, OverflowError):
        return default


def _scheduled_tasks() -> list[dict]:
    """Muestra tareas persistentes del planificador existente; no inventa controles."""
    try:
        from tools.auto_tools import _load_tasks

        with _SCHEDULE_LOCK:
            source = _load_tasks()
    except Exception as exc:
        log.debug("No se pudo consultar el planificador actual: %s", exc)
        return []
    result = []
    safe_tasks = [task for task in source if isinstance(task, dict)]
    for task in sorted(safe_tasks, key=lambda item: _safe_float(item.get("run_at")))[
        :30
    ]:
        name = str(task.get("name", "tarea"))[:80]
        run_at = _safe_float(task.get("run_at"))
        repeat = task.get("repeat")
        result.append(
            {
                "id": hashlib.sha256(f"{name}:{run_at}".encode()).hexdigest()[:12],
                "name": name,
                "description": str(task.get("message", ""))[:200],
                "state": "pausada"
                if task.get("paused")
                else (
                    "programada" if run_at > time.time() else "pendiente de ejecución"
                ),
                "paused": bool(task.get("paused")),
                "run_at": run_at,
                "repeat": int(repeat)
                if isinstance(repeat, (int, float)) and repeat > 0
                else None,
                "agent": "JARVIS",
            }
        )
    return result


def _auditar(accion: str, detalle: str) -> None:
    """Deja rastro de las ordenes del panel: quien programa que queda escrito.

    Las acciones en si son de bajo riesgo (crear una fila, despertad al
    planificador); el permiso de verdad se decide al ejecutarse, con el
    RiskEngine de siempre.
    """
    try:
        db.add_audit(
            "live:" + accion, {"origen": "panel"}, "low", True, "success", detalle[:300]
        )
    except Exception as e:
        log.debug("auditoria live: %s", e)


def _read_recent_events(brain) -> list[dict]:
    with brain._live_event_lock:
        return list(brain._live_events)[-40:]


def _audit_events() -> list[dict]:
    """Los eventos persistentes salen de la auditoría SQL que ya usa Tool Manager."""
    try:
        rows = db.list_audit(limit=60)
    except Exception as exc:
        log.debug("Auditoría reciente no disponible: %s", exc)
        return []
    result = []
    for row in rows:
        risk = str(row.get("risk_level", "low"))
        outcome = str(row.get("result", ""))
        result.append(
            {
                "id": f"audit-{row.get('id', '')}",
                "at": str(row.get("created_at", "")),
                "category": "permisos"
                if risk == "sensitive" or row.get("confirmed")
                else "errores"
                if outcome == "failed"
                else "tareas",
                "title": str(row.get("action_type", "Acción JARVIS"))[:100],
                "detail": {
                    "success": "Acción completada",
                    "failed": "La acción falló",
                    "cancelled": "Acción cancelada",
                    "timeout": "Tiempo de confirmación agotado",
                }.get(outcome, "Acción registrada en la auditoría de JARVIS"),
                "risk": risk,
            }
        )
    return result


@router.get("/live")
@router.get("/live/")
async def live_page(request: Request):
    if not origen_permitido(request.headers.get("origin")):
        raise HTTPException(status_code=403, detail="Origen no autorizado")
    index = LIVE_DIR / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=503, detail="JARVIS Live no está instalado")
    html = index.read_text(encoding="utf-8")
    # live.js ya manda la cabecera en sus fetch, pero se inyecta tambien el
    # envoltorio por si algun script nuevo de la pagina llama a la API sin
    # usarla: es el mismo criterio que el resto de paginas del brain.
    import auth as _auth_live
    from main import _inyecta_token

    _ruta = str(_auth_live.token_path())
    # Muestra la ruta absoluta del token de sesion en la vista Sistema, para
    # que el señor sepa donde encontrarlo sin tener que buscar.
    _frag = (
        f'<script>window.JARVIS_TOKEN_PATH={_ruta!r};document.addEventListener("DOMContentLoaded",'
        f'function(){{var e=document.getElementById("sis-token-path");if(e)e.textContent={_ruta!r};}});'
        "</script>"
    )
    html = _inyecta_token(html) + _frag
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@router.get("/live/{asset:path}")
async def live_asset(asset: str, request: Request):
    if not origen_permitido(request.headers.get("origin")):
        raise HTTPException(status_code=403, detail="Origen no autorizado")
    base = LIVE_DIR.resolve()
    target = (base / asset).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise HTTPException(status_code=404, detail="Recurso no encontrado")
    return FileResponse(target, headers={"Cache-Control": "no-cache"})


def _estado_jaula() -> dict:
    """De que tipo es la jaula del agente de codigo.

    - "kernel": el agente corre en un espacio de nombres o en su propio
      contenedor, donde el sistema esta en solo lectura. No se puede saltar.
    - "reglas": el guardian comprueba lo que el comando hace y lo veta. Es
      una comprobacion: si el guardian tiene un hueco, el agente escribe.

    La diferencia es la que de verdad importa, asi que se mide y se dice,
    en vez de llamar "sandbox" a las dos.
    """
    try:
        from jaula import estado_jaula

        return estado_jaula()
    except Exception as exc:
        return {"tipo": "desconocida", "detalle": str(exc)[:120], "kernel": False}


@router.get("/api/live/overview")
async def live_overview(request: Request):
    if not _authorized(request):
        return _not_authorized()
    from main import brain

    with brain._live_task_lock:
        live_tasks = [dict(task) for task in brain._live_tasks.values()]
        for t in live_tasks:
            t.pop("message", None)
        recent = [dict(task) for task in brain._live_done]
    health = {
        "online": True,
        "active_clients": len(brain.clients),
        "uptime_seconds": max(0, int(time.time() - brain._live_started_at)),
        "voice": str(getattr(brain.voice, "state", "desconectada") or "desconectada"),
        "voice_available": brain.voice is not None,
        "discord": bool(getattr(brain, "discord", None)),
        # De que tipo es la jaula del agente de codigo: del kernel o de
        # reglas. Se mide, no se supone (ver jaula.estado_jaula).
        "jaula": _estado_jaula(),
        "active_tasks": live_tasks,
        # brain._live_tasks solo contiene trabajos abiertos (al terminar se
        # sacan al historial), asi que su tamaño YA es el contador.
        "tareas_en_marcha": len(live_tasks),
        "trabajos_agente_en_marcha": _trabajos_agente_en_marcha(),
        "recent_tasks": recent,
        "scheduled_tasks": _scheduled_tasks(),
        "approvals": _approval_list(brain),
        "agents": _agent_states(),
        "resources": _resource_state(),
        "changes": await asyncio.to_thread(_git_changes),
        "events": await asyncio.to_thread(lambda: _read_recent_events(brain)),
        "audit_events": _audit_events(),
    }
    return JSONResponse(health, headers={"Cache-Control": "no-store"})


def _trabajos_agente_en_marcha() -> int:
    """Cuantos trabajos de agentes siguen abiertos ahora mismo.

    Es el contador que faltaba: la vista Agentes decia quienes estan
    instalados, pero no cuantos trabajan. Si el recuento falla, vale 0
    antes que romper el overview entero."""
    try:
        import agent_manager as _am

        return len(_am.trabajos_activos())
    except Exception:
        return 0


def _hace(ts: float) -> str:
    """Reloj en palabras para la pagina nueva de /live."""
    try:
        delta = max(0, int(time.time() - float(ts or 0)))
    except (TypeError, ValueError):
        return "—"
    if delta < 60:
        return "ahora"
    if delta < 3600:
        return f"hace {delta // 60} min"
    if delta < 86400:
        return f"hace {delta // 3600} h"
    return f"hace {delta // 86400} d"


def _duracion(desde: float) -> str:
    try:
        total = max(0, int(time.time() - float(desde or time.time())))
    except (TypeError, ValueError):
        return "—"
    horas, resto = divmod(total, 3600)
    minutos = resto // 60
    if horas:
        return f"{horas} h {minutos} min"
    return f"{max(1, minutos)} min"


def _asignados() -> dict:
    """Modelos asignados por tarea (FAST/GENERAL/REASONING/VISION)."""
    base = {"fast": "—", "general": "—", "reasoning": "—", "vision": "—"}
    try:
        from ai_gateway import registry as _reg

        asign = {
            str(a.get("tarea", "")).upper(): a
            for a in (_reg.configurados() or [])
            if isinstance(a, dict)
        }
        for clave, tarea in (
            ("fast", "FAST"),
            ("general", "GENERAL"),
            ("reasoning", "REASONING"),
            ("vision", "VISION"),
        ):
            mid = str((asign.get(tarea) or {}).get("model", "") or "")
            base[clave] = mid[:80] if mid else "—"
    except Exception as _exc:
        silenciado(_exc, "live_dashboard.py._asignados")
    return base


def _catalogo() -> list[dict]:
    """Catalogo de modelos disponibles para los desplegables de /live."""
    salida: list[dict] = []
    try:
        from ai_gateway import registry as _reg

        cat = _reg.todos() or []
        if isinstance(cat, dict):
            cat = list(cat.values())
        for m in cat:
            if isinstance(m, dict) and m.get("model"):
                salida.append(
                    {
                        "id": str(m["model"])[:120],
                        "nombre": str(m.get("display_name") or m["model"])[:120],
                        "ctx": int(m.get("context_window") or 0),
                    }
                )
    except Exception as _exc:
        silenciado(_exc, "live_dashboard.py._catalogo")
    return salida


def _failover() -> bool:
    try:
        from ai_gateway import registry as _reg

        return bool(_reg.fallback_activo())
    except Exception:
        return True


def _diff_de_fichero(root: str, ruta: str) -> list[str]:
    """Primeras lineas del diff real de un fichero; vacio si no se puede."""
    try:
        objetivo = Path(root) / ruta
        if not str(objetivo.resolve()).startswith(str(Path(root).resolve())):
            return []
        if not objetivo.is_file():
            return ["+ (fichero nuevo sin versionar)"]
        resultado = subprocess.run(
            ["git", "-C", root, "diff", "--no-color", "-U2", "--", ruta],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
        )
        if resultado.returncode:
            return []
        return resultado.stdout.splitlines()[:40]
    except (OSError, subprocess.TimeoutExpired):
        return []
    except Exception:
        return []


def _estado_nuevo(brain) -> dict:
    """El JSON que espera la pagina nueva de /live (API + "/state").

    Todo sale de los mismos servicios que ya usa el panel antiguo: nada
    inventado. Lo que no se mide no se pone (listas vacias, "—"), y la
    propia pagina lo ensena como ausencia, no como dato.
    """
    import os as _os
    import platform as _plataforma
    import shutil as _disco
    import socket as _red

    estado: dict = {}

    # --- metricas ---
    try:
        recursos = _resource_state()
    except Exception:
        recursos = {}
    try:
        uso_disco = _disco.disk_usage("/")
        disco_pct = (
            round(uso_disco.used / uso_disco.total * 100) if uso_disco.total else 0
        )
        tienda = (
            f"{round(uso_disco.used / 1024**3, 1)}"
            f"/{round(uso_disco.total / 1024**3, 1)} GB"
        )
    except Exception:
        disco_pct, tienda = None, "—"
    try:
        import psutil as _psutil

        nucleos = _psutil.cpu_count() or "—"
        procesos = len(_psutil.pids())
    except Exception:
        nucleos, procesos = "—", "—"
    ram = recursos.get("ram")
    try:
        ram_txt = f"{recursos.get('ram_used', '—')}/{recursos.get('ram_total', '—')} GB"
    except Exception:
        ram_txt = "—"
    estado["m"] = {
        "cpu": recursos.get("cpu"),
        "ram": ram,
        "ramTxt": ram_txt,
        "gpu": None,
        "gpuTxt": "sin datos de GPU",
        "disk": disco_pct,
        "net": "—",
        "cores": nucleos,
        "store": tienda,
        "procs": procesos,
    }

    # --- tareas en marcha e historial ---
    tareas: list[dict] = []
    try:
        with brain._live_task_lock:
            en_marcha = [dict(t) for t in brain._live_tasks.values()]
            terminadas = [dict(t) for t in brain._live_done]
    except Exception:
        en_marcha, terminadas = [], []
    for t in en_marcha:
        tareas.append(
            {
                "txt": str(t.get("name", "Trabajo de JARVIS"))[:200],
                "ws": str(t.get("description", "") or "JARVIS")[:120],
                "done": False,
                "run": True,
                "p": t.get("progress") or 0,
                "t": _hace(t.get("started_at", 0)),
            }
        )
    for t in terminadas:
        tareas.append(
            {
                "txt": str(t.get("name", "Trabajo de JARVIS"))[:200],
                "ws": "historial",
                "done": not t.get("failed"),
                "t": _hace(t.get("ended_at", 0)),
            }
        )
    try:
        for t in _scheduled_tasks():
            tareas.append(
                {
                    "txt": str(t.get("name", "tarea"))[:200],
                    "ws": str(t.get("description", "") or "planificador")[:120],
                    "done": False,
                    "t": str(t.get("state", ""))[:60],
                }
            )
    except Exception as _exc:
        silenciado(_exc, "live_dashboard.py._estado_nuevo")
    estado["tasks"] = tareas
    # Contadores que ve el panel: trabajos abiertos de verdad, no instalados.
    estado["trabajos_agente_en_marcha"] = _trabajos_agente_en_marcha()
    estado["plan"] = []

    # --- cambios reales del repo ---
    cambios: list[dict] = []
    revisados = _revisados_leer()
    try:
        raiz = str(Path(BRAIN_DIR).resolve().parent)
    except Exception:
        raiz = ""
    try:
        for c in _git_changes():
            codigo = str(c.get("action", ""))
            letra = (
                "D"
                if "D" in codigo
                else ("A" if ("A" in codigo or codigo == "??") else "M")
            )
            ruta_c = str(c.get("path", ""))[:220]
            cambios.append(
                {
                    "f": ruta_c,
                    "k": letra,
                    "a": 0,
                    "d": 0,
                    "task": "git",
                    "t": "",
                    "st": "ok" if ruta_c in revisados else "pend",
                    "diff": _diff_de_fichero(raiz, ruta_c),
                }
            )
    except Exception as _exc:
        silenciado(_exc, "live_dashboard.py._estado_nuevo")
    estado["changes"] = cambios

    # --- aprobaciones pendientes: preguntas y permisos ---
    try:
        pendientes = _approval_list(brain)
    except Exception:
        pendientes = []
    preguntas, perms = [], []
    for p in pendientes:
        descripcion = str(p.get("description", "Acción protegida"))[:300]
        contexto = str(p.get("task", ""))[:120]
        preguntas.append(
            {
                "q": descripcion,
                "ctx": contexto,
                "opts": ["Permitir", "Denegar"],
                "pid": str(p.get("id", "")),
            }
        )
        perms.append({**p, "description": descripcion})
    estado["questions"] = preguntas
    try:
        from authz import activas

        alcances = [
            [str(a.get("alcance") or ""), str(a.get("decision") or "").upper()]
            for a in activas()
        ]
    except Exception as exc:
        log.debug("No se pudieron leer los ámbitos de autorización: %s", exc)
        alcances = []
    estado["perms"] = {"pending": perms, "scopes": alcances, "hist": []}
    # Tareas de desarrollo (OpenCode): las que ve el orquestador, con id para
    # poder iniciarlas, pararlas o restablecerlas desde el panel y el chat.
    try:
        from orchestrator.manager import get_manager as _gm

        gestor = _gm()
        for pregunta in gestor.preguntas_pendientes():
            preguntas.append(
                {
                    **pregunta,
                    "q": pregunta["question"],
                    "ctx": f"OpenCode · {pregunta['task_id']}",
                }
            )
        for permiso in gestor.permisos_pendientes():
            accion = str(permiso.get("action") or "Permiso de OpenCode")
            recurso = str(permiso.get("detail") or permiso.get("message") or "")
            perms.append(
                {
                    "id": permiso["id"],
                    "task_id": permiso["task_id"],
                    "description": f"{accion}: {recurso}" if recurso else accion,
                    "requester": "OpenCode",
                }
            )
        for _t in gestor.listar(20) or []:
            try:
                _st = str(_t.get("status", ""))
                _vivo = _st in (
                    "ANALYZING",
                    "PLANNING",
                    "WAITING_PLAN_APPROVAL",
                    "STARTING_OPENCODE",
                    "RUNNING",
                    "TESTING",
                    "WAITING_PERMISSION",
                    "WAITING_USER",
                    "PAUSED",
                )
                _hecho = _st in ("COMPLETED", "COMPLETED_WITH_WARNINGS")
                tareas.append(
                    {
                        "txt": str(_t.get("idea", "Tarea OpenCode"))[:200],
                        "ws": str(_t.get("project_path") or ""),
                        "done": _hecho,
                        "run": _vivo,
                        "t": _st,
                        "id": str(_t.get("id", "")),
                        "dev": True,
                        "estado": _st,
                        "approved": bool(_t.get("approved")),
                        "detail": str(_t.get("current_action") or ""),
                    }
                )
                for cambio in _t.get("changed_files") or []:
                    cambios.append(
                        {
                            "f": str(cambio["path"]),
                            "k": {"added": "A", "deleted": "D"}.get(
                                cambio.get("action"), "M"
                            ),
                            "a": cambio.get("additions"),
                            "d": cambio.get("deletions"),
                            "task": str(_t.get("id") or ""),
                            "t": str(_t.get("project_path") or ""),
                            "st": "registrado",
                            "project": True,
                        }
                    )
            except Exception as _exc:
                silenciado(_exc, "live_dashboard.py._estado_nuevo")
                continue
    except Exception as _exc:
        silenciado(_exc, "live_dashboard.py._estado_nuevo")

    estado["tareas_en_marcha"] = sum(
        1 for t in tareas if t.get("run") and t.get("estado") != "WAITING_PLAN_APPROVAL"
    )

    # --- historial: auditoria + eventos en vivo ---
    historial: list = []
    try:
        for row in _audit_events():
            categoria = {
                "permisos": "permiso",
                "tareas": "tarea",
                "errores": "sistema",
            }.get(str(row.get("category", "")), "sistema")
            historial.append(
                [
                    str(row.get("title", ""))[:200],
                    str(row.get("at", ""))[:32],
                    categoria,
                ]
            )
    except Exception as _exc:
        silenciado(_exc, "live_dashboard.py._estado_nuevo")
    try:
        with brain._live_event_lock:
            eventos = list(brain._live_events)[-20:]
    except Exception:
        eventos = []
    for e in eventos:
        try:
            categoria = {
                "tareas": "tarea",
                "permisos": "permiso",
                "errores": "sistema",
                "agentes": "sistema",
                "conversación": "sistema",
            }.get(str(e.get("category", "")), "sistema")
            historial.append(
                [str(e.get("title", ""))[:200], _hace(e.get("at", 0)), categoria]
            )
        except Exception as _exc:
            silenciado(_exc, "live_dashboard.py._estado_nuevo")
            continue
    estado["hist"] = historial[:60]
    estado["perms"]["hist"] = [
        [titulo, fecha]
        for titulo, fecha, categoria in historial
        if categoria == "permiso"
    ][:20]
    estado["activity"] = [
        [str(e.get("title", ""))[:200], _hace(e.get("at", 0))]
        for e in eventos[-12:]
        if isinstance(e, dict)
    ]

    # --- agentes detectados de verdad ---
    try:
        detectados = _agent_states()
    except Exception:
        detectados = []
    agentes = []
    for a in detectados:
        try:
            procesos = a.get("processes") or []
            exe = str(procesos[0])[:120] if procesos else None
        except Exception:
            exe = None
        agentes.append(
            [
                str(a.get("name", "?"))[:60],
                str(a.get("description", ""))[:120],
                exe,
                {"c": []},
            ]
        )
    # --- Agent Manager: quien esta ocupado de verdad y cuantos a la vez ---
    # Antes el "En ejecución" del panel era un 0 escrito a mano. Ahora se
    # pregunta al Agent Manager, que lleva la cola real con sus trabajos.
    try:
        from agent_manager import estado as _am_estado

        _am = _am_estado() or {}
    except Exception:
        _am = {}
    try:
        _ocup = {}
        for _ag in _am.get("agentes") or []:
            try:
                if _ag.get("estado") in ("ocupado", "bloqueado"):
                    _ocup[str(_ag.get("nombre", "")).lower()] = {
                        "trabajos": int(_ag.get("trabajos") or 0),
                        "bloqueado": _ag.get("estado") == "bloqueado",
                    }
            except Exception as _exc:
                silenciado(_exc, "live_dashboard.py._estado_nuevo")
                continue
        for _fila in agentes:
            try:
                _info = _ocup.get(str(_fila[0] or "").lower())
                if _info:
                    _fila[3]["ocupado"] = True
                    _fila[3]["trabajos"] = _info["trabajos"]
                    if _info["bloqueado"]:
                        _fila[3]["bloqueado"] = True
            except Exception as _exc:
                silenciado(_exc, "live_dashboard.py._estado_nuevo")
                continue
    except Exception as _exc:
        silenciado(_exc, "live_dashboard.py._estado_nuevo")
    estado["agents"] = agentes
    estado["concurrencia"] = _am.get("concurrencia") or {}

    # --- IA: claves (solo si estan, nunca el valor) ---
    try:
        from config import Config as _Cfg

        try:
            _Cfg.recargar_claves()
        except Exception as _exc:
            silenciado(_exc, "live_dashboard.py._estado_nuevo")
        import os as _os2

        claves = {
            "groq": bool(
                (
                    (getattr(_Cfg, "GROQ_API_KEY", "") or "")
                    or _os2.environ.get("GROQ_API_KEY", "")
                ).strip()
            ),
            "gemini": bool(
                (
                    (getattr(_Cfg, "GEMINI_API_KEY", "") or "")
                    or _os2.environ.get("GEMINI_API_KEY", "")
                ).strip()
            ),
            "openrouter": bool(
                (
                    (getattr(_Cfg, "OPENROUTER_API_KEY", "") or "")
                    or _os2.environ.get("OPENROUTER_API_KEY", "")
                ).strip()
            ),
        }
    except Exception:
        claves = {"groq": False, "gemini": False, "openrouter": False}
    from ai_gateway import stats

    metricas_ia = stats.resumen()
    por_proveedor = metricas_ia.get("por_proveedor", {})
    estado["ia"] = {
        "task": _asignados(),
        "catalogo": _catalogo(),
        "failover": _failover(),
        "req": metricas_ia["peticiones"],
        "err": metricas_ia["fallos"],
        "prov": [
            [
                nombre,
                "clave puesta" if puesta else "sin clave",
                por_proveedor.get(nombre, {}).get("peticiones", 0),
                por_proveedor.get(nombre, {}).get("fallos", 0),
            ]
            for nombre, puesta in claves.items()
        ],
    }

    # --- sistema y estado general ---
    try:
        voz_ok = getattr(getattr(brain, "voice", None), "state", "") not in (
            "",
            None,
            "desconectada",
        )
    except Exception:
        voz_ok = False
    avisos = []
    if not any(claves.values()):
        avisos.append("modelos")
    if not voz_ok:
        avisos.append("voz")
    estado["status"] = "ok" if not avisos else "warn"
    estado["degraded"] = len(avisos)
    try:
        nombre_os = f"{_plataforma.system()} {_plataforma.release()}".strip()
        equipo = _red.gethostname()
    except Exception:
        nombre_os, equipo = "—", "—"
    try:
        with _red.create_connection(("8.8.8.8", 80), timeout=1.5) as s:
            ip = str(s.getsockname()[0])
    except Exception:
        ip = "—"
    procesos_top: list = []
    try:
        import psutil as _ps

        candidatos = []
        for p in _ps.process_iter(["name", "cmdline", "cpu_percent", "memory_info"]):
            try:
                nombre = str(
                    p.info.get("name", "") or " ".join(p.info.get("cmdline", []) or [])
                ).lower()
            except Exception as _exc:
                silenciado(_exc, "live_dashboard.py._estado_nuevo")
                continue
            if any(k in nombre for k in ("jarvis", "opencode", "uvicorn")):
                try:
                    mem_mb = round((p.info.get("memory_info") or [0])[0] / 1024**2)
                except Exception:
                    mem_mb = 0
                candidatos.append((mem_mb, p))
        for mem_mb, p in sorted(candidatos, reverse=True)[:3]:
            try:
                etiqueta = str(p.info.get("name", "proceso") or "proceso")[:40]
                procesos_top.append(
                    [
                        etiqueta,
                        f"PID {p.pid}",
                        f"{p.info.get('cpu_percent', 0)} %",
                        f"{mem_mb} MB",
                    ]
                )
            except Exception as _exc:
                silenciado(_exc, "live_dashboard.py._estado_nuevo")
                continue
    except Exception as _exc:
        silenciado(_exc, "live_dashboard.py._estado_nuevo")
    from orchestrator.service import cli_path

    estado["sys"] = {
        "voz_disponible": voz_ok,
        "opencode_local": bool(cli_path()),
        "opencode_remoto_configurado": bool(
            _os.environ.get("OPENCODE_SERVER_URL", "").strip()
        ),
        "permisos_activos": getattr(brain, "risk", None) is not None,
        "pid": _os.getpid(),
        "up": _duracion(getattr(brain, "_live_started_at", time.time())),
        "os": nombre_os or "—",
        "host": equipo or "—",
        "py": _plataforma.python_version(),
        "ver": str(getattr(getattr(brain, "config", None), "VERSION", "—") or "—")[:24],
        "ip": ip,
        "procs": procesos_top,
    }
    from routes_tests import _ULTIMOS_TESTS as _ut  # perezoso: vive en su modulo

    guardados = _ut.get("tests") or []
    vistos = []
    for p in guardados:
        try:
            vistos.append(
                {
                    "n": str(p.get("n", ""))[:120],
                    "st": str(p.get("st", "skip"))[:8],
                    "d": str(p.get("d", ""))[:40],
                    "err": str(p.get("err", ""))[:300],
                    "t": _hace(_ut.get("t", 0)),
                }
            )
        except Exception as _exc:
            silenciado(_exc, "live_dashboard.py._estado_nuevo")
            continue
    estado["tests"] = vistos
    try:
        from integrations import gmail as _gmail

        _g = _gmail.estado_conexion()
        estado["gmail"] = {
            "conectado": bool(_g.get("conectado")),
            "cuenta": str(_g.get("cuenta", ""))[:120],
            "detalle": str(_g.get("detalle", ""))[:200],
        }
    except Exception as _exc:
        silenciado(_exc, "live_dashboard.py._estado_nuevo")
        estado["gmail"] = {"conectado": False, "cuenta": "", "detalle": "Sin mirar."}
    # No se mandan chat/qdone/dfo/hf/tab: son estado local del navegador.
    # Mandarlos vacios borraba el historial del asistente en cada poll.
    return estado


@router.get("/api/state")
async def api_state(request: Request):
    """El JSON que consume la pagina nueva de /live.

    Solo lectura: las acciones (aprobar, revertir, lanzar...) siguen usando
    sus endpoints propios cuando existan. Si algo falla al medir, se pone
    vacio, nunca inventado.
    """
    if not _authorized(request):
        return _not_authorized()
    from main import brain

    try:
        datos = await asyncio.to_thread(_estado_nuevo, brain)
    except Exception:
        log.exception("no pude armar /api/state")
        return JSONResponse(
            {"ok": False, "error": "Sin datos"},
            status_code=500,
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(datos, headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- #
# Acciones de la pagina nueva: cada boton llama a un sistema real.
# Nada se inventa: si no hay con que resolverlo, se dice con un error claro
# y la pagina lo ensena, en vez de fingir que funciono.
# --------------------------------------------------------------------------- #
def _resolver_aprobacion(brain, texto: str, pid: str, approved: bool) -> dict:
    """Resuelve una confirmacion pendiente (riesgos o autocorrector).

    Primero por identificador, luego por descripcion exacta. Lo que ya no
    esta pendiente (caducado o resuelto) se dice, no se finge.
    """
    pid = (pid or "").strip()
    texto = (texto or "").strip()
    motor = getattr(brain, "risk", None)
    if motor is not None:
        try:
            with getattr(motor, "_pending_lock", _SCHEDULE_LOCK):
                pendientes = dict(motor._pending)
            if pid and pid in pendientes and motor.resolve(pid, approved):
                _auditar(
                    "resolver_permiso",
                    f"{'permitido' if approved else 'denegado'}: {pid}",
                )
                return {"ok": True}
            for aid, item in pendientes.items():
                mismo = texto and str(getattr(item, "description", "")) == texto
                if mismo and motor.resolve(aid, approved):
                    _auditar(
                        "resolver_permiso",
                        f"{'permitido' if approved else 'denegado'}: {texto[:120]}",
                    )
                    return {"ok": True}
        except Exception as exc:
            log.debug("no pude resolver en el motor de riesgos: %s", exc)
    try:
        from memory import selfheal as _sh

        if pid and _sh.resolve_approval(pid, approved):
            _auditar(
                "resolver_permiso", f"{'permitido' if approved else 'denegado'}: {pid}"
            )
            return {"ok": True}
        if texto:
            try:
                errores = _sh.list_errors(50, only_pending=True)
            except Exception:
                errores = []
            for item in errores:
                mismo = str(item.get("error", ""))[:300] == texto[:300]
                if mismo and _sh.resolve_approval(str(item.get("id", "")), approved):
                    _auditar(
                        "resolver_permiso",
                        f"{'permitido' if approved else 'denegado'}: {texto[:120]}",
                    )
                    return {"ok": True}
    except Exception as exc:
        log.debug("no pude resolver en el autocorrector: %s", exc)
    return {
        "ok": False,
        "error": "Ya no está pendiente (caducó o se resolvió). Recarga el panel.",
    }


def _revisados_leer() -> set:
    try:
        import json as _js

        raw = db.get_setting("live_revisados", "")
        datos = _js.loads(raw) if raw else []
        return {str(x) for x in datos} if isinstance(datos, list) else set()
    except Exception:
        return set()


def _revisados_guardar(ruta: str) -> None:
    import json as _js

    vistos = _revisados_leer()
    vistos.add(ruta)
    db.set_setting("live_revisados", _js.dumps(sorted(vistos)[-200:]))


def _repo_root() -> str:
    try:
        return str(Path(BRAIN_DIR).resolve().parent)
    except Exception:
        return ""


def _ruta_segura(raiz: str, ruta: str) -> str:
    """Ruta dentro del repo, sin salidas (..) ni absolutas. Vacio si no vale."""
    ruta = (ruta or "").strip().replace("\\", "/")
    if not ruta or ruta.startswith("/") or ".." in ruta.split("/"):
        return ""
    try:
        destino = (Path(raiz) / ruta).resolve()
        if not str(destino).startswith(str(Path(raiz).resolve())):
            return ""
    except Exception:
        return ""
    return ruta


@router.post("/api/chat")
async def api_chat(request: Request):
    """El asistente contesta de verdad: el mismo _handle del WebSocket."""
    if not _authorized(request):
        return _not_authorized()
    try:
        cuerpo = await request.json()
    except Exception:
        cuerpo = {}
    texto = str((cuerpo or {}).get("text", "") or "")[:2000]
    if not texto.strip():
        return JSONResponse(
            {"ok": False, "error": "Escribe algo primero."}, status_code=400
        )
    try:
        from main import handle_user_message

        respuesta = await asyncio.to_thread(
            handle_user_message, texto, "live", None, False
        )
    except Exception:
        log.exception("fallo /api/chat")
        return JSONResponse(
            {"ok": False, "error": "El cerebro no pudo contestar. Mira los logs."},
            status_code=500,
        )
    return JSONResponse({"ok": True, "reply": str(respuesta or "")})


@router.get("/api/status")
async def api_status(request: Request):
    """Lo que la Interfaz ensena en Herramientas y Proveedores, de verdad."""
    if not _authorized(request):
        return _not_authorized()
    from main import brain

    try:
        herramientas = len(
            getattr(getattr(brain, "tools", None), "_registry", None) or {}
        )
    except Exception:
        herramientas = 0
    try:
        from main import _providers_str

        proveedores = str(_providers_str() or "")[:120]
    except Exception:
        proveedores = ""
    return JSONResponse(
        {"ok": True, "tools": herramientas, "providers": proveedores or "ninguno"},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/metricas")
async def api_metricas(request: Request):
    """Metricas propias y reales: recursos, carga y salud del cerebro.

    Es lo que faltaba para dimensionar sin adivinar: CPU/RAM del equipo,
    peticiones de IA en vuelo, trabajos abiertos y ultimo resultado de las
    comprobaciones. Solo lectura y con token, como todo /api/*.
    """
    if not _authorized(request):
        return _not_authorized()
    from main import brain

    with getattr(brain, "_live_task_lock", _SCHEDULE_LOCK):
        abiertas = len(getattr(brain, "_live_tasks", {}) or {})
    try:
        from ai_gateway import stats as _st

        en_vuelo = int(_st.en_vuelo())
        resumen_ia = _st.resumen(60)
    except Exception:
        en_vuelo, resumen_ia = 0, {}
    try:
        from routes_tests import _ULTIMOS_TESTS as _ut

        tests = {
            "cuando": _ut.get("t", 0.0),
            "total": len(_ut.get("tests") or []),
            "aprobados": sum(
                1 for p in (_ut.get("tests") or []) if p.get("st") == "ok"
            ),
        }
    except Exception:
        tests = {"cuando": 0.0, "total": 0, "aprobados": 0}
    return JSONResponse(
        {
            "ok": True,
            "recursos": _resource_state(),
            "tareas_abiertas": abiertas,
            "trabajos_agente_en_marcha": _trabajos_agente_en_marcha(),
            "ia_en_vuelo": en_vuelo,
            "ia_ultima_hora": resumen_ia,
            "pruebas": tests,
            "uptime_s": max(
                0, int(time.time() - getattr(brain, "_live_started_at", time.time()))
            ),
        },
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/tasks")
async def api_tasks(request: Request):
    """Crea una tarea de desarrollo de verdad (analiza, no ejecuta nada)."""
    if not _authorized(request):
        return _not_authorized()
    try:
        cuerpo = await request.json()
    except Exception:
        cuerpo = {}
    idea = str((cuerpo or {}).get("txt", "") or "")[:2000]
    ws = str((cuerpo or {}).get("ws", "") or "")[:300]
    modelo = str((cuerpo or {}).get("model", "") or "")[:120]
    if not idea.strip():
        return JSONResponse(
            {"ok": False, "error": "Describe la tarea primero."}, status_code=400
        )
    try:
        from tools.dev_task_tools import crear_tarea

        resultado = await asyncio.to_thread(
            crear_tarea, idea.strip(), ws.strip(), modelo.strip()
        )
    except Exception as exc:
        log.exception("fallo /api/tasks")
        return JSONResponse({"ok": False, "error": str(exc)[:300]}, status_code=500)
    if not resultado.get("ok"):
        return JSONResponse(
            {
                "ok": False,
                "error": str(resultado.get("error", "No se pudo crear."))[:300],
            },
            status_code=500,
        )
    _auditar("crear_tarea", idea[:200])
    return JSONResponse(
        {
            "ok": True,
            "task_id": resultado.get("task_id", ""),
            "estado": resultado.get("estado", ""),
        }
    )


@router.post("/api/changes/approve")
async def api_changes_approve(request: Request):
    """Marca un cambio como revisado (queda guardado, con auditoria)."""
    if not _authorized(request):
        return _not_authorized()
    try:
        cuerpo = await request.json()
    except Exception:
        cuerpo = {}
    ruta = _ruta_segura(_repo_root(), str((cuerpo or {}).get("file", "")))
    if not ruta:
        return JSONResponse(
            {"ok": False, "error": "Fichero no válido."}, status_code=400
        )
    try:
        _revisados_guardar(ruta)
    except Exception as exc:
        return JSONResponse(
            {"ok": False, "error": f"No se pudo guardar: {exc}"}, status_code=500
        )
    _auditar("aprobar_cambio", ruta)
    return JSONResponse({"ok": True})


@router.post("/api/changes/revert")
async def api_changes_revert(request: Request):
    """Deshace un cambio versionado (git checkout). Lo sin versionar no se
    toca: borrarlo seria perder trabajo sin red, y eso se hace a mano."""
    if not _authorized(request):
        return _not_authorized()
    try:
        cuerpo = await request.json()
    except Exception:
        cuerpo = {}
    raiz = _repo_root()
    ruta = _ruta_segura(raiz, str((cuerpo or {}).get("file", "")))
    if not ruta:
        return JSONResponse(
            {"ok": False, "error": "Fichero no válido."}, status_code=400
        )
    try:
        repo = subprocess.run(
            ["git", "-C", raiz, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if repo.returncode:
            return JSONResponse(
                {
                    "ok": False,
                    "error": (
                        "Aquí no hay repo git (imagen Docker): revierte en tu equipo."
                    ),
                },
                status_code=409,
            )
        tracked = subprocess.run(
            ["git", "-C", raiz, "ls-files", "--error-unmatch", "--", ruta],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if tracked.returncode:
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Sin versionar: no lo revierto solo. Bórralo a mano si sobra.",
                },
                status_code=409,
            )
        revert = subprocess.run(
            ["git", "-C", raiz, "checkout", "--", ruta],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if revert.returncode:
            return JSONResponse(
                {"ok": False, "error": revert.stderr.strip()[:200] or "git no pudo"},
                status_code=500,
            )
    except FileNotFoundError:
        return JSONResponse(
            {
                "ok": False,
                "error": ("git no está instalado aquí: revierte en tu equipo."),
            },
            status_code=409,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return JSONResponse({"ok": False, "error": str(exc)[:200]}, status_code=500)
    _auditar("revertir_cambio", ruta)
    return JSONResponse({"ok": True})


@router.post("/api/questions")
async def api_questions(request: Request):
    """Responde una pregunta pendiente (riesgos o autocorrector), de verdad."""
    if not _authorized(request):
        return _not_authorized()
    try:
        cuerpo = await request.json()
    except Exception:
        cuerpo = {}
    cuerpo = cuerpo or {}
    pregunta = str(cuerpo.get("q", "") or "")[:300]
    respuesta = str(cuerpo.get("a", "") or "")[:120]
    aprobado = respuesta.strip().lower() in (
        "permitir",
        "allow",
        "sí",
        "si",
        "yes",
        "vale",
    )
    if not pregunta and not cuerpo.get("pid"):
        return JSONResponse(
            {"ok": False, "error": "Falta la pregunta."}, status_code=400
        )
    from main import brain

    resultado = await asyncio.to_thread(
        _resolver_aprobacion,
        brain,
        pregunta,
        str(cuerpo.get("pid", "") or ""),
        aprobado,
    )
    if not resultado.get("ok"):
        return JSONResponse(resultado, status_code=404)
    return JSONResponse(resultado)


@router.post("/api/permissions")
async def api_permissions(request: Request):
    """Permite o deniega un permiso pendiente, de verdad."""
    if not _authorized(request):
        return _not_authorized()
    try:
        cuerpo = await request.json()
    except Exception:
        cuerpo = {}
    cuerpo = cuerpo or {}
    decision = str(cuerpo.get("decision", "") or "").strip().lower()
    item = str(cuerpo.get("item", "") or "")[:300]
    pid = str(cuerpo.get("id", "") or "")[:120]
    if decision not in ("allow", "deny"):
        return JSONResponse(
            {"ok": False, "error": "Decisión no válida (allow/deny)."}, status_code=400
        )
    from main import brain

    resultado = await asyncio.to_thread(
        _resolver_aprobacion, brain, item if not pid else "", pid, decision == "allow"
    )
    if not resultado.get("ok"):
        return JSONResponse(resultado, status_code=404)
    return JSONResponse(resultado)


@router.post("/api/agents/open")
async def api_agents_open(request: Request):
    """Abrir un agente: en servidor no hay escritorio, pero se informa.

    OpenCode corre como servicio interno (agente:4096): no hay ventana que
    abrir, pero si responde se dice donde esta en vez de un 409 que el
    frontal pintaba como "sin conexion con el backend"."""
    if not _authorized(request):
        return _not_authorized()
    try:
        cuerpo = await request.json()
    except Exception:
        cuerpo = {}
    nombre = str((cuerpo or {}).get("id", "") or "")[:80]
    bajo = nombre.strip().lower()
    if bajo == "jarvis":
        return JSONResponse(
            {"ok": True, "message": "JARVIS ya está en marcha: es este panel."}
        )
    if "opencode" in bajo:
        import socket as _sck

        for _h in ("agente", "127.0.0.1"):
            try:
                with _sck.create_connection((_h, 4096), timeout=2):
                    return JSONResponse(
                        {
                            "ok": True,
                            "message": f"OpenCode responde en {_h}:4096 (servicio interno, sin ventana). Tus tareas lo usan desde «Nueva tarea».",
                            "donde": f"{_h}:4096",
                        }
                    )
            except OSError:
                continue
        return JSONResponse(
            {
                "ok": True,
                "message": "OpenCode está instalado pero su servicio no responde ahora mismo. Crea la tarea igual: se encola y arranca al aprobar el plan.",
                "aviso": True,
            }
        )
    return JSONResponse(
        {
            "ok": False,
            "error": (
                f"{nombre or 'Ese agente'} no se puede abrir desde el servidor "
                "(sin escritorio). Ábrelo en tu equipo."
            ),
        },
        status_code=409,
    )


@router.post("/api/ia/failover")
async def api_ia_failover(request: Request):
    """Guarda si se permite cambiar de proveedor al fallar (persistente)."""
    if not _authorized(request):
        return _not_authorized()
    try:
        cuerpo = await request.json()
    except Exception:
        cuerpo = {}
    permitir = bool((cuerpo or {}).get("allow", False))
    try:
        from ai_gateway import registry as _registro

        _registro.guardar_seleccion({"fallback": permitir})
    except Exception as exc:
        return JSONResponse(
            {"ok": False, "error": f"No se pudo guardar: {exc}"}, status_code=500
        )
    _auditar("ia_failover", "permitido" if permitir else "apagado")
    return JSONResponse({"ok": True, "fallback": permitir})
