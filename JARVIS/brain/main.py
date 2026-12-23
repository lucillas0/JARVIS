"""JARVIS Brain — orquestador (sección 10 y 12).

Servicio FastAPI + WebSocket en 127.0.0.1:8000/ws que une:
- Model Router (Groq → Gemini → OpenRouter → Ollama)
- Tool Manager + Risk Engine (doble confirmación + auditoría)
- Voz (wake word → STT → TTS)
- Visión de pantalla (continua / bajo pedido)
- Proactive Engine
- Memoria (SQLite + Qdrant)
- Ritual Modo Despertar
"""

import asyncio
import json
import logging
import os
import re
import threading
import time
from collections import deque
from uuid import uuid4

from config import BRAIN_DIR, DATA_DIR, Config
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from memory import sqlite_store as db
from memory.semantic import semantic_memory

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s"
)
log = logging.getLogger("brain")

# Auth / token: extraído a brain/auth_middleware.py.
from auth_middleware import (  # noqa: F401 (fachada: otros modulos hacen `from main import ...`)
    _exige_token,
    _exige_token_o_url,
    _FiltroToken,
    _inyecta_token,
    _sesion_valida,
    _tapar_token_en_logs,
    _token_en_las_api,
    _token_en_url,
    _ws_autorizado,
)
from auth_middleware import (
    register as _registrar_auth,
)

# System prompts: extraído a brain/prompt.py.
from prompt import (  # noqa: F401 (fachada: otros modulos hacen `from main import ...`)
    _humor_level,
    _humor_line,
    _profile_block,
    _prompt_de_escritorio_real,
    _prompt_de_servidor,
    _reglas_de_acciones,
    _sin_escritorio,
    build_system_prompt,
    invalidar_humor,
)

# Alias histórico: chat.py y chat_legacy.py lo importan como main._build_system_prompt.
_build_system_prompt = build_system_prompt

_tapar_token_en_logs()

# Barómetro de progreso (texto, voz y puentes): qué decir cuando pensar
# lleva su tiempo. Rápido (<4s) = respuesta directa sin avisos.
TEXT_ACK = "De inmediato, señor. Lo estoy analizando."
VOICE_ACK = "Entendido, señor. Comienzo el análisis."
PROGRESS_MSG = "Sigo en ello, señor. El proceso continúa."
ACK_GRACE_SEC = 2.2
PROGRESS_EVERY_SEC = 25.0

# Los patrones de intencion y el estado compartido, en sus propios
# modulos (ver brain/patrones.py y brain/estado.py).
from estado import (  # noqa: F401 (fachada: otros modulos hacen `from main import ...`)
    _profile_cache,
    _ultimo_texto,
)
from patrones import (  # noqa: F401 (fachada: otros modulos hacen `from main import ...`)
    _CAM_ANALYZE_RE,
    _CAM_OFF_RE,
    _CAM_ON_RE,
    _CAM_WORD_RE,
    _CAMPUS_ASK_RE,
    _CAMPUS_OPEN_RE,
    _CAMPUS_UNLOCK_RE,
    _CLIMA_RE,
    _DEEP_NO_RE,
    _DEEP_SI_RE,
    _DOC_FORGET_RE,
    _DOC_REINDEX_RE,
    _DOC_STATUS_RE,
    _DOC_USE_RE,
    _EXEC_CTX_RE,
    _EXEC_IN_RE,
    _EXEC_RE,
    _GEST_OFF_RE,
    _GEST_ON_RE,
    _GITHUB_RE,
    _GITHUB_URL_RE,
    _INSTALL_AMBIGUO_RE,
    _INSTALL_RE,
    _NEWS_SITES,
    _NEWS_TRIG_RE,
    _NO_ES_APP_RE,
    _NO_ES_EQUIPO_RE,
    _NOTICIAS_RE,
    _OPEN_CMD_RE,
    _RESEARCH_BUSCA_RE,
    _RESEARCH_RE,
    _SCREEN_NEW_RE,
    _SCREEN_OFF_RE,
    _SCREEN_ON_RE,
    _SEARCH_WEB_RE,
    _WAKE_UP_RE,
)

app = FastAPI(title="JARVIS Brain", version="4.0.0")

# El cerebro de la conversacion (`_handle`) vive en `chat.py`: son 1.605
# lineas y tenian todo el arranque del servidor alrededor. Se importa aqui
# para que el resto del codigo siga llamandolo igual.
from chat import _handle

# Las paginas HTML sueltas (configuracion, asistente inicial, modo) viven
# en `brain/paginas/`, como texto plano. Antes estaban metidas aqui
# dentro: 673 lineas de HTML en un modulo de Python, que no se pueden
# revisar con un diff ni anotar con el editor de codigo.
from paginas import (
    modo_page as html_modo,
)
from paginas import (
    setup_page as html_setup,
)

# El puente de WhatsApp y el microfono del navegador, en sus propios
# modulos. Antes estaban aqui, en medio de miles de lineas, y no se podian
# tocar sin riesgo de romper otra cosa. Cada modulo se monta con su router:
# si uno falla, JARVIS sigue con lo demas.
try:
    from routes_wa import register as _registrar_wa

    _registrar_wa(app)
except Exception:  # pragma: no cover
    import logging as _lg

    _lg.getLogger("brain").exception("no pude montar el puente de WhatsApp")
try:
    from routes_voz import register as _registrar_voz

    _registrar_voz(app)
except Exception:  # pragma: no cover
    import logging as _lg

    _lg.getLogger("brain").exception("no pude montar las rutas del microfono")
try:
    from routes_gmail import register as _registrar_gmail

    _registrar_gmail(app)
except Exception:  # pragma: no cover
    import logging as _lg

    _lg.getLogger("brain").exception("no pude montar el complemento de Gmail")

# Las rutas de la camara viven en su propio modulo. Antes estaban aqui, en
# medio de 6.700 lineas, y no se podian tocar sin riesgo de romper otra
# cosa. El modulo se monta con su propio router: si falla, JARVIS sigue
# sin camara pero con todo lo demas.
try:
    from routes_camara import register as _registrar_camara

    _registrar_camara(app)
except Exception:  # pragma: no cover
    import logging as _lg

    _lg.getLogger("brain").exception("no pude montar las rutas de la camara")

# --------------------------------------------------------------------------- #
# Compresion
# --------------------------------------------------------------------------- #
# Sin esto, la primera carga del orbe se baja tres.js SIN COMPRIMIR: 1,27 MB
# por copia, y el JS se puede comprimir a menos de un tercio. Medido: la
# respuesta sin comprimir era de 1.326.016 bytes y con gzip pasa a ~340.000.
#
# Antes la interfaz "?v=..." (la consulta de cache) hacia que el servidor no
# mandara Content-Length, y sin Content-Length no hay forma de saber si
# comprime. Ahora se manda el tamano real, y el `?v=` sigue sirviendo para
# que el navegador no sirva una copia vieja.
try:
    from fastapi.middleware.gzip import GZipMiddleware

    app.add_middleware(GZipMiddleware, minimum_size=800, compresslevel=6)
except Exception:  # pragma: no cover - si no esta, se sirve sin comprimir
    log.warning("GZip no disponible: el orbe bajara sin comprimir")


# --------------------------------------------------------------------------- #
# Estado global
# --------------------------------------------------------------------------- #
class Brain:
    def __init__(self):
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.router = None
        self.risk = None
        self.tools = None
        self.proactive = None
        self.voice = None
        self.dev = None
        self.screen_watcher = None
        self._screen_b64 = None
        self._proactive_thread: threading.Thread | None = None
        self._conversation_count = 0
        self._pending_scan = None
        self._live_events = deque(maxlen=500)
        self._live_event_id = 0
        self._live_tasks: dict[str, dict] = {}
        self._live_task_lock = threading.Lock()
        self._live_event_lock = threading.Lock()
        self._live_started_at = time.time()
        # Ultimas tareas terminadas, para reintentarlas desde Live. Solo
        # memoria de sesion: al reiniciar se vacia, y es honesto decirlo.
        self._live_done = deque(maxlen=20)
        # Suscriptores del bus: el centro de mando se engancha aqui para
        # convertir eventos reales en notificaciones e incidentes. No es un
        # bus nuevo: es el mismo que ya usan Live, Discord y la voz.
        self._suscriptores_eventos: list = []

    def _notificar_suscriptores(self, msg: dict) -> None:
        for fn in list(self._suscriptores_eventos):
            try:
                fn(msg)
            except Exception as e:
                log.debug("suscriptor de evento falló: %s", e)

    # ---------------- emisor de eventos a la app ----------------
    def record_live_event(self, msg: dict) -> dict | None:
        """Enriquece el bus existente y conserva una ventana pequeña en RAM."""
        kind = msg.get("type", "")
        details = ""
        category = "tareas"
        if kind in ("live_task_start", "live_task_end"):
            task_id = str(msg.get("task_id", "") or "")
            if kind == "live_task_start" and task_id:
                with self._live_task_lock:
                    self._live_tasks[task_id] = {
                        "id": task_id,
                        "name": str(msg.get("title", "Trabajo de JARVIS"))[:120],
                        "description": str(msg.get("description", ""))[:240],
                        "message": str(msg.get("message", ""))[:2000],
                        "state": "ejecutando",
                        "agent": "JARVIS",
                        "progress": None,
                        "started_at": time.time(),
                        "priority": "normal",
                    }
                    try:
                        db.live_guardar_tarea(self._live_tasks[task_id])
                    except Exception as _exc:
                        from errores import silenciado

                        silenciado(_exc, "main.ws.live_guardar")
                    details, category = self._live_tasks[task_id]["name"], "tareas"
            elif kind == "live_task_end" and task_id:
                with self._live_task_lock:
                    task = self._live_tasks.pop(task_id, None)
                    if task:
                        try:
                            db.live_mover_a_historial(
                                task_id,
                                task.get("name", ""),
                                task.get("message", ""),
                                bool(msg.get("failed")),
                            )
                        except Exception as _exc:
                            from errores import silenciado

                            silenciado(_exc, "main.ws.live_historial")
                    # Se guarda para reintentar desde Live. Sin el mensaje
                    # original no hay reintento posible: si no esta, no se
                    # ofrece el boton.
                    if task and task.get("message"):
                        self._live_done.appendleft(
                            {
                                "id": task_id,
                                "name": task.get("name", "Trabajo de JARVIS"),
                                "message": task.get("message", ""),
                                "failed": bool(msg.get("failed")),
                                "ended_at": time.time(),
                            }
                        )
                summary = str(
                    msg.get("title") or (task or {}).get("name") or "Tarea completada"
                )
                details, category = (
                    summary[:400],
                    "errores" if msg.get("failed") else "tareas",
                )
        elif kind == "task_step":
            details = str(msg.get("label", ""))[:240]
            task_name = str(msg.get("task") or "Trabajo de JARVIS")[:120]
            with self._live_task_lock:
                status_id = "status:" + task_name
                if msg.get("done"):
                    self._live_tasks.pop(status_id, None)
                else:
                    # El bus de progreso ya es global y no lleva correlation ID;
                    # conservar un registro por nombre evita cerrar trabajos paralelos.
                    self._live_tasks[status_id] = {
                        "id": status_id,
                        "name": task_name,
                        "description": details,
                        "state": "ejecutando",
                        "agent": "JARVIS",
                        "progress": None,
                        "started_at": self._live_tasks.get(status_id, {}).get(
                            "started_at", time.time()
                        ),
                        "priority": "normal",
                    }
            category = "errores" if msg.get("error") else "tareas"
        elif kind == "action_status":
            details = str(msg.get("label", ""))
            category = (
                "permisos"
                if msg.get("state") in ("waiting_approval", "confirmation_required")
                else "tareas"
            )
        elif kind == "error_report":
            details = str(msg.get("error") or "Error notificado al cerebro")[:400]
            category = "errores"
        elif kind == "confirmation_request":
            details, category = (
                str(msg.get("description", "Acción protegida requiere permiso"))[:400],
                "permisos",
            )
        elif kind == "confirmation_resolved":
            details, category = (
                "Resultado de confirmación: "
                + str(msg.get("approved", msg.get("ok", False))),
                "permisos",
            )
        elif kind == "heal_approval_request":
            details, category = (
                str(msg.get("error", "Autocorrección requiere permiso"))[:400],
                "permisos",
            )
        elif kind == "selfheal_update":
            details, category = (
                str(msg.get("note") or msg.get("error", kind))[:400],
                "errores",
            )
        elif kind in ("assistant_reply", "user_heard"):
            details, category = str(msg.get("text", ""))[:400], "conversación"
        elif kind in ("agent_state", "agent_update"):
            details, category = (
                str(msg.get("name") or msg.get("agent") or "Agente")[:160],
                "agentes",
            )

        if kind in ("live_task_end", "task_step"):
            with self._live_task_lock:
                if kind == "live_task_end" and msg.get("task_id"):
                    self._live_tasks.pop(str(msg["task_id"]), None)
                while len(self._live_tasks) > 100:
                    removable = next(
                        (key for key in self._live_tasks if key.startswith("status:")),
                        None,
                    )
                    if removable is None:
                        break
                    self._live_tasks.pop(removable, None)
        if kind == "live_task_end" and msg.get("task_id"):
            # El resultado del mensaje entra por el protocolo antiguo y no incluye
            # correlation ID; el último cierre quita el marcador legado temporal.
            with self._live_task_lock:
                self._live_tasks.pop("status:Trabajo de JARVIS", None)
        if not details:
            return None
        with self._live_event_lock:
            self._live_event_id += 1
            event = {
                "id": self._live_event_id,
                "at": time.time(),
                "category": category,
                "type": str(kind)[:60],
                "title": details[:160],
                "detail": details[:400],
            }
            self._live_events.append(event)
        return event

    def emit(self, msg: dict) -> None:
        """Thread-safe broadcast y registro limitado para JARVIS Live."""
        if not isinstance(msg, dict):
            return
        self._notificar_suscriptores(msg)
        event = self.record_live_event(msg)
        outgoing = {**msg, "live_event": event} if event else msg
        self._broadcast_to_loop(outgoing)

    def _broadcast_to_loop(self, msg: dict) -> None:
        """Entrega eventos desde callbacks de voz/audio y otros hilos worker."""
        if self.loop is None:
            return
        if self.loop.is_closed():
            return  # apagando: no hay a quién entregarle nada
        try:
            if msg.get("type") in ("confirmation_request", "heal_approval_request"):
                self._alert_discord_approval(msg)
            # OJO: la corutina se crea ANTES de saber si se puede agendar. Si
            # el bucle se cierra entre medias, `run_coroutine_threadsafe`
            # lanza y la corueta queda sin ejecutar nunca: Python avisa por
            # consola con "coroutine was never awaited" en cada evento que se
            # pierde al apagar. Por eso se comprueba antes y, si falla el
            # agendado, se cierra la corueta explícitamente.
            co = self._broadcast(msg)
            try:
                asyncio.run_coroutine_threadsafe(co, self.loop)
            except Exception:
                co.close()
                raise
        except Exception as e:
            log.debug("emit falló: %s", e)

    def _alert_discord_approval(self, msg: dict) -> None:
        """Aviso privado solo cuando una aprobación detiene una acción sensible."""
        kind = msg.get("type")
        if kind not in ("confirmation_request", "heal_approval_request"):
            return
        bridge = getattr(self, "discord", None)
        if (
            bridge is None
            or not hasattr(bridge, "dm_owner")
            or not hasattr(bridge, "_loop")
        ):
            return
        if kind == "confirmation_request":
            text = (
                "🚨 JARVIS · APROBACIÓN PENDIENTE\n"
                "Hay una acción sensible detenida hasta recibir tu decisión. "
                "Revisa la solicitud en el Centro de operaciones (/live)."
            )
        else:
            text = (
                "🚨 JARVIS · AUTOCORRECCIÓN PENDIENTE\n"
                "Una reparación requiere tu autorización. Revísala en el Centro de operaciones (/live)."
            )
        try:
            loop = bridge._loop()
            if loop is None or not loop.is_running():
                return
            future = asyncio.run_coroutine_threadsafe(bridge.dm_owner(text), loop)
            future.add_done_callback(
                lambda result: log.debug(
                    "Aviso privado de aprobación en Discord: %s",
                    "enviado" if result.exception() is None else "no disponible",
                )
            )
        except Exception as exc:
            log.debug("No se pudo enviar el aviso privado de aprobación: %s", exc)

    async def _broadcast(self, msg: dict) -> None:
        body = json.dumps(msg, ensure_ascii=False, default=str)
        for ws in list(self.clients):
            try:
                # Timeout por cliente: un socket colgado no puede secuestrar
                # los envíos al resto (era silencio eterno tras el aviso).
                await asyncio.wait_for(ws.send_text(body), timeout=5)
            except Exception:
                self.clients.discard(ws)

    async def broadcast(self, msg: dict) -> None:
        """Procesa emisiones ya en el hilo del event loop."""
        if not isinstance(msg, dict):
            return
        event = self.record_live_event(msg)
        outgoing = {**msg, "live_event": event} if event else msg
        await self._broadcast(outgoing)

    def mark_screen(self, b64: str | None) -> None:
        self._screen_b64 = b64


brain = Brain()


# --------------------------------------------------------------------------- #
# Inicialización (startup)
# --------------------------------------------------------------------------- #
def _reap_old_brains() -> None:
    """Un solo cerebro: vigila gemelos (mismo cmdline). Elimina al que lleve
    >120s sin escuchar en el 8000 (huérfano atascado). Hilo daemon."""

    def _run():
        import time as _t

        _t.sleep(150)  # deja arrancar a todo el mundo primero
        seen: dict[int, float] = {}
        while True:
            try:
                import subprocess as _sp

                me = os.getpid()
                r = _sp.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        (
                            "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\" | "
                            'ForEach-Object { "$($_.ProcessId)|$($_.CommandLine)" }; '
                            "Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | "
                            'ForEach-Object { "LISTEN:" + $_.OwningProcess }; '
                            "Get-Process python,pythonw -ErrorAction SilentlyContinue | "
                            'ForEach-Object { "MEM:" + $_.Id + ":" + $_.WS }'
                        ),
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=60,
                    creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0),
                    check=False,
                )
                listen_pid = None
                mem = {}
                twins = []
                for line in (r.stdout or "").splitlines():
                    if line.startswith("LISTEN:"):
                        try:
                            listen_pid = int(line.split(":", 1)[1])
                        except ValueError:
                            pass
                    elif line.startswith("MEM:"):
                        try:
                            _, _pid, _ws = line.split(":")
                            mem[int(_pid)] = int(_ws)
                        except ValueError:
                            pass
                    else:
                        parts = line.split("|", 1)
                        if len(parts) < 2:
                            continue
                        try:
                            pid = int(parts[0])
                        except ValueError:
                            continue
                        cmd = parts[1]
                        if (
                            pid != me
                            and "-m uvicorn main:app" in cmd
                            and "--port 8000" in cmd
                        ):
                            twins.append(pid)
                now = _t.time()
                for pid in twins:
                    if pid == listen_pid:
                        seen.pop(pid, None)
                        continue
                    first = seen.setdefault(pid, now)
                    # Solo gemelos ligeros (<80MB): el servidor real usa 200MB+.
                    if (
                        now - first > 120
                        and pid != listen_pid
                        and mem.get(pid, 0) < 80 * 1024 * 1024
                    ):
                        _sp.run(
                            ["taskkill", "/F", "/PID", str(pid)],
                            capture_output=True,
                            timeout=15,
                            creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0),
                            check=False,
                        )
                        log.warning("Cerebro gemelo %d eliminado.", pid)
                        seen.pop(pid, None)
            except Exception as e:
                log.debug("reap: %s", e)
            _t.sleep(60)

    try:
        import sys as _sys

        log.info("Cerebro sirviendo desde %s (pid %d).", _sys.executable, os.getpid())
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main.py.modulo")
    threading.Thread(target=_run, daemon=True, name="reap-twins").start()


def _esperar_puerto(puerto: int = 8000, segundos: int = 25) -> bool:
    """Espera a que el puerto quede libre antes de arrancar.

    Al reiniciar deprisa, el cerebro anterior sigue soltando el puerto y el
    nuevo se moría con 'dirección ya en uso'. Entonces JARVIS no arrancaba y
    no había forma de saber por qué desde fuera. Aquí se espera un momento.
    """
    import socket
    import time as _t

    fin = _t.time() + segundos
    while _t.time() < fin:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", puerto))
            return True
        except OSError:
            _t.sleep(0.5)
        finally:
            try:
                s.close()
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "main.py.modulo")
    return False


def _init_services() -> None:
    _reap_old_brains()
    if not _esperar_puerto():
        log.warning("El puerto sigue ocupado tras esperar; sigo adelante.")
    try:
        import status as _st

        _st.set_emit(brain.emit)
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main.py.modulo")
    db.rotate_audit()  # rotación automática de auditoría al arrancar (30 días)

    # La puerta /entrar promete que la ruta del token sale en la consola al
    # arrancar: aquí se cumple. Se anuncia la RUTA, nunca el valor (los logs
    # se guardan en disco y el valor es la contraseña del asistente). El
    # token() además lo crea si es el primer arranque, así que /entrar tiene
    # siempre con qué abrir desde el minuto uno.
    try:
        import auth as _auth

        _ruta_token = _auth.token_path()
        _auth.token()
        log.info("Token de sesion en %s (pídelo en /entrar).", _ruta_token)
    except Exception as e:
        log.debug("token de sesion: %s", e)

    from model_router import ModelRouter
    from proactive import ProactiveEngine
    from risk_engine import RiskEngine
    from tool_manager import ToolManager
    from vision.analyzer import describe_recent_screenshot
    from vision.capture import ScreenWatcher

    brain.router = ModelRouter()
    # AI Gateway: el mismo router, ahora con el gateway delante. El gateway es
    # quien elige modelo, reintenta, avisa al bus (llm.*) y guarda las metricas;
    # el bus es Brain.emit, el de siempre. Si algo falla al arrancar, JARVIS
    # sigue contestando por el camino viejo.
    try:
        from ai_gateway import gateway as _ai_gateway

        _ai_gateway.iniciar(brain.router)
    except Exception as e:
        log.warning("el AI Gateway no se pudo iniciar: %s", e)
    brain.risk = RiskEngine(
        emit=brain.emit, confirmation_timeout=Config.CONFIRMATION_TIMEOUT_SECONDS
    )
    brain.tools = ToolManager(brain.risk)
    # Los jobs de OpenCode emiten su avance al bus que pintan los paneles.
    # Sin esto, el trabajo en segundo plano terminaria en silencio.
    try:
        from tools import opencode_tools as _oc

        _oc.set_progress_emit(brain.emit)
    except Exception as e:
        log.debug("opencode progress: %s", e)
    # Orquestador de desarrollo con OpenCode: idea -> plan -> riesgos ->
    # aprobacion -> ejecucion, con permisos y preguntas en JARVIS Live.
    try:
        from orchestrator.manager import get_manager as _get_dev_manager

        brain.dev = _get_dev_manager(brain.emit)
        # Las tareas que quedaron a medias al apagar se explican al señor y
        # se ofrecen para continuar, pero no se relanzan solas: eso duplicaría
        # cambios que OpenCode puede haber dejado a medias.
        threading.Thread(
            target=brain.dev.recuperar, daemon=True, name="dev-recuperacion"
        ).start()
    except Exception as e:
        log.debug("orquestador de desarrollo: %s", e)
    # Centro de mando: traduce los eventos del bus en notificaciones e
    # incidentes, y trae los fallos que ya guarda el autocorrector.
    try:
        from command import notify as _notify

        _notify.instalar(brain)
        threading.Thread(
            target=_notify.incidentes_del_autocorrector,
            daemon=True,
            name="cmd-incidentes",
        ).start()
    except Exception as e:
        log.debug("centro de mando: %s", e)

    # Cola de tareas autónoma (Problema #10 del top 10): permite ejecutar
    # acciones de bajo riesgo sin confirmación humana constante, dentro de una
    # cola ordenada y con historial de ejecución.
    try:
        from autonomous_queue import iniciar as _iniciar_cola

        brain.cola_autonoma = _iniciar_cola(emit=brain.emit, tool_manager=brain.tools)
        log.info("Cola de tareas autónoma iniciada.")
    except Exception as e:
        log.debug("cola autónoma no iniciada: %s", e)
        brain.cola_autonoma = None

    brain.proactive = ProactiveEngine(
        emit=brain.emit,
        run_tool=lambda name, params: _run_tool_sync(name, params),
        get_context_callback=lambda: describe_recent_screenshot(brain.router),
    )
    brain.risk.emit = brain.emit

    # Voz (wake word + STT + TTS).
    # En modo servidor (Docker/NAS) se inicializa solo si se pide explícitamente
    # con JARVIS_VOZ_SERVIDOR=1, porque no hay micrófono ni altavoz garantizados.
    # Si falla, se deja brain.voice = None y JARVIS sigue funcionando sin voz.
    try:
        voz_servidor = os.environ.get("JARVIS_VOZ_SERVIDOR", "").strip().lower() in (
            "1",
            "true",
            "si",
            "sí",
            "yes",
            "on",
        )
        es_servidor = os.environ.get("JARVIS_SERVER_MODE", "").strip().lower() in (
            "1",
            "true",
            "si",
            "sí",
            "yes",
            "on",
        )
        if es_servidor and not voz_servidor:
            log.info(
                "Voz desactivada en modo servidor (pon JARVIS_VOZ_SERVIDOR=1 para activar)."
            )
        else:
            from voice.audio import RATE, get_engine
            from voice.manager import VoiceManager

            engine = get_engine(on_barge_in=None)
            engine.playback_rate = RATE
            brain.voice = VoiceManager(
                engine=engine,
                on_text=lambda text: handle_user_message(text, input_mode="voice"),
                emit=brain.emit,
            )
            brain.voice.start()
            # Piper ocupa decenas de MB y su primera carga frenaba la primera
            # respuesta hablada. Precalentar en paralelo deja lista la voz sin
            # retrasar el arranque del brain.
            try:
                from voice import tts as _tts

                threading.Thread(
                    target=_tts.preload, daemon=True, name="tts-warmup"
                ).start()
            except Exception as e:
                log.debug("TTS warmup no iniciado: %s", e)
            try:
                brain.voice.set_mic_muted(
                    db.get_setting("mic_muted", "0") == "1", silent=True
                )
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "main.py.modulo")
    except Exception as e:
        log.warning("Voz no inicializada: %s", e)
        brain.voice = None

    # Visión continua si el modo lo pide
    if Config.SCREEN_ANALYSIS_MODE in ("continuous", "on_demand"):
        brain.screen_watcher = ScreenWatcher(
            interval=Config.SCREEN_CAPTURE_INTERVAL_SECONDS,
            on_capture=brain.mark_screen,
        )
        brain.screen_watcher.start()

    # Proactive tick cada 25s
    brain._proactive_thread = threading.Thread(target=_proactive_loop, daemon=True)
    brain._proactive_thread.start()

    # Cargar tareas activas de Live desde la BD (supervivencia a reinicios).
    # Esto responde al problema MEDIA #4 de la auditoria: el historial de
    # Live no se vacia al reiniciar.
    try:
        for _t in db.live_listar_activas():
            brain._live_tasks[_t["id"]] = {
                "id": _t["id"],
                "name": _t.get("name", "Trabajo de JARVIS"),
                "description": _t.get("description", ""),
                "message": _t.get("message", ""),
                "state": _t.get("state", "ejecutando"),
                "agent": _t.get("agent", "JARVIS"),
                "progress": _t.get("progress", ""),
                "started_at": _t.get("started_at", time.time()),
                "priority": _t.get("priority", "normal"),
            }
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main.py.cargar_live_tareas")

    # Warmup: pre-inicializa lo pesado (Qdrant, clientes LLM, probes) para que
    # el primer mensaje no pague ~1.5s de inits. Hilo daemon, todo tolerante.
    threading.Thread(target=_warmup, daemon=True, name="warmup").start()

    # Puente Discord (DM privado con el propietario): hilo propio con su loop.
    # Sin token u owner configurados queda apagado en silencio.
    brain.discord_error = None
    try:
        from integrations.discord_bridge import start_discord_bridge

        brain.discord = start_discord_bridge(handle_fn=handle_user_message)
        if brain.discord is None and not brain.discord_error:
            brain.discord_error = "apagado (sin token/owner o sin discord.py)"
    except Exception as e:
        log.warning("Discord no iniciado: %s", e)
        brain.discord = None
        brain.discord_error = f"{type(e).__name__}: {e}"

    # Avisos de fin de instalación: cuando winget termine de instalar (o falle)
    # se lo decimos al señor por su canal habitual sin que haga nada más.
    try:
        from tools import install_tools as _inst_tools

        _inst_tools.set_done_hook(_aviso_instalacion)
    except Exception as e:
        log.debug("hook de instalación: %s", e)
    # Lo mismo para las instalaciones que vienen de GitHub.
    try:
        from tools import github_tools as _gh_tools

        _gh_tools.set_done_hook(_aviso_instalacion_github)
    except Exception as e:
        log.debug("hook de github: %s", e)
    # La cámara necesita poder hablar con el HUD (encender los gestos).
    try:
        from tools import camera_tools as _cam_tools

        _cam_tools.set_emisor(brain.emit)
    except Exception as e:
        log.debug("emisor de cámara: %s", e)

    log.info(
        "Brain listo: %s", Config.has_any_key() and "con API keys" or "SIN API keys"
    )


def _run_tool_sync(name: str, params: dict) -> dict:
    """Bridge para llamar al Tool Manager desde hilos del Proactive Engine."""
    if brain.tools is None:
        return {"status": "failed", "message": "Tool Manager no listo"}
    if brain.loop is None:
        return brain.tools.execute_now_safe(name, params)
    fut = asyncio.run_coroutine_threadsafe(
        brain.tools.execute(name, params), brain.loop
    )
    # 30 s de confirmación más lo que tarde la herramienta.
    return fut.result(timeout=120)


def _proactive_loop() -> None:
    while True:
        time.sleep(25)
        try:
            if brain.proactive:
                brain.proactive.tick()
                brain.emit(
                    {
                        "type": "context_update",
                        "context": brain.proactive.current_context(),
                    }
                )
        except Exception as e:
            log.debug("proactive tick: %s", e)


def _warmup() -> None:
    """Pre-calienta inits pesados tras el arranque (no bloquea nada)."""
    try:
        time.sleep(8)  # deja respirar al arranque
        try:
            semantic_memory.recall_context("calentamiento", limit=1)
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        try:
            if Config.GROQ_API_KEY and brain.router is not None:
                c = brain.router.groq()
                if c is not None:
                    # Ping de 1 token: deja caliente TLS + pool HTTP.
                    c.chat.completions.create(
                        model=Config.GROQ_MODEL_FAST,
                        messages=[{"role": "user", "content": "ok"}],
                        max_tokens=1,
                        timeout=20,
                    )
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        try:
            from model_router import _has_internet

            _has_internet()
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        try:
            from memory.semantic import _ollama_reachable

            _ollama_reachable()
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        try:
            import library as _lib

            _lib.start_nc_auto_loop()  # re-indexa Nextcloud (incremental) cada 30 min
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        try:
            from tools import auto_tools as _at

            _at.start_scheduler(handle_user_message, brain.emit)
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        try:
            from memory import filetree as _ft

            _ft.start_tree_loop()
            _ft.reindex_background()
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        try:
            from memory import selfheal as _sh

            def _restart_discord():
                from integrations.discord_bridge import start_discord_bridge

                brain.discord = start_discord_bridge(handle_fn=handle_user_message)

            def _ask_protocol(ctx: str, tools: list) -> dict:
                try:
                    res = brain.router.respond(
                        [
                            {
                                "role": "system",
                                "content": (
                                    'Devuelve SOLO JSON: {"name":..., "triggers":[...], '
                                    '"actions":[{"tool":..., "params":{}}], "say":...}. '
                                    f"Herramientas válidas: {', '.join(tools[:60])}"
                                ),
                            },
                            {
                                "role": "user",
                                "content": f"Petición sin herramienta: {ctx[:400]}",
                            },
                        ],
                        light=True,
                    )
                    import json as _js

                    txt = res.get("reply", "")
                    a, b = txt.find("{"), txt.rfind("}")
                    return _js.loads(txt[a : b + 1]) if a >= 0 and b > a else {}
                except Exception:
                    return {}

            def _discord_push(text: str) -> None:
                """DM al móvil del señor con el parte de autocorrección."""
                try:
                    b = getattr(brain, "discord", None)
                    if b is None:
                        return
                    import asyncio as _aio

                    _aio.run_coroutine_threadsafe(b.dm_owner(text), b._loop())
                except Exception as e:
                    log.debug("discord push: %s", e)

            def _voice_say(text: str) -> None:
                """Lo dice en voz alta, solo si no está en conversación."""
                try:
                    v = getattr(brain, "voice", None)
                    if v is None or getattr(v, "state", "idle") != "idle":
                        return
                    v.speak_out(text)
                except Exception as e:
                    log.debug("voice say: %s", e)

            _sh.start_fixer_loop(
                hooks={"discord": _restart_discord},
                ask_fn=_ask_protocol,
                emit_fn=brain.emit,
                discord_fn=_discord_push,
                voice_fn=_voice_say,
            )
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        # El worker de la cola de agentes. Sin el, la cola se llenaba y se
        # quedaba ahi para siempre: `siguiente()` marcaba la fila como
        # `ejecutando` y no lanzaba nada, y no habia ningun hilo que lo
        # hiciera.
        try:
            import agent_manager as _am

            _am._arrancar_worker(5.0)
        except Exception as e:
            log.debug("worker de agentes: %s", e)
        log.info("Warmup completo.")
    except Exception as e:
        log.debug("warmup: %s", e)


# --------------------------------------------------------------------------- #
# Detección de intents (datos reales, nunca inventados)
# --------------------------------------------------------------------------- #
# Control por gestos de la mano: encender / apagar el tracker de la cámara.
# Cámara web: encender / apagar (sin empezar análisis, solo muestra la vista)
# --- Portadas de diarios (determinista, sin LLM que improvise la fuente) ---
# Desbloquear el campus = hacer login (credenciales ya configuradas). "página"
# puede referirse a lo que acabamos de abrir (la página del ciclo), vía contexto.
_CAMPUS_PAGE_RE = re.compile(
    r"\b(p[áa]gina|sesi[óo]n|campus|ciclo|aviesau)\b", re.IGNORECASE
)
# Preguntas sobre la página del ciclo que antes no cogía nadie y acababan en
# el modelo, que veía las herramientas vbox_* y contestaba con VirtualBox.
# "está abierta?" sin sujeto: el hilo reciente dice de qué página hablamos.
# Sin tildes a propósito: por voz llegan sin ellas.
_ANTECEDENTE_RE = re.compile(
    r"^\s*(?:y\s+|pero\s+|a\s+ver\s+|o\s+)?"
    r"(?:esta?\s+(?:abiert[ao]?|desbloquead[ao]?|conectad[ao]?|cargand[ao]?)|"
    r"queda\w*|funciona\w*|carga\w*|anda\w*|"
    r"me\s+(?:puedes|dejo)\s+entrar)\s*[?.!]*\s*$",
    re.IGNORECASE,
)
# --- Webapps que JARVIS abre DENTRO de la pizarra (Win+J) ---
# Debe coincidir con app/web-apps.js del frontal.
_WEB_APPS = {
    "campus": ("Campus AVIESAU", "https://av.ciclosallerulloa.gal/my/courses.php"),
    "ciclo": ("Campus AVIESAU", "https://av.ciclosallerulloa.gal/my/courses.php"),
    "aviesau": ("Campus AVIESAU", "https://av.ciclosallerulloa.gal/my/courses.php"),
    "moodle": ("Campus AVIESAU", "https://av.ciclosallerulloa.gal/my/courses.php"),
    "whatsapp": ("WhatsApp", "https://web.whatsapp.com/"),
    "youtube": ("YouTube", "https://m.youtube.com/"),
    "yt": ("YouTube", "https://m.youtube.com/"),
    "youtubemusic": ("YouTube Music", "https://music.youtube.com/"),
    "chatgpt": ("ChatGPT", "https://chatgpt.com/"),
    "openai": ("ChatGPT", "https://chatgpt.com/"),
    "claude": ("Claude", "https://claude.ai/"),
    "perplexity": ("Perplexity", "https://www.perplexity.ai/"),
    "deepseek": ("DeepSeek", "https://chat.deepseek.com/"),
    "gemini": ("Gemini", "https://gemini.google.com/"),
    "google": ("Google", "https://www.google.com/"),
    "gmail": ("Gmail", "https://mail.google.com/"),
    "drive": ("Google Drive", "https://drive.google.com/"),
    "googledrive": ("Google Drive", "https://drive.google.com/"),
    "calendar": ("Google Calendar", "https://calendar.google.com/"),
    "wikipedia": ("Wikipedia", "https://es.wikipedia.org/"),
    "github": ("GitHub", "https://github.com/"),
    "gitlab": ("GitLab", "https://gitlab.com/"),
    "x": ("X", "https://x.com/"),
    "twitter": ("X", "https://x.com/"),
    "netflix": ("Netflix", "https://www.netflix.com/"),
    "twitch": ("Twitch", "https://www.twitch.tv/"),
    "spotify": ("Spotify Web", "https://open.spotify.com/"),
    "spotifyweb": ("Spotify Web", "https://open.spotify.com/"),
    "figma": ("Figma", "https://www.figma.com/files"),
    "notion": ("Notion", "https://www.notion.so/"),
    "trello": ("Trello", "https://trello.com/"),
    "canva": ("Canva", "https://www.canva.com/"),
    "pinterest": ("Pinterest", "https://www.pinterest.com/"),
    "instagram": ("Instagram", "https://www.instagram.com/"),
    "reddit": ("Reddit", "https://www.reddit.com/"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/feed/"),
    "slack": ("Slack", "https://app.slack.com/client"),
    "telegram": ("Telegram", "https://web.telegram.org/"),
    "tiktok": ("TikTok", "https://www.tiktok.com/"),
    "maps": ("Mapas", "https://maps.google.com/"),
    "googlemaps": ("Mapas", "https://maps.google.com/"),
    "translate": ("Traductor", "https://translate.google.com/"),
    "traductor": ("Traductor", "https://translate.google.com/"),
    "googletranslate": ("Traductor", "https://translate.google.com/"),
    "amazon": ("Amazon", "https://www.amazon.es/"),
    "ebay": ("eBay", "https://www.ebay.es/"),
    "wallapop": ("Wallapop", "https://es.wallapop.com/"),
    "steam": ("Steam", "https://store.steampowered.com/"),
    "epicgames": ("Epic Games", "https://store.epicgames.com/"),
    "msstore": ("Microsoft Store", "https://apps.microsoft.com/"),
    "yahoo": ("Yahoo Finanzas", "https://finance.yahoo.com/"),
    "news": ("Noticias", "https://news.google.com/?hl=es&gl=ES&ceid=ES:es"),
    "wolfram": ("Wolfram Alpha", "https://www.wolframalpha.com/"),
    "khanacademy": ("Khan Academy", "https://es.khanacademy.org/"),
    "coursera": ("Coursera", "https://www.coursera.org/"),
    "goodreads": ("Goodreads", "https://www.goodreads.com/"),
    "letterboxd": ("Letterboxd", "https://letterboxd.com/"),
    "strava": ("Strava", "https://www.strava.com/"),
    "duolingo": ("Duolingo", "https://www.duolingo.com/"),
}


def _webapp(nombre: str):
    """(etiqueta, url) si 'nombre' es una webapp, si no None. Exacto a propósito:
    con coincidencias laxas "Google Chrome" abría la página de Google."""
    key = re.sub(r"[^a-z0-9]", "", (nombre or "").lower())
    if not key:
        return None
    return _WEB_APPS.get(key)


# ----------------------------------------------------------------------------- #
# Rutas rápidas: lo obvious se resuelve sin preguntar al modelo
#
# "abre virtualbox", "abre spotify", "abre google": antes cada una gastaba una
# ida y vuelta completa al modelo para que acabara llamando a la misma
# herramienta. Aquí se resuelven con el índice de apps y se lanzan al momento.
# ----------------------------------------------------------------------------- #

# Palabras que son de otros caminos (archivos, carpetas, páginas, la nube...).

_DOMAIN_RE = re.compile(
    r"^[a-z0-9][a-z0-9\-]*(?:\.[a-z0-9][a-z0-9\-]*)+$", re.IGNORECASE
)


# "busca información sobre X" NO es abrir Google: es pedir un resumen. Se
# resuelve por la vía de investigación (resumen breve + ofrece profundizar).

# La investigación web nunca es un diagnóstico del equipo: eso es el barrido.

# Instalar un programa. Solo y exclusivamente cuando pide instalar: si dice
# "abre X" es abrir, no instalar. El verbo tiene que estar claro.

# Los verbos que pueden significar dos cosas.
#
# "pon", "añade" y "agrega" no dicen si lo que viene es un programa o una
# cosa que se pone: "pon Spotify" (instalar) y "pon una alarma" (poner una
# alarma) son la misma frase con distinta intencion. Con el patron general,
# "pon una alarma" se entendia como "instala el programa alarma" y JARVIS se
# ponia a buscar en winget, en el hilo del chat, para nada.
#
# Con este patron se sabe CUANDO el verbo fue ambiguo. Si lo fue y el
# nombre no esta en el catalogo verificado de programas, no se instala
# nada: es otra cosa, y la atiende el camino que corresponda (la alarma, el
# recordatorio, la nota...).

# Instalar desde GitHub. Acepta URL, "dueño/repo" y "X de/en github".

# "instálame https://github.com/..." o "instala sharkdp/bat" sin decir github.

# Respuesta corta al "¿quiere que profundice?". Solo Contestaciones de verdad:
# si el señor añade un tema ("profundiza en la energía nuclear") es una petición
# nueva y no un sí, así que aquí NO se captura.


def _summarize_deep(topic: str, texto: str, fuentes: list) -> str:
    """Resumen más extenso cuando el señor pide las fuentes enteras."""
    try:
        r = brain.router.respond(
            [
                {
                    "role": "system",
                    "content": (
                        "Resume esto en español para el señor en 6-8 frases, por partes "
                        "claras, sin inventar nada que no esté en el texto. "
                        "Tono de mayordomo, directo al grano."
                    ),
                },
                {"role": "user", "content": texto[:12000]},
            ],
            heavy=True,
        )
        resumen = (r.get("reply") or "").strip()
    except Exception:
        resumen = texto[:900]
    return (
        f"Esto es lo que dicen las fuentes sobre «{topic}», señor: {resumen}\n\n"
        f"Enlaces: {', '.join(fuentes[:3])}"
    )


def _open_in_browser(url: str) -> str:
    """Abre una URL en el navegador del sistema sin pasar por el modelo.

    En segundo plano: el navegador puede tardar uno o dos segundos en arrancar
    con un sitio que no tenía abierto, y el señor no debe esperar por eso.
    """

    def _ir():
        try:
            import webbrowser as _wb

            _wb.open(url)
        except Exception as e:
            log.debug("open browser: %s", e)

    threading.Thread(target=_ir, name="abrir-web", daemon=True).start()
    return url


# Palabras que son de cortesia o de relleno: no se abren, no se instalan y
# no se buscan. Estaban saliendo como "Abierto, señor: gracias."
_CORTESIA = {
    "gracias",
    "gracias señor",
    "gracias senor",
    "muchas gracias",
    "hola",
    "hola señor",
    "hola senor",
    "buenas",
    "buenos dias",
    "buenas tardes",
    "buenas noches",
    "vale",
    "ok",
    "okey",
    "perfecto",
    "perfecto señor",
    "genial",
    "estupendo",
    "nada",
    "nada más",
    "nada mas",
    "de nada",
    "hasta luego",
    "adiós",
    "adios",
    "chao",
    "sí",
    "si",
    "claro",
    "entendido",
    "hecho",
    "listo",
    "ya",
}


def _abrir_app_windows(nombre: str) -> str | None:
    if os.name != "nt":
        return None
    from tools.system_tools import desktop_app_name, open_known_windows_app

    visible = desktop_app_name(nombre) or nombre
    try:
        if not open_known_windows_app(nombre):
            if desktop_app_name(nombre):
                return f"No encuentro la aplicación de escritorio «{visible}» en Windows."
            return None
    except OSError as exc:
        log.debug("No se pudo abrir la aplicación de Windows", exc_info=True)
        return f"No pude abrir «{visible}» en Windows. {exc.strerror or str(exc)}"
    return f"He pedido a Windows que abra «{visible}»."


def _fast_open(what: str) -> str | None:
    """Abre 'qué' (sitio, aplicación, webapp o máquina virtual).

    Devuelve la respuesta si lo resolvió, o None si no sabe qué es y le toca al
    modelo. Orden: atajo conocido (página del ciclo, webs, máquinas) ->
    dominio escrito -> aplicación instalada -> webapp de la pizarra.

    Antes las máquinas virtuales no estaban en ninguna vía rápida: "abre
    userver26" tardaba diez segundos. Y el índice de apps respondía con el
    manual en PDF de VirtualBox, porque "userver26" empieza por "user".
    """
    what = (what or "").strip(" .¿?¡!\"'")
    # Las palabras de cortesia NO son cosas que se abran. Medido: "gracias"
    # acababa en "Abierto, señor: gracias.", porque el buscador de apps
    # encuentra algo parecido. Aqui se cortan de entrada.
    if what.lower() in _CORTESIA:
        return None
    from patrones import _APP_PREFIX_RE

    what = _APP_PREFIX_RE.sub("", what)
    what = re.sub(r"^(?:la|el|los|las|un|una|mi|mis)\s+", "", what, flags=re.I)
    what = what.strip(" .¿?¡!\"'«»“”")
    if not what or len(what) < 2:
        return None

    # 0) Atajos: página del ciclo, webs por nombre y máquinas virtuales.
    # Si el señor pide la pizarra, este camino no vale: la pizarra tiene su
    # propia lista de webapps y la comprueba más abajo.
    _quiere_pizarra = bool(
        re.search(r"\b(pizarra|tablero|board)\b", what, re.IGNORECASE)
    )
    if not _quiere_pizarra and not _NO_ES_APP_RE.search(what):
        respuesta = _abrir_app_windows(what)
        if respuesta:
            return respuesta
    # "abre la página del ciclo en la pizarra": el nombre de la webapp es lo
    # de antes, no todo el rabo. Si no se quita, no hay coincidencia exacta y
    # la pregunta se cae otra vez en el modelo.
    _solo_nombre = re.sub(
        r"\s*(?:en|para|a)\s+(?:la\s+|el\s+)?"
        r"(?:pizarra|tablero|board)\b.*$",
        "",
        what,
        flags=re.IGNORECASE,
    ).strip()
    try:
        from integrations import atajos as _at

        _destino = _at.resolver(what)
    except Exception as e:
        log.debug("atajos: %s", e)
        _destino = None
    if _destino and _quiere_pizarra and _destino.get("url"):
        # Lo ha pedido en la pizarra: dentro va, no en el navegador.
        brain.emit(
            {
                "type": "open_webapp",
                "url": _destino["url"],
                "label": _destino.get("nombre") or "la página",
            }
        )
        return (
            f"Abrida {_destino.get('nombre', 'la página')} en la pizarra, "
            f"señor. Aquí la tiene."
        )
    if _destino:
        if _destino["tipo"] == "vm":
            try:
                from tools.virtualbox_tools import vbox_start_handler

                r = vbox_start_handler({"name": _destino["nombre"]})
                if r.get("already"):
                    return (
                        f"«{_destino['nombre']}» ya estaba encendida, señor. "
                        f"Listo para entrar."
                    )
                return (
                    f"Encendiendo «{_destino['nombre']}», señor. "
                    f"En un par de minutos la tiene."
                )
            except Exception as e:
                return f"No pude encender «{_destino['nombre']}», señor: {str(e)[:100]}"
        # campus y web ordinary: al navegador, y listo
        _url = _destino.get("url", "")
        if _url and _open_in_browser(_url):
            if _destino["tipo"] == "campus":
                return f"Abierta {_destino['nombre']}, señor. Con su sesión dentro."
            return f"Abierto, señor: {_url}"

    if _NO_ES_APP_RE.search(what):
        # Con la pizarra de por medio gana la pizarra: "abre la página del
        # ciclo en la pizarra" tiene que salir dentro de la pizarra, aunque
        # lleve la palabra "página", que aquí no es un programa.
        if _quiere_pizarra:
            wa0 = _webapp(_solo_nombre) or _webapp(what)
            if wa0:
                label, url = wa0
                brain.emit({"type": "open_webapp", "url": url, "label": label})
                return f"Abrida {label} en la pizarra, señor. Aquí la tiene."
        return None

    # 1) Un dominio escrito tal cual -> directamente al navegador.
    if _DOMAIN_RE.match(what):
        url = what if what.startswith("http") else "https://" + what
        if _open_in_browser(url):
            return f"Abierto, señor: {url}"

    # 3) Webapp conocida -> dentro de la pizarra, sin navegador.
    wa = _webapp(_solo_nombre) or _webapp(what)
    if wa:
        label, url = wa
        brain.emit({"type": "open_webapp", "url": url, "label": label})
        return f"Abrida {label} en la pizarra, señor. Aquí la tiene."

    # 4) Ruta o archivo con extensión: no es una app.
    if "\\" in what or "/" in what:
        return None
    return None


def _instalar_rapido(nombre: str, ambiguo: bool = False) -> str:
    """Instala la aplicación que le piden, resolviendo antes cuál es.

    No se inventa: si el catálogo no lo tiene y winget devuelve varias cosas
    parecidas, se las enseña al señor para que elija. Instalar el programa
    equivocado es peor que preguntar.

    `ambiguo` dice si el verbo fue de los que pueden significar dos cosas
    ("pon", "añade", "agrega"). Con esos verbos, solo se instala si la
    aplicación esta EN EL CATALOGO. Sin esta regla, "pon una alarma" se
    entendia como "instala el programa alarma" y JARVIS se ponia a buscar
    en winget (medio segundo, en el hilo del chat) para instalar un reloj
    despertador que el senor no queria.

    Y el winget va SIEMPRE en un hilo aparte: en un equipo con el indice
    de winget lento, son varios segundos, y el chat no puede quedarse
    parado sin contestar.
    """
    nombre = (nombre or "").strip(" .¡!¿?\"'")
    if not nombre or _NO_ES_APP_RE.search(nombre):
        return ""
    try:
        from tools import install_tools
    except Exception as e:
        log.debug("install_tools: %s", e)
        return ""

    # 1) El catálogo verificado: instantáneo y sin sorpresas.
    r = install_tools.resolver_catalogo(nombre)
    if r.get("status") == "resolved":
        brain.emit(
            {
                "type": "action_status",
                "label": "Instalando " + r["app"],
                "state": "running",
            }
        )
        try:
            install_tools.start_install(nombre)
        except Exception as e:
            log.debug("start_install: %s", e)
            return ""
        return (
            f"Entendido, señor: {r['app']}. Lo estoy instalando ahora "
            "mismo (puede tardar unos minutos). Le aviso en cuanto esté."
        )

    # 2) Verbo ambiguo + nombre que no es del catálogo: no es una instalación.
    #    "pon una alarma" es poner una alarma, no instalar un programa.
    if ambiguo:
        return ""

    # 3) winget: lento. En un hilo aparte, y se le avisa al señor.
    def _buscar():
        try:
            res = install_tools.start_install(nombre)
        except Exception as e:
            log.debug("instalacion en segundo plano: %s", e)
            return
        estado = res.get("status")
        if estado == "unknown":
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": f"No encuentro «{nombre}», señor. Dígame el nombre "
                    "exacto, o si lo ha visto en GitHub, pásamelo y lo "
                    "instalo desde allí.",
                }
            )
        elif estado == "ambiguous":
            lineas = "\n".join(
                f"  - {c['name']} ({c['id']})" for c in (res.get("candidatos") or [])
            )
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": f"He encontrado varias cosas parecidas a «{nombre}», "
                    f"señor, y no quiero instalar la que no es. Dígame "
                    f"cuál:\n{lineas}",
                }
            )
        elif estado == "already":
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": f"Ya lo tenía instalado, señor: {res.get('app', nombre)}.",
                }
            )
        else:
            app = res.get("app", nombre)
            brain.emit(
                {
                    "type": "action_status",
                    "label": "Instalando " + app,
                    "state": "running",
                }
            )
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": f"Entendido, señor: {app}. Lo estoy instalando ahora "
                    "mismo (puede tardar unos minutos). Le aviso en "
                    "cuanto esté.",
                }
            )

    brain.emit(
        {"type": "action_status", "label": "Buscando " + nombre, "state": "running"}
    )
    threading.Thread(target=_buscar, name="buscar-instalable", daemon=True).start()
    return f"Buscando «{nombre}», señor. Le aviso en cuanto sepa qué es."


def _virustotal_rapido(cleaned: str) -> str:
    """Pide a VirusTotal un veredicto de una URL o de un fichero."""
    _u = _extract_url(cleaned)
    try:
        from tools.syshealth_tools import vt_scan_file_handler, vt_scan_url_handler
    except Exception as e:
        log.debug("vt tools: %s", e)
        return ""
    brain.emit(
        {
            "type": "action_status",
            "label": "Consultando a VirusTotal",
            "state": "running",
        }
    )
    try:
        if _u:
            r = vt_scan_url_handler({"url": _u})
        else:
            m = re.search(
                r"([\w]:\\[^\"']+|[\w./\\-]+\.(?:exe|msi|scr|bat|cmd|"
                r"dll|com|jar|zip|rar|7z|iso|img|apk))",
                cleaned,
                re.IGNORECASE,
            )
            if not m:
                brain.emit(
                    {"type": "action_status", "label": "VirusTotal", "state": "failed"}
                )
                return (
                    "Dígame qué quiere que mire, señor: una dirección web o "
                    "la ruta de un fichero."
                )
            r = vt_scan_file_handler({"path": m.group(1).strip('"')})
    except Exception as e:
        brain.emit({"type": "action_status", "label": "VirusTotal", "state": "failed"})
        return f"VirusTotal no me ha podido contestar, señor: {str(e)[:160]}"
    brain.emit({"type": "action_status", "label": "VirusTotal", "state": "done"})
    mal = r.get("malicious")
    if mal is None:
        return (
            f"VirusTotal todavía no tiene veredicto para eso, señor: acaba de "
            f"enviarlo a análisis y estos tardan unos minutos. Dígamelo "
            f"otra vez en un rato y se lo repito. Informe: {r.get('link', '')}"
        )
    if mal:
        return (
            f"ATENCIÓN, señor: {mal} motores lo marcan como MALICIOSO. "
            f"No lo abra. Informe: {r.get('link', '')}"
        )
    total = sum(
        int(v or 0) for v in (r.get("stats") or {}).values() if str(v).isdigit()
    )
    return (
        f"Limpio, señor: 0 detecciones de {total or 'los'} motores de "
        f"VirusTotal. Informe: {r.get('link', '')}"
    )


# Techo de la LECTURA de una investigación (no cuenta la búsqueda). Antes no
# había ninguno y el bucle de páginas podía con seis intentos de 15 s: minuto y
# medio sin decir nada. Con red lenta o con la IP del contenedor bloqueada,
# era lo normal y no un caso raro.
PLAZO_INVESTIGACION_S = 25.0


def _research(
    topic: str, deep: bool = False, quick: bool = False, dias: int = 0
) -> str:
    """Investiga en internet y devuelve un resumen BREVE. Si ve que la
    información se queda corta, se ofrece a profundizar en vez de alargar
    la respuesta por su cuenta."""
    topic = (topic or "").strip(" .¡!¿?\"'")
    if not topic:
        return "Dígame qué investigo, señor."
    from tools.web_tools import web_fetch_handler, web_search_results_handler

    if quick:
        # Las consultas de información ordinarias usan una sola petición web
        # corta; investigar, averiguar y profundizar conservan el flujo completo.
        try:
            from tools.web_tools import quick_web_search_handler

            fast = quick_web_search_handler({"query": topic, "dias": dias})
            results = fast.get("results") or []
        except Exception as e:
            log.debug("búsqueda informativa rápida: %s", e)
            results = []
        if not results:
            return (
                f"La búsqueda rápida de «{topic}» no respondió, señor. "
                "Pídame que investigue el tema para contrastar varias fuentes."
            )
        brain._pending_deep = {
            "topic": topic,
            "urls": [r.get("url", "") for r in results[:3] if r.get("url")],
        }
        # El dato ya esta en los resultados: se contesta, no se enseña la
        # lista de enlaces. «Segun UEFA.com (26/10/2026): ...» sirve; tres
        # bullets con URLs, no.
        try:
            from tools.web_tools import respuesta_directa

            directa = respuesta_directa(results)
        except Exception as e:
            log.debug("respuesta directa: %s", e)
            directa = ""
        if directa:
            return directa + "\nSi quiere, puedo contrastarlo leyendo las fuentes."
        lines = []
        for result in results[:3]:
            title = (result.get("title") or "Resultado web").strip()
            snippet = (result.get("snippet") or "").strip()
            url = (result.get("url") or "").strip()
            line = f"• [{title}]({url})" if url else f"• {title}"
            if snippet:
                line += f" — {snippet[:320]}"
            lines.append(line)
        return (
            f"Información rápida sobre «{topic}», señor:\n"
            + "\n".join(lines)
            + "\nSi quiere, puedo contrastarlo leyendo las fuentes."
        )
    try:
        res = web_search_results_handler({"query": topic})
    except Exception as e:
        return f"No pude buscarlo, señor: {str(e)[:140]}"
    results = res.get("results") or []
    if not results:
        return (
            f"No encontré nada concluyente sobre «{topic}», señor. "
            "Pruebe con otras palabras o dígame el enlace."
        )
    cuantos = 3 if deep else 1
    trozos, fuentes = [], []
    # Techo de lectura. Sin esto, una pregunta podía quedarse hasta seis
    # páginas × 15 segundos = 90 s callados cuando los sitios bloquean la
    # lectura, que es justo lo que pasa con la salida a internet de un
    # contenedor. Se sigue probando más de un enlace (muchos sitios bloquean
    # la lectura), pero no indefinidamente: pasado el plazo se usa lo que haya.
    _fin = time.monotonic() + PLAZO_INVESTIGACION_S
    for r in results[:6]:
        if len(trozos) >= cuantos:
            break
        if time.monotonic() > _fin:
            log.debug(
                "investigación: plazo de lectura agotado con %d fuente(s)", len(fuentes)
            )
            break
        u = r.get("url") or ""
        if not u.startswith("http"):
            continue
        try:
            txt = (
                web_fetch_handler({"url": u, "timeout": 8}).get("content") or ""
            ).strip()
        except Exception:
            txt = ""
        if len(txt) > 400:
            trozos.append(txt[:3000])
            fuentes.append(u)
    if not trozos:
        # Último recurso: Wikipedia, que siempre deja leer.
        try:
            from tools.web_tools import _search_wiki

            for r in _search_wiki(topic)[:3]:
                if time.monotonic() > _fin:
                    break
                txt = (
                    web_fetch_handler({"url": r["url"], "timeout": 8}).get("content")
                    or ""
                ).strip()
                if len(txt) > 400:
                    trozos.append(txt[:3000])
                    fuentes.append(r["url"])
                    break
        except Exception as e:
            log.debug("research wiki: %s", e)
    if not trozos:
        return (
            f"Sí, {topic} sale en varios sitios, señor, pero las páginas no me "
            "dejan leerlas. Le doy la dirección principal: "
            f"{results[0].get('url', '')}"
        )
    cuerpo = "\n\n---\n\n".join(trozos)[: 9000 if deep else 5000]
    try:
        r2 = brain.router.respond(
            [
                {
                    "role": "system",
                    "content": (
                        "Resume esto en español para el señor: 3 frases como máximo, "
                        "solo lo esencial y sin inventar nada que no esté aquí. "
                        "Tono de mayordomo, seco y directo."
                    ),
                },
                {"role": "user", "content": cuerpo},
            ],
            light=not deep,
        )
        resumen = (r2.get("reply") or "").strip()
    except Exception:
        resumen = cuerpo[:400]
    head = "Profundizando" if deep else "He investigado"
    salida = f"{head} «{topic}», señor. En corto: {resumen}"
    if not deep:
        brain._pending_deep = {
            "topic": topic,
            "urls": fuentes or [r.get("url", "") for r in results[:3]],
        }
        salida += (
            " ¿Quiere que profundice en algo concreto o que le lea las fuentes enteras?"
        )
    else:
        brain._pending_deep = None
        salida += f" Fuentes: {', '.join(fuentes[:3])}"
    return salida


def _aviso_instalacion(res: dict) -> None:
    """Lo llama install_tools cuando la instalación termina (o falla)."""
    app = res.get("app") or "la aplicación"
    try:
        brain.emit(
            {
                "type": "action_status",
                "label": app,
                "state": "done" if res.get("ok") else "failed",
            }
        )
        if res.get("ok"):
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": f"Listo, señor: {app} ya está instalada. Ya puede "
                    f"pedirme que la abra cuando quiera.",
                }
            )
        else:
            det = (res.get("detalle") or "").strip().replace("\n", " ")
            det = det[-220:] if len(det) > 220 else det
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": f"No he podido terminar de instalar {app}, señor."
                    + (f" El instalador dijo: {det}" if det else ""),
                }
            )
    except Exception as e:
        log.debug("aviso de instalación: %s", e)


def _instalar_desde_github(ref: str) -> str:
    """Instala la publicación oficial de un repositorio de GitHub."""
    ref = (ref or "").strip(" .¡!¿?\"'")
    if not ref:
        return ""
    try:
        from tools import github_tools as _gh
    except Exception as e:
        log.debug("github_tools: %s", e)
        return ""
    try:
        r = _gh.consultar_github(ref)
    except Exception as e:
        log.debug("consultar_github: %s", e)
        return ""
    estado = r.get("status")
    if estado in ("no_repo", "limite"):
        return f"He mirado en GitHub, señor, pero {r.get('detalle', '')}"
    if estado == "ambiguous":
        lineas = "\n".join(
            f"  - {c['name']} ({c.get('stars', 0)} estrellas)"
            + (f": {c['desc']}" if c.get("desc") else "")
            for c in (r.get("candidatos") or [])
        )
        return (
            f"He encontrado varios repositorios con ese nombre, señor. "
            f"Dígame cuál quiere:\n{lineas}"
        )
    if estado in ("sin_acceso", "sin_publicacion", "sin_paquete_windows"):
        brain.emit({"type": "action_status", "label": "GitHub", "state": "failed"})
        return f"He mirado en GitHub, señor, pero {r.get('detalle', '')}"
    if estado != "ready":
        return ""
    brain.emit(
        {
            "type": "action_status",
            "label": f"Descargando {r.get('repo', '')}",
            "state": "running",
        }
    )
    try:
        _gh.start_install_github(ref)
    except Exception as e:
        log.debug("start_install_github: %s", e)
        return ""
    mb = round((r.get("tamano") or 0) / 1048576, 1)
    return (
        f"Entendido, señor: {r.get('repo')} versión {r.get('tag', '')}. "
        f"Descargando {r.get('paquete')} ({mb} MB) e instalándolo. "
        "Le aviso en cuanto esté."
    )


def _aviso_instalacion_github(res: dict) -> None:
    """Lo llama github_tools cuando la descarga/instalación termina."""
    try:
        repo = res.get("repo", "")
        ok = res.get("status") == "instalado" and res.get("ok")
        brain.emit(
            {
                "type": "action_status",
                "label": repo or "GitHub",
                "state": "done" if ok else "failed",
            }
        )
        if ok:
            det = (res.get("detalle") or "").strip()
            extra = f" {det}" if det else ""
            try:
                from tools.system_tools import refresh_index

                refresh_index()
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "main.py.modulo")
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": f"Listo, señor: {repo} {res.get('tag', '')} instalado.{extra}",
                }
            )
        else:
            det = (res.get("detalle") or "").strip().replace("\n", " ")
            det = det[-240:] if len(det) > 240 else det
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": f"No he podido terminar con {repo}, señor."
                    + (f" {det}" if det else ""),
                }
            )
    except Exception as e:
        log.debug("aviso github: %s", e)


# --- Visión de ventana concreta (segundo plano incluido) ---
_WIN_VERB_RE = re.compile(
    r"\b(?:mira|observa|describe|dime\s+qu[eé]\s+hay\s+en)\b", re.IGNORECASE
)
_WIN_OF_RE = re.compile(r"\bventana\b\s*(?:de\s+|del\s+)?(\S+)?", re.IGNORECASE)
_WIN_APPS = {
    "brave": "brave",
    "chrome": "chrome",
    "edge": "edge",
    "firefox": "firefox",
    "vscode": "code",
    "visual": "code",
    "code": "code",
    "discord": "discord",
    "whatsapp": "whatsapp",
    "spotify": "spotify",
    "word": "winword",
    "excel": "excel",
    "notepad": "notepad",
    "bloc": "notepad",
    "terminal": "terminal",
    "cmd": "cmd",
    "powershell": "powershell",
    "explorador": "explorer",
    "explorer": "explorer",
    "steam": "steam",
    "juego": "",
    "juegos": "",
}


def _window_target(cleaned: str) -> str | None:
    """Devuelve target ("" = al frente) o None si no es petición de ventana."""
    if not _WIN_VERB_RE.search(cleaned) or _CAM_WORD_RE.search(cleaned):
        return None
    m = _WIN_OF_RE.search(cleaned)
    if m:
        return (m.group(1) or "").strip()
    low = cleaned.lower()
    for word, frag in _WIN_APPS.items():
        if re.search(r"\b" + re.escape(word) + r"\b", low):
            return frag
    return None


_CAM_FRAME_TIMEOUT = 25.0


def _request_camera_frame(prompt: str, warmup_sec: float = 4.0) -> None:
    """Pide un frame al overlay con watchdog: enciende la cámara, espera que
    arranque, registra el pendiente y si en _CAM_FRAME_TIMEOUT no llega nada,
    avisa por voz y lo mete al bus de autocorrección (antes quedaba colgado
    en 'Analizando, señor…' para siempre)."""
    token = time.time()

    def _on_frame(_b64: str, _prompt: str) -> None:
        try:
            from vision.analyzer import analyze_webcam_frame

            res = analyze_webcam_frame(_b64, _prompt)
            brain.emit({"type": "assistant_reply", "text": res})
        except Exception as e:
            log.debug("camera analyze: %s", e)
            try:
                from memory import selfheal as _sh

                _sh.report_error("camera", e, "analizando frame de webcam")
                _sh.fix_now()
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "main.py.modulo")
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": f"No pude analizar la cámara, señor: {e}. "
                    "Me pongo a arreglarlo ahora mismo.",
                }
            )

    def _run():
        try:
            brain.emit({"type": "camera_mode", "state": "on"})
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        time.sleep(warmup_sec)
        brain._pending_camera_analyze = (_on_frame, prompt, token)
        try:
            brain.emit({"type": "camera_analyze_request", "message": prompt})
        except Exception as e:
            log.debug("camera req: %s", e)
        time.sleep(_CAM_FRAME_TIMEOUT)
        if (
            getattr(brain, "_pending_camera_analyze", None)
            and brain._pending_camera_analyze[2] == token
        ):
            brain._pending_camera_analyze = None
            # Respaldo: si la pizarra no manda nada (está cerrada, o el equipo
            # no tiene Media Foundation y Chromium no abre la cámara), el
            # cerebro hace la foto él mismo con OpenCV.
            try:
                import base64 as _b64

                from vision.webcam import obtener as _wc

                jpg = _wc().jpeg(70)
                if jpg:
                    log.info("cámara: sin frame del overlay, tiro con OpenCV")
                    _on_frame(_b64.b64encode(jpg).decode("ascii"), prompt)
                    return
            except Exception as e:
                log.debug("respaldo de cámara: %s", e)
            brain.emit(
                {
                    "type": "assistant_reply",
                    "text": "No pude acceder a la cámara, señor: el overlay no "
                    "me envió imagen y mi captura directa tampoco. "
                    "Lo registro y me pongo a arreglarlo ahora mismo.",
                }
            )
            try:
                from memory import selfheal as _sh

                _sh.report_error(
                    "camera",
                    "Sin frame del overlay en 25s (overlay cerrado o sin permiso)",
                    prompt[:300],
                )
                _sh.fix_now()
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "main.py.modulo")

    threading.Thread(target=_run, daemon=True, name="cam-req").start()


# --- Biblioteca local de apuntes (carpetas con PDF/DOCX/TXT/MD) ---
# --- Estado de VMs: preguntas de solo-lectura (siempre en fresco, sin memoria) ---
_VM_STATUS_RE = re.compile(
    r"\b(qu[ée]|cu[áa]les|lista|dime|estado|est[áa]n?|hay|tienes)\b.{0,40}\b(m[áa]quinas?|vms?)\b|"
    r"\b(m[áa]quinas?|vms?)\b.{0,40}\b(encendid|apagad|estado|lista|cu[áa]nt)\b|"
    # "dime el estado de virtualbox": el sustantivo va detrás.
    r"\b(estado|listado|resumen)\b.{0,20}\b(virtualbox|virtual\s?box)\b",
    re.IGNORECASE,
)
_VM_STATE_TALK = re.compile(r"\b(encendid|apagad)[ao]s?\b", re.IGNORECASE)
_VM_NOUN = re.compile(
    r"\b(m[áa]quinas?|vms?|server|ubuntu|windows|debian|virtualbox)\b", re.IGNORECASE
)
_VM_ACTION_RE = re.compile(
    r"\b(arranca|enciende|prende|apaga|para|crea|desbloquea|despierta|abre|ejecuta|instala|reinicia|borra|clona)\b",
    re.IGNORECASE,
)
# Ejecución directa: "ejecuta|escribe <comando> [en <destino>]" (sin LLM que invente).


_SCAN_KEYWORDS = (
    "problema",
    "error",
    "fallo",
    "vulnerabilidad",
    "virus",
    "malware",
    "seguridad",
    "sistema",
    "ordenador",
    "equipo",
    "pc",
)


def _run_system_scan(cleaned: str) -> str:
    """Investiga el equipo entero y pregunta antes de tocar nada."""
    try:
        from tools.diag_tools import system_diagnose_handler
    except Exception as e:
        return f"No pude preparar la investigación, señor: {e}"
    areas = ""
    low = cleaned.lower()
    if "seguridad" in low or "virus" in low or "vulnerab" in low:
        areas = "seguridad"
    elif "rendimiento" in low or "lento" in low or "optimiz" in low:
        areas = "rendimiento"
    elif (
        "voz" in low
        or "tts" in low
        or "stt" in low
        or "micrófono" in low
        or "micro" in low
    ):
        areas = "jarvis"
    brain.emit(
        {"type": "action_status", "label": "Investigando el equipo", "state": "running"}
    )
    try:
        res = system_diagnose_handler({"areas": areas})
    except Exception as e:
        brain.emit(
            {"type": "action_status", "label": "Investigación", "state": "failed"}
        )
        return f"La investigación falló, señor: {e}"
    brain.emit(
        {"type": "action_status", "label": "Investigación terminada", "state": "done"}
    )
    fallos = res.get("problems", 0)
    if not fallos:
        return (
            f"He revisado el equipo entero, señor: {res.get('total', 0)} "
            "comprobaciones y nada fuera de orden. Su sistema está sano."
        )
    det = [
        f"{f['area']}: {f['detail']}"
        for f in res.get("findings", [])
        if f.get("ok") is False
    ]
    _lst = "; ".join(det[:4])
    brain._pending_scan = res
    return (
        f"Investigación terminada, señor. {fallos} problema(s) de "
        f"{res.get('total', 0)} comprobaciones: {_lst}. "
        "¿Quiere que los arregle? Diga sí o no."
    )


def _apply_scan_fixes(res: dict) -> str:
    """El señor autorizó: manda cada hallazgo al reparador (pide permiso por
    acción si es delicado) y responde con lo que hará."""
    from memory import selfheal as _sh

    n = 0
    for f in res.get("findings", []):
        if f.get("ok") is not False:
            continue
        _sh.report(
            f"scan:{f.get('area', 'sistema')}",
            f"{f.get('area')}: {f.get('detail')}",
            "hallazgo de la investigación del equipo",
        )
        n += 1
    if not n:
        return "No queda nada que reparar, señor."
    return (
        f"Entendido, señor. He registrado {n} hallazgo(s) y le pediré "
        "permiso antes de cada reparación."
    )


_URL_RE = re.compile(r"((?:https?://|www\.)[^\s\"'<>]+)", re.IGNORECASE)


def _extract_url(text: str) -> str:
    m = _URL_RE.search(text or "")
    if not m:
        return ""
    u = m.group(1)
    # Quita puntuación final SOLO si no cierra un paréntesis/corchete abierto.
    while u and u[-1] in ".,;:!?":
        u = u[:-1]
    if u.endswith(")") and u.count(")") > u.count("("):
        u = u[:-1]
    if u.endswith("]") and u.count("]") > u.count("["):
        u = u[:-1]
    return u


def _last_url() -> str:
    """La última URL mencionada, por si dice 'esta página'."""
    try:
        for m in reversed(db.get_recent_messages(limit=12)):
            u = _extract_url(m.get("content", "") or "")
            if u:
                return u
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main.py.modulo")
    return ""


def _read_page(url: str, abrir: bool = False) -> str:
    """Lee la página y la resume. Solo abre el navegador si se le pide."""
    if abrir:
        try:
            import webbrowser as _wb

            _wb.open(url)
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
    try:
        from tools.web_tools import web_fetch_handler

        r = web_fetch_handler({"url": url, "timeout": 20})
    except Exception as e:
        return f"No pude leer esa página, señor: {str(e)[:120]}"
    txt = (r.get("content") or "").strip()
    if not txt:
        return (
            f"No he podido extraer el contenido de {url}, señor. "
            "Puede estar bloqueada o depender de JavaScript."
        )
    cuerpo = txt[:6000]
    try:
        res = brain.router.respond(
            [
                {
                    "role": "system",
                    "content": "Resume esta página en español, en 4 frases como máximo, sin "
                    "inventar nada que no esté en el texto. Empieza por lo "
                    "esencial. Tono de mayordomo, secas y al grano.",
                },
                {"role": "user", "content": cuerpo},
            ],
            light=True,
        )
        resumen = (res.get("reply") or "").strip()
    except Exception:
        resumen = cuerpo[:600]
    aviso = "Página abierta y leída, señor" if abrir else "He leído"
    return f"{aviso} {url}, señor. En resumen: {resumen}"


def _vm_status_asked(cleaned: str) -> bool:
    if _VM_ACTION_RE.search(cleaned):
        return False
    if _VM_STATUS_RE.search(cleaned):
        return True
    return bool(_VM_STATE_TALK.search(cleaned) and _VM_NOUN.search(cleaned))


def _sin_tildes(texto: str) -> str:
    """Minúsculas sin tildes: para comparar lo que dice el micro con lo escrito.

    El reconocimiento de voz devuelve "la pagina del ciclo" y el patrón pedía
    "página": no encajaba y la pregunta acababa respondida con VirtualBox.
    """
    import unicodedata

    t = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _campus_status_reply(cleaned: str) -> str:
    """Responde en fresco si la página del ciclo está dentro, y por su cuenta.

    Antes estas preguntas no las cogía nadie: llegaban al modelo, que con las
    herramientas vbox_* a la vista contestaba con el estado de VirtualBox.
    """
    try:
        from integrations import campus as _campus

        dentro = bool(_campus.login())
    except Exception as e:
        return (
            f"No pude comprobar la página del ciclo, señor: "
            f"{str(e)[:90]}. Si quiere, la abro."
        )
    if dentro:
        return (
            "La página del ciclo está abierta y con su sesión dentro, señor. "
            "Listo para entrar."
        )
    return (
        "La página del ciclo se ha quedado sin sesión, señor. "
        "Dígame «desbloquéala» y la entro con su usuario."
    )


def _about_campus(cleaned: str) -> bool:
    """¿Está hablando de la página del ciclo (o de lo último que abrió)?

    Todo se compara sin tildes, porque por voz casi nunca llegan.
    """
    t = _sin_tildes(cleaned)
    if re.search(r"\b(maquina|vm|userver|virtualbox|servidor|ubuntu|debian)\b", t):
        return False  # si habla de VM, es una VM
    if re.search(
        r"\b(pagina\s+del\s+ciclo|pagina\s+de\s+aviesau|campus|"
        r"aviesau|aula\s+virtual|moodle)\b",
        t,
    ):
        return True
    if re.search(r"\bciclo\b", t) and not re.search(
        r"\b(luz|electri|energia|bici|carbono|formacion)\b", t
    ):
        return True
    # "está abierta", "funciona": el hilo reciente dice de qué va.
    return bool(_ANTECEDENTE_RE.search(t) and _last_page_context_is_campus())


# --- Atajos del campus: se responden con el índice, sin llamar al modelo ---
_CURSOS_RE = re.compile(
    r"\b(qu[ée]\s+(?:materias|asignaturas|curso|asignaturas)|"
    r"mis\s+cursos|que\s+cursos\s+tengo|lista\s+de\s+cursos|"
    r"cursos\s+que\s+tengo|mis\s+materias|que\s+materias)\b",
    re.IGNORECASE,
)
_NOTAS_RE = re.compile(
    r"\b(mis\s+notas|las\s+notas|que\s+notas\s+tengo|"
    r"notas\s+de\s+(?:que\s+)?curso|cuantas\s+notas)\b",
    re.IGNORECASE,
)
_BUSCAR_CAMPUS_RE = re.compile(
    r"\b(busca|buscar|buscame|encuentra|encuentrame|dime\s+donde|qu[ée]\s+(?:hay|tengo)\s+en)\b"
    r"[^.?!\n]{0,40}\b(campus|ciclo|aviesau|asignatura|materia|tarea|actividad)\b",
    re.IGNORECASE,
)
_REFRESCAR_RE = re.compile(
    r"\b(actualiza|actualizar|refresca|refrescar|reindexa|"
    r"vuelve\s+a\s+mirar|revisa)\b[^.?!\n]{0,25}\b(campus|ciclo|aviesau|notas|entregas)\b",
    re.IGNORECASE,
)
_CURSO_NOMBRADO_RE = re.compile(
    r"\b(?:que\s+hay\s+en|que\s+tiene|contenido\s+de|detalle\s+de|"
    r"de\s+que\s+va|sobre\s+que\s+es|explica(?:me)?|habla(?:me)?\s+de)\b"
    r"[^.?!\n]{0,40}?\b(?P<curso>[a-z\u00c1\u00e1\u00e9\u00ed\u00f3\u00fa\u00f1]{3,40})\s*$",
    re.IGNORECASE,
)


# Palabras sueltas que se parecen a un atajo pero son conversación normal.
# Sin esta lista, decir «as» abría as.com y «mas» hacía cualquier cosa.
_PARECE_UN_ATAJO = {
    "as",
    "ala",
    "ave",
    "mas",
    "son",
    "ver",
    "vez",
    "dia",
    "ano",
    "que",
    "cual",
    "quien",
    "como",
    "donde",
    "cuando",
    "porque",
    "para",
    "pero",
    "con",
    "sin",
    "sobre",
    "bajo",
    "tras",
    "desde",
    "hasta",
    "cada",
    "algo",
    "nada",
    "todo",
    "todos",
    "uno",
    "dos",
    "tres",
    "fin",
    "red",
    "si",
    "no",
    "ya",
    "aqui",
    "alli",
    "esto",
    "ese",
    "esa",
    "aquel",
    "tal",
    "ahora",
    "luego",
    "despues",
    "antes",
    "siempre",
    "nunca",
}


def _atajo_directo(cleaned: str) -> str:
    """Basta decir el nombre: «marca», «userver26», «ciclo», «notion».

    Para lo que no hace falta pensar, el señor no tiene que escribir una frase.
    Si la palabra suelta no es de nada conocido, se devuelve vacío y sigue la
    conversación normal: aquí no se inventa.
    """
    t = _sin_tildes(cleaned).strip(" .?!,;:¡¿'\"")
    t = re.sub(r"^(?:por favor\s+|oye\s+|a ver\s+|venga\s+|anda\s+)", "", t).strip()
    t = re.sub(r"\s+(?:por favor|ahora|venga|vamos)$", "", t).strip()
    if not t or len(t) < 3 or len(t) > 42:
        return ""
    palabras = t.split()
    if len(palabras) > 4:
        return ""
    if palabras[0] in _PARECE_UN_ATAJO:
        return ""
    # Si trae un verbo es una frase, no un comando suelto.
    if re.search(
        r"\b(abre|abrir|dime|diga|busca|cuantas|cuantos|por|que|"
        r"como|cuando|porque|quiere|sirve|haz|pon|ponme)\b",
        t,
    ):
        return ""

    # 1) Máquina virtual, web, o la página del ciclo.
    try:
        from integrations import atajos as _at

        destino = _at.resolver(t)
    except Exception as e:
        log.debug("atajo directo: %s", e)
        destino = None
    if destino:
        if destino["tipo"] == "vm":
            try:
                from tools.virtualbox_tools import vbox_start_handler

                r = vbox_start_handler({"name": destino["nombre"]})
                if r.get("already"):
                    return (
                        f"«{destino['nombre']}» ya estaba encendida, señor. "
                        f"Ahí la tiene."
                    )
                return (
                    f"Encendiendo «{destino['nombre']}», señor. "
                    f"En un par de minutos la tiene."
                )
            except Exception as e:
                return f"No pude encender «{destino['nombre']}», señor: {str(e)[:100]}"
        _url = destino.get("url", "")
        if _url:
            _open_in_browser(_url)
            if destino["tipo"] == "campus":
                return "Abierta la página del ciclo, señor. Con su sesión dentro."
            return f"Abierto, señor: {_url}"

    # 2) Asignatura suelta: los apuntes de esa materia, al instante.
    try:
        from integrations import campus_index as _ix

        nombre = _ix.mejor_curso(t)
        if nombre:
            # Con solo el nombre de la asignatura se enseña el temario: qué
            # secciones tiene, qué actividades y qué notas. Si además concreta
            # un tema ("dime nftables de sistemas operativos"), van los apuntes.
            return _ix.detalle(nombre)
    except Exception as e:
        log.debug("atajo directo apuntes: %s", e)

    # 3) Webapp de la pizarra (youtube, whatsapp, maps...).
    wa = _webapp(t)
    if wa:
        label, url = wa
        brain.emit({"type": "open_webapp", "url": url, "label": label})
        return f"Abrida {label} en la pizarra, señor. Aquí la tiene."

    # 4) Programa instalado.
    try:
        from tools.system_tools import _launch_native, lookup_app

        dest = lookup_app(t)
        if dest:
            _launch_native(dest)
            return f"Abierto, señor: {t}."
    except Exception as e:
        log.debug("atajo directo app: %s", e)
    return ""


def _campus_atajo(cleaned: str) -> str:
    """Preguntas del campus resueltas con el índice, sin modelo y al instante."""
    t = _sin_tildes(cleaned)
    try:
        from integrations import campus_index as ix
    except Exception as e:
        log.debug("campus index no disponible: %s", e)
        return ""
    try:
        if _REFRESCAR_RE.search(t):
            ix.refrescar()  # en segundo plano: no se para a esperar
            return (
                "Voy refrescando el campus, señor. En un par de minutos "
                "lo tengo al día.\n\n" + ix.resumen()
            )
        if _CURSOS_RE.search(t):
            return ix.resumen()
        if _NOTAS_RE.search(t):
            idx = ix.construir()
            con_notas = [
                (f.get("nombre", ""), n)
                for f in idx.get("cursos", {}).values()
                for n in f.get("notas", [])
                if n.get("nota")
            ]
            if con_notas:
                lineas = [
                    f"  · {c}: {n['item']} = {n['nota']}" for c, n in con_notas[:14]
                ]
                return "Sus notas, señor:\n" + "\n".join(lineas)
            from tools.campus_tools import campus_grades_handler

            try:
                return campus_grades_handler({}) or ix.resumen()
            except Exception:
                return ix.resumen()
        if _BUSCAR_CAMPUS_RE.search(t):
            palabra = re.sub(
                r"^.*?\b(?:busca|buscar|buscame|encuentra|"
                r"encuentrame|dime\s+donde|que\s+hay\s+en)\b",
                "",
                t,
                flags=re.IGNORECASE,
            ).strip()
            palabra = re.sub(
                r"\b(en|de|del|la|el|los|las|un|una|algo|sobre|"
                r"campus|ciclo|aviesau|asignatura|materia|mis|tareas?|"
                r"actividad|actividades)\b",
                " ",
                palabra,
            ).strip()
            palabra = re.sub(r"\s+", " ", palabra).strip()
            if len(palabra) < 3:
                return ix.resumen()
            hallados = ix.buscar(palabra, limite=10)
            if not hallados:
                return (
                    f"No encuentro «{palabra}» en su campus, señor. \n\n{ix.resumen()}"
                )
            lineas = [
                f"  · [{h['tipo']}] {h['texto']} ({h['curso']})" for h in hallados[:8]
            ]
            return (
                f"Encontré {len(hallados)} cosas con «{palabra}», señor:\n"
                + "\n".join(lineas)
            )
        m = _CURSO_NOMBRADO_RE.search(t)
        if m:
            nombre = ix.mejor_curso(m.group("curso"))
            if nombre:
                return ix.detalle(nombre)
    except Exception as e:
        log.warning("campus atajo fallo: %s", e)
    return ""


# "dime las configuraciones DHCP", "enséñame el tema de nftables"
_APUNTES_VERBOS = re.compile(
    r"\b(dime|dime\s+que|dime\s+como|dame|dame\s+los|mu[ée]strame|ens[ée][ñn]ame|"
    r"explica(me)?|explicame|cu[ée]ntame|ponme|muestrame|leeme|dime\s+como\s+se|"
    r"que\s+hay\s+en|que\s+dice|que\s+trata|de\s+que\s+va|sobre\s+que\s+es|"
    r"d[óo]cumentos?|apuntes?|documentaci[óo]n|temas?|contenido)\b",
    re.IGNORECASE,
)
_APUNTES_PIDE = re.compile(
    r"\b(dime|dame|mu[ée]strame|ens[ée][ñn]ame|explica(me)?|cu[ée]ntame|"
    r"ponme|leeme|ver|mirar|lee|leer|busca(me)?|quiero\s+ver|"
    r"necesito|quiero)\b",
    re.IGNORECASE,
)
_APUNTES_TEMAS = re.compile(
    r"\b(dhcp|nftables|iptables|samba|sssd|dns|wireshark|tcpdump|lynis|pam|"
    r"nmap|apache|nginx|postgresql|mysql|kerberos|ldap|ssl|tls|ssh|vlan|"
    r"enrutamiento|subnetting|segmentaci[óo]n|firewall|router|servidor|"
    r"seguridad\s+inform[áa]tica|sistemas\s+operativos|servicios\s+en\s+rede|"
    r"redes|criptograf[ií]a|auditor[ií]a|planificaci[óo]n|respaldo|"
    r"econom[ií]a\s+circular|aplicaciones\s+web|apuntes|notas)\b",
    re.IGNORECASE,
)
# Lo que pide pensar en vez de leer: eso lo responde el modelo, con los
# apuntes inyectados, que es donde se lucen.
_APUNTES_RAZONAR = re.compile(
    r"\b(explica(me)?|expl[íi]came|explicas?|por\s+qu[ée]|para\s+qu[ée]|"
    r"c[óo]mo\s+(?:se|hago|puedo)|como\s+funciona|qu[ée]\s+es\s+la\s+diferencia|"
    r"compara\w*|diferencia\w*|analiza\w*|resume\w*|hazme\s+un|ayudame\s+a|"
    r"sabes\s+alguna|recomi[ée]ndame|sugerencia)\b",
    re.IGNORECASE,
)


def _inyectar_apuntes(cleaned: str) -> bool:
    """¿Esta pregunta va de un tema de sus cursos? Si es así, hay que darle
    los apuntes antes de que conteste el modelo."""
    t = _sin_tildes(cleaned)
    if _APUNTES_TEMAS.search(t) or _about_campus(t):
        return len(t) > 12  # sin tonterías de dos palabras
    return False


def _tema_de_la_pregunta(cleaned: str) -> str:
    """Saca el tema de 'dime las configuraciones dhcp' -> 'configuraciones dhcp'."""
    t = re.sub(
        r"^\s*(?:por favor\s+|oye\s+|a ver\s+)?", "", cleaned, flags=re.IGNORECASE
    )
    t = _APUNTES_VERBOS.sub(" ", t)
    t = _APUNTES_PIDE.sub(" ", t)
    t = re.sub(
        r"\b(por\s+favor|ahora|mismo|mas\s+tarde|hazme|ha[z|]me)\b",
        " ",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(
        r"\b(el|la|los|las|un|una|de|del|en|con|sobre|para|mis|tus|"
        r"apuntes|notas|temas?|contenido|documentos?|y)\b",
        " ",
        t,
        flags=re.IGNORECASE,
    )
    # "cual es el tema de X" -> "X"
    t = re.sub(
        r"^\s*(?:cual\s+es|que\s+es|que\s+son|hay|cuanto|cuantas|"
        r"dime|mira|ver|vamos)\b",
        " ",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(r"\s+", " ", t).strip(" ?!.")
    return t


def _campus_apuntes_atajo(cleaned: str) -> str:
    """Pregunta por un tema de sus cursos: respuesta con los apuntes, al instante."""
    t = _sin_tildes(cleaned)
    if not (_APUNTES_VERBOS.search(t) or _APUNTES_PIDE.search(t)):
        return ""
    # "explícame", "¿cómo se hace?" y "¿por qué?" piden razonamiento, no un
    # recite: eso lo hace el modelo, con los apuntes delante (ver más abajo).
    if _APUNTES_RAZONAR.search(t):
        return ""
    tema = _tema_de_la_pregunta(t)
    if len(tema) < 4:
        return ""
    # "dime cuanto queda para cenar" no tiene que buscarse en los apuntes:
    # tiene que salir un tema de verdad, no cualquier frase de dos palabras.
    if not _APUNTES_TEMAS.search(tema):
        return ""
    try:
        from integrations import campus_apuntes as ap

        if not ap.buscar(tema, limite=1):
            return ""
        return ap.respuesta(tema)
    except Exception as e:
        log.debug("apuntes atajo: %s", e)
    return ""


_RUTA_FICHERO = re.compile(
    r"[\"']?((?:[A-Za-z]:\\|\\\\)[^\"'<>|*?\r\n]{2,240}?\.[A-Za-z0-9]{1,8})[\"']?"
)
_ANALIZAR_RE = re.compile(
    r"\b(analiza(me|r)?|analizar|estudiar|examina(me|r)?|revisar|revisa(me|r)?|"
    r"resume(me|r)?|resumir|leer|leeme|de\s+que\s+va|de\s+que\s+trata|"
    r"que\s+tiene|que\s+hay\s+en|que\s+hay\s+dentro|informaci[óo]n\s+de|"
    r"dime\s+de\s+que\s+va|mira\s+este|mira\s+esta)\b",
    re.IGNORECASE,
)


def _fichero_que_se_pide(cleaned: str) -> str:
    """La ruta de un archivo dentro de lo que ha escrito el señor."""
    m = _RUTA_FICHERO.search(cleaned)
    if m and os.path.exists(os.path.expandvars(m.group(1))):
        return os.path.expandvars(m.group(1))
    return ""


def _atajo_archivo(cleaned: str) -> str:
    """«analiza C:\\...\\notas.pdf» o «de qué va este C:\\...\\notas.docx».

    Lo primero se responde sin modelo: se lee el archivo y se dice qué es.
    """
    ruta = _fichero_que_se_pide(cleaned)
    if not ruta:
        return ""
    if not (_ANALIZAR_RE.search(cleaned) or _sin_tildes(cleaned).strip() == ""):
        return ""
    try:
        import file_analysis as _fa

        if _sin_tildes(cleaned).strip() == "":
            return _fa.respuesta_rapida(ruta)
        return _fa.respuesta_rapida(ruta)
    except Exception as e:
        log.debug("atajo archivo: %s", e)
    return ""


def _corto_si_se_paso(cleaned: str, se_agot_o: bool) -> str:
    """Respuesta corta cuando no da tiempo a pensar. Útil, no un silencio.

    Si el tema es de sus cursos, se le da el pasaje de los apuntes, que está
    leído y es inmediato. Si no, se dice la verdad y se ofrece el atajo.
    """
    try:
        from intentos import clasificar

        info = clasificar(cleaned)
        if info.get("es_tema_campus"):
            from integrations import campus_apuntes as ap

            tema = _tema_de_la_pregunta(_sin_tildes(cleaned)) or cleaned
            r = ap.respuesta(tema)
            if r and "No encuentro" not in r:
                return r
    except Exception as e:
        log.debug("corto si se paso: %s", e)
    if se_agot_o:
        return (
            "Tardaba demasiado en darle vueltas, señor, y no le hago "
            "esperar más. Si quiere, se lo resumo en pocas líneas: "
            "dígame «rápido» y va al grano."
        )
    return "Perdón, señor, no me ha salido la respuesta. ¿Me lo repite con otra forma?"


def _atajo_maquinas(cleaned: str) -> str:
    """Máquinas virtuales: las que más se usan, y por eso las más rápidas.

    Habla como hables: «abre su punto 26» es «userver 26», y JARVIS lo
    entiende por el número. Si hay dos que encajan, pregunta cuál en vez de
    encender la que no es.
    """
    t = _sin_tildes(cleaned)
    try:
        from integrations import vms as _vms
    except Exception as e:
        log.debug("vms: %s", e)
        return ""

    # 1) Listarlas.
    if re.search(
        r"\b(cuales|que|listar|lista|mis|ten|tienes|hay|"
        r"dime|ensename|muestrame)\b",
        t,
    ) and re.search(
        r"\b(maquinas|machine|vms|virtualbox|equipos?|"
        r"cuales son)\b",
        t,
    ):
        return _vms.resumen(preguntar=True)
    if re.search(
        r"^\s*(maquinas|que\s+maquinas|listar\s+maquinas|"
        r"dime\s+las\s+maquinas|que\s+tengo\s+de\s+maquinas)\s*$",
        t,
    ):
        return _vms.resumen()

    # 2) Encender / abrir una.
    _m_abrir = re.search(
        r"\b(abre|abrir|abreme|enciende|encender|prende|"
        r"arranca|inicia|levanta|poner en marcha)\b",
        t,
    )
    _m_parar = re.search(
        r"\b(apaga|apagar|para|parar|deten|detiene|"
        r"apagala|sacala)\b",
        t,
    )
    _nombre = _vms.buscar(t)
    if not _nombre.get("nombre") and not _nombre.get("candidatos"):
        _nombre = _vms.buscar(
            re.sub(
                r"\b(abre|abrir|abreme|enciende|encender|"
                r"prende|arranca|inicia|levanta|"
                r"la|el|los|las|de|del|por|favor)\b",
                " ",
                t,
            )
        )
    if _nombre.get("candidatos") and (_m_abrir or _m_parar):
        return (
            f"Veo dos que pueden ser, señor: "
            f"{' o '.join(_nombre['candidatos'][:3])}. ¿Cuál?"
        )
    if not _nombre.get("nombre"):
        return ""
    if _m_parar and not _m_abrir:
        return _vms.apagar(_nombre["nombre"])
    if not _m_abrir:
        # Sin verbo: si dijo el nombre solo, se enciende. Es lo que espera
        # el señor, y si solo preguntaba por su estado, se le contesta.
        if re.search(r"\b(encendida|apagada|estado|como\s+va|que\s+tal)\b", t):
            return _vms.estado(_nombre["nombre"])
        _m_abrir = True

    # 3) Apagarla o pausarla.
    if re.search(r"\b(pausa|pausar|pausala|suspende|suspender)\b", t):
        return _vms.pausar(_nombre["nombre"])
    return _vms.encender(_nombre["nombre"])


def _reloj_de_espera(segundos: float = 0.0) -> float:
    """Cuánto puede tardar este mensaje. Lo urgentísimo, nada: eso ya se
    resolvió con un atajo. Lo que hay que pensar, con techo: 25 segundos para
    analizar y 15 para charlar. Nunca se pasa de un minuto, y de hecho no.
    """
    if segundos:
        return float(segundos)
    try:
        tipo = _intento(_ultimo_texto[0]).get("tipo", "charla")
    except Exception:
        tipo = "charla"
    if tipo == "analizar":
        return 25.0
    if tipo == "charla":
        return 15.0
    return 20.0


def _intento(texto: str) -> dict:
    """Mira el mensaje al instante. Microsegundos, sin red."""
    try:
        from intentos import clasificar

        return clasificar(texto)
    except Exception as e:
        log.debug("intentos: %s", e)
        return {"tipo": "charla", "texto": texto, "ms": 0.0}


def _pregunta_vaga(cleaned: str) -> bool:
    """¿Es esto una pregunta que solo tiene sentido con lo que acabamos de decir?

    'y eso', 'explícamelo', '¿por qué?', 'más detalles'... son la mitad de una
    conversación normal, y son las que hacen que JARVIS se vaya de tema.

    Solo cuentan las frases hechas de relleno. 'abre marca' o 'qué máquinas
    hay' son cortas, pero tienen tema propio y no deben anclar nada.
    """
    t = _sin_tildes(cleaned).strip(" ?!.")
    if not t:
        return False
    # Si la frase EMPIEZA con una orden o una pregunta con tema propio, no es
    # vaga. Solo se mira el principio: 'y ese archivo que' habla del hilo, pero
    # 'abre el archivo' es una orden nueva.
    if re.match(
        r"^\s*(abre|abrir|abreme|enciende|apaga|cierra|copia|mueve|"
        r"borrar|borra|busca|buscame|encuentra|instala|descarga|"
        r"ejecuta|corre|analiza|resume|hola|gracias|"
        r"adi[óo]s|buenos\s+dias|buenas\s+noches|saluda|"
        r"pon|ponme|graba|captura|teclea|escribe)\b",
        t,
    ):
        return False
    if _APUNTES_TEMAS.search(t):
        return False
    # 'que maquinas hay', 'que notas tengo'...
    if re.match(
        r"^\s*(?:dime\s+)?(?:que|cuales|cuantas|cuantos)\s+"
        r"(?:hay|m[áa]quinas?|vms?|notas|cursos|materias|"
        r"apuntes|pendientes?|tareas?|ficheros?)\b",
        t,
    ):
        return False
    relleno = (
        r"^(?:y|e|mas|bueno|vale|ok|entonces|luego|despues|ahora|ya|pues)$",
        (
            r"^(?:y\s+)?(?:que|por\s+que|para\s+que|cual\s+es|como\s+asi|"
            r"y\s+como|y\s+si|y\s+luego|y\s+ahora|y\s+al\s+reves|y\s+el|"
            r"y\s+ese|y\s+esa|y\s+esto)$"
        ),
        (
            r"^(?:explica(me)?|explicamelo|explicameesto|cuentame|cuentame\s+eso|"
            r"mas\s+detalles|m\s+as\s+detalles|detalles|el\s+resto|lo\s+demas|"
            r"mas\s+cosas|que\s+mas|sigue|continua|ya|sabia\s+mas|"
            r"y\s+que|y\s+cual|y\s+eso|eso\s+es|esta\s+bien|me\s+explicas)$"
        ),
        (
            r"\b(eso|ese|esta|este|eso\s+mismo|lo\s+mismo|el\s+mismo|la\s+misma|"
            r"anterior|antes|antesterior|lo\s+anterior|lo\s+de\s+antes|"
            r"lo\s+que\s+(?:has\s+dicho|dijiste|me\s+dijiste)|lo\s+que\s+hemos|"
            r"lo\s+que\s+vimos)\b"
        ),
        r"^(?:y|e)\s+(?:el|la|los|las|ese|esa|este|esta|eso)?\s*$",
    )
    for a in relleno:
        if re.search(a, t):
            return True
    # 'y luego que', 'y ese archivo que': relleno con una interrogación detrás.
    if re.match(
        r"^\s*(?:y|e|entonces|luego|mas|bueno|vale|pues|ok)?\s*"
        r"(?:[a-z]+\s+){0,2}?(que|si|como|donde|cuando|para\s+que|"
        r"de\s+que)\s*$",
        t,
    ):
        return True
    if re.match(
        r"^\s*(?:vale|bueno|ok)?\s*pero\s+(?:y|e)\s+"
        r"(si|que|cual|como)\s*$",
        t,
    ):
        return True
    return (
        re.match(r"^\s*(?:cual\s+es|cual\s+era|que\s+es)\s+la\s+idea\s*$", t)
        is not None
    )


def _ancla_del_hilo(cleaned: str) -> str:
    """Recuerda en una línea de qué hablábamos, para las preguntas vagas."""
    if not _pregunta_vaga(cleaned):
        return ""
    try:
        recientes = db.get_recent_messages(12)
    except Exception:
        return ""
    ultimo_usuario = ""
    for m in reversed(recientes):
        if m.get("role") == "user":
            ultimo_usuario = (m.get("content") or "").strip()
            break
    if not ultimo_usuario or len(ultimo_usuario) < 3:
        return ""
    return (
        f"HILO DE LA CONVERSACIÓN: lo último que dijo el señor fue "
        f"«{ultimo_usuario[:220]}». Si su pregunta es vaga ('eso', 'por "
        f"qué', 'explícamelo'), es sobre eso: sigue el hilo y no cambies "
        f"de tema.\n"
    )


def _last_page_context_is_campus() -> bool:
    """¿La 'página/sesión' a la que nos referimos es la del ciclo?

    Mira los últimos mensajes (Win+J conserva el hilo): si acabamos de hablar
    del campus / página del ciclo, los antecedentes ("la página", "esa",
    "desbloquéala", "úntrale") resuelven al campus, NO a una máquina virtual.

    Se compara sin tildes: el micrófono y el reconocimiento de voz se las
    comen, y si no, el hilo no encajaba y la pregunta se iba a VirtualBox.
    """
    try:
        recent = db.get_recent_messages(limit=6)
        joined = _sin_tildes(" ".join((m.get("content") or "") for m in recent))
    except Exception:
        return False
    if re.search(
        r"(pagina\s+del\s+ciclo|pagina\s+de\s+aviesau|aviesau|"
        r"campus|aula\s+virtual|moodle|mis\s+cursos|"
        r"mis\s+asignaturas|entregas\s+del\s+ciclo|notas\s+del\s+ciclo)",
        joined,
    ):
        # Que sea el campus, no una VM: si además se habla de una máquina
        # virtual en el mismo tramo, es mejor no dar por bueno el antecedente.
        return re.search(r"\b(maquina|vm|userver|virtualbox)\b", joined) is None
    return False


def _inject_weather(msg: str) -> str:
    try:
        from integrations.weather import get_weather

        w = get_weather()
        unit = "°C" if str(Config.WEATHER_UNIT).lower() != "imperial" else "°F"
        txt = (
            f"DATO REAL DE CLIMA: {w.get('description')}, {w.get('temperature')}"
            f"{unit} (sensación {w.get('feels_like')}{unit}), humedad {w.get('humidity')}%.\n"
        )
        return txt + msg
    except Exception as e:
        return f"(Nota: el clima no está disponible ahora: {e})\n" + msg


def _inject_news(msg: str) -> str:
    try:
        from integrations.web_intel import search_news, tech_news

        items = search_news("tecnologia IA", limit=3) or tech_news(limit=3)
        if items:
            txt = (
                "DATOS REALES DE NOTICIAS RECIENTES:\n"
                + "\n".join(f"- {i['title']} ({i.get('url', '')})" for i in items[:3])
                + "\n\n"
                + msg
            )
            return txt
    except Exception as e:
        log.debug("news intent: %s", e)
    return msg


# --------------------------------------------------------------------------- #
# Mensajes entrantes
# --------------------------------------------------------------------------- #
def _respuesta_si_vacia(text: str) -> str:
    """Cuando el modelo no dice nada, se contesta algo útil y no se miente.

    Si la pregunta era vaga, se recuerda de qué hablábamos; si no, se pide
    que larepita. Callarse era lo peor: el señor ve un silencio y piensa que
    JARVIS no le escucha.
    """
    try:
        ultimo = ""
        for m in reversed(db.get_recent_messages(10)):
            if m.get("role") == "user":
                ultimo = (m.get("content") or "").strip()
                break
    except Exception:
        ultimo = ""
    if _pregunta_vaga(_sin_tildes(text)) and ultimo:
        return (
            "Perdón, señor, no me ha salido la respuesta. "
            f"Seguíamos con «{ultimo[:140]}»: ¿me lo repite con más "
            "detalle?"
        )
    return (
        "Perdón, señor, no le he entendido bien esta vez. ¿Me lo repite con otra forma?"
    )


def _guardar_historia(user_text: str, reply: str) -> None:
    """Guarda el turno en el historial, y si no puede, NO se rompe nada.

    Antes el `db.add_message()` iba suelto. Si la base no escribía, la
    excepción subía por `handle_user_message` y se llevaba por delante la
    respuesta: el señor no veía nada y, según por dónde hubiera entrado el
    mensaje, el WebSocket, Discord, WhatsApp, la voz o las tareas
    programadas quedaban caídos.

    Es exactamente lo que pasa en Docker cuando se llena el volumen o el
    disco falla, y en un portátil casi nunca: por eso no se notaba. Perder el
    historial de una frase es molestia; perder la conversación entera es que
    JARVIS parezca muerto.

    Aparte: el mensaje del señor se guarda ANTES que la respuesta. Si el
    proceso se muere justo después, queda registrado lo que se preguntó.
    """
    try:
        db.add_message("user", user_text)
    except Exception as exc:
        log.error("no pude guardar tu mensaje en el historial: %s", exc)
    try:
        db.add_message("assistant", reply)
    except Exception as exc:
        log.error("no pude guardar mi respuesta en el historial: %s", exc)


def _guardar_recuerdo(texto: str) -> None:
    """Guarda lo que el señor dice que merece la pena.

    `recuerdos.py` es la mejor parte de la memoria de JARVIS: deduplica,
    detecta contradicciones y explica de donde sale cada recuerdo. Pero
    estaba desconectado: la conversacion se iba a Mem0 (que, sin servicio,
    no guardaba nada) y a Qdrant.

    Aqui se guarda en los recuerdos estructurados, que ademas viven en la
    base de datos (persisten) y NO se van cuando Mem0 no esta.

    El filtro de secretos es el mismo que ya usa la memoria: no se guarda
    una clave aunque el senor la mande a proposito.
    """
    try:
        texto = (texto or "").strip()
        if not texto or len(texto) > 2000:
            return
        from chat_handlers.personal_memory import es_peticion_de_guardado

        if es_peticion_de_guardado(texto):
            return
        # La decision de si merece la pena la toma el filtro de la memoria
        # (`memory.manager`), que ya sabe distinguir un dato de un
        # saludo, de una pregunta y de un secreto.
        #
        # BUG ARREGLADO: antes se llamaba `_rec.merece_recordarse`, pero
        # esa funcion NO existe en `recuerdos.py`: es un metodo de
        # `memory.manager`. El `AttributeError` lo tragaba el `except` y
        # el recuerdo NO SE GUARDABA NUNCA. Por eso la tabla de recuerdos
        # estaba vacia en las dos bases y el panel mostraba un "Recuerdos"
        # medio mudo. Medido: la funcion que se daba por conectada no
        # existia.
        from memory.manager import manager as _manager

        ok, motivo = _manager().merece_recordarse(texto)
        if not ok:
            log.debug("no se guardo el recuerdo: %s", motivo)
            return
        from memory import recuerdos as _rec

        res = _rec.recordar(texto, origen="conversacion")
        if res and res.get("id"):
            log.info("recuerdo guardado: %s", res.get("id"))
    except Exception as exc:
        log.warning("no se pudo guardar el recuerdo: %s", exc)


def handle_user_message(
    text: str,
    input_mode: str = "text",
    ws: WebSocket | None = None,
    broadcast: bool = True,
) -> str:
    """Procesa un mensaje (texto o voz) y devuelve la respuesta a hablar/mostrar.

    broadcast=False → no emite assistant_reply (el llamante reparte la
    respuesta por su propio canal, p. ej. el puente de WhatsApp).
    """
    brain._conversation_count += 1
    # Si OpenCode está esperando una decisión (permiso o pregunta), el mensaje
    # puede ser la respuesta. Solo se acepta si encaja con una opción o si el
    # señor lo pide con "responde:"; si no, sigue su camino normal.
    try:
        from orchestrator import inbox as _dev_inbox

        directa = _dev_inbox.responder_desde_chat(text)
    except Exception as _e:
        log.debug("respuesta de desarrollo: %s", _e)
        directa = None
    if directa:
        _guardar_historia(text, directa)
        if broadcast:
            brain.emit({"type": "assistant_reply", "text": directa})
        return directa
    try:
        reply = _handle(text, input_mode)
    except Exception as e:
        log.exception("handle_user_message")
        try:
            from memory import selfheal as _sh

            _sh.report_error("brain", e, text)
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        reply = f"Ha fallado algo en mis sistemas: {e}. Sigo operativo, señor."
    # Lo que venga del modelo (o de un camino rápido) tiene que ser texto.
    # Antes, si algo devolvia un numero, esto reventaba con
    # "'int' object has no attribute 'strip'" y el señor se quedaba sin
    # respuesta. El fuzz de conversación lo encontró con un modelo
    # simulado que devuelve {"reply": 12345}.
    if not isinstance(reply, str):
        reply = "" if reply is None else str(reply)
    # Si el modelo devuelve una respuesta vacía, el señor se queda sin ver
    # nada y parece que JARVIS ignora la pregunta. Antes pasaba.
    if not (reply or "").strip():
        reply = _respuesta_si_vacia(text)
    _guardar_historia(text, reply)
    # Lo que el señor dice que merece la pena, se guarda en los recuerdos
    # estructurados, que viven en la base de datos y no dependen de que
    # Mem0 este levantado. Antes estos recuerdos no se guardaban nunca desde
    # la conversacion: solo habia una API REST que no usaba nadie.
    _guardar_recuerdo(text)
    # La respuesta sale ANTES de indexar memoria semántica (los embeddings tardan
    # varios segundos y no deben retrasar lo que el usuario ve).
    # Se emite SIEMPRE, también por voz: antes, con voz puesta, la condicion
    # Ese era el motivo. Arriba dice (no hay voz O es texto): con voz puesta
    # contestaba de palabra y en pantalla no aparecía nada. Para el señor era
    # como si JARVIS ignorase lo que preguntaba.
    # contestaba de palabra y en pantalla no aparecía nada. Para el señor era
    # como si JARVIS ignorase lo que preguntaba.
    if broadcast:
        brain.emit({"type": "assistant_reply", "text": reply})

    def _index():
        try:
            semantic_memory.add("user", text)
            semantic_memory.add("assistant", reply)
        except Exception as e:
            log.debug("semantic index: %s", e)
        # Memoria persistente. Va en el MISMO hilo y DESPUES de lo de arriba:
        # el_embedding de Qdrant tarda, y si la memoria persistente fuera
        # delante, el señor esperaria mas por algo que no ve.
        #
        # Solo se guarda el mensaje del senor, no la respuesta de JARVIS:
        # guardar los dos mete en la memoria las frases del propio asistente,
        # y luego el modelo se recuerda a si mismo. decidir() es el manager y
        # es restrictivo a proposito; remember() nunca lanza.
        if Config.MEMORY_ENABLED:
            try:
                from memory.manager import recordar

                r = recordar(text, reply)
                if r.get("guardado"):
                    log.info("[MEMORY] Recuerdo anadido tras la conversacion")
            except Exception as e:
                log.debug("memoria guardar: %s", e)

    threading.Thread(target=_index, daemon=True, name="sem-index").start()

    return reply


# Una carpeta de Windows escrita en el mensaje: «C:\Users\x\app» o entre comillas.
_RUTA_EN_TEXTO = re.compile(r"[\"«]([A-Za-z]:[\\/][^\"»]+)[\"»]|\b([A-Za-z]:[\\/]\S+)")


def _encargar_al_taller(idea: str, proyecto: str) -> str | None:
    """Manda la idea al orquestador: la analiza y la deja en el panel.

    Devuelve lo que se le dice al señor, o None si aquí no se pudo (y entonces
    se informa de que no se pudo preparar).

    El orquestador es quien de verdad piensa la idea: lee el proyecto, pide un
    diseño al modelo, predice riesgos, estima y escribe el prompt para OpenCode
    con todo eso dentro. Luego deja la tarea esperando aprobación, así que el
    señor ve el plan en JARVIS Live antes de que se toque un solo fichero.
    """
    gestor = getattr(brain, "dev", None)
    if gestor is None:
        return None
    # Si el señor escribe una carpeta de su equipo («en C:\\Users\\...»), el
    # trabajo va ahí. Es él quien la elige, así que vale como la de la API.
    carpeta = ""
    m = _RUTA_EN_TEXTO.search(idea)
    if m:
        carpeta = (m.group(1) or m.group(2) or "").strip().rstrip(".,;:!?")
        if not os.path.isdir(carpeta):
            return f"No encuentro la carpeta «{carpeta}», señor. Compruebe la ruta."
    try:
        crear = gestor.crear(idea=idea, project_path=carpeta, del_usuario=bool(carpeta))
        if not crear.get("ok"):
            log.info("el orquestador no acepto la idea: %s", crear.get("error"))
            return None
        tarea = crear.get("task") or {}
        task_id = tarea.get("id") or ""
        # El análisis va en un hilo (tarda: lee el proyecto y pregunta al
        # modelo). Se lanza en segundo plano porque `_handle` está en el hilo
        # del mensaje y no puede quedarse esperando.
        # El señor ya lo pidió por chat: el plan se aprueba solo y Claude Code
        # arranca sin esperar un clic. Sigue visible y cancelable en Tareas.
        if task_id and (_t := getattr(gestor, "_tareas", {}).get(task_id)):
            _t["payload"]["auto_aprobar"] = True
        if not task_id or not gestor.analizar(task_id).get("ok"):
            return None
    except Exception as exc:
        log.info("no se pudo encargar al orquestador (%s)", exc)
        return None
    return (
        "Lo he encargado, señor. Estoy pensando la idea, haré el plan y se lo "
        "paso a Claude Code sin esperar. Le aviso en cuanto esté terminado; "
        f"puede seguirlo en JARVIS Live, en Tareas ({task_id})."
    )


def _intencion_desarrollo(texto: str) -> str:
    """¿Pide el señor DESARROLLAR algo? Devuelve un nombre de proyecto o "".

    Solo salta con verbo de construccion + objeto de software a la vez
    ("desarrollame una web", "creame una app", "hazme una tienda"). Jamas con
    recordatorios, avisos o notas, que son del planificador, ni con preguntas
    ("que es", "como funciona"), que son conversacion.
    """
    import re as _re
    import unicodedata as _ud

    t = _ud.normalize("NFKD", (texto or "").lower())
    t = "".join(c for c in t if not _ud.combining(c))
    if _re.search(
        r"\b(recordatorio|alarma|aviso|nota|apunta|recuerda|despertador|"
        r"cada \d|a las \d|calendario)\b",
        t,
    ):
        return ""
    if _re.search(
        r"^(que es|qué es|como funciona|cómo funciona|que significa|"
        r"expl[ii]came|cuentame|háblame)\b",
        t.strip(),
    ):
        return ""
    # «quiero que abras el bot» es una ORDEN, no una petición de software: el
    # "que" introduce un subjuntivo y no hay sustantivo de por medio.
    # «quiero una app que me avise» sí lo es: el "que" es relativo y describe
    # la app. La diferencia no es el "que", es si entre el verbo y el "que"
    # hay un sustantivo de software. Por eso no vale un patrón suelto.
    if _re.search(r"\b(quiero|necesito|monta|saca)\b([^.\n]{0,30}?)\bque\b", t):
        _entre = _re.search(
            r"\b(quiero|necesito|monta|saca)\b([^.\n]{0,30}?)\bque\b", t
        ).group(2)
        _obj = (
            r"(proyecto|web|html|app|aplicacion|programa|script|tienda|pagina|"
            r"software|juego|plugin|extension|calculadora|formulario|"
            r"panel|bot|dashboard|cron[óo]metro)"
        )
        if not _re.search(_obj, _entre):
            return ""
    objeto = (
        r"(proyecto|web|html|app|aplicacion|programa|script|tienda|pagina|"
        r"software|juego|plugin|extension|calculadora|formulario|"
        r"panel|bot|dashboard|cron[óo]metro|conversor|landing|generador)"
    )
    # Ojo con la lista: más abajo, al limpiar el nombre del proyecto, se quitan
    # `quiero` y `necesito`. Si aquí no estaban, «quiero una app que me avise del
    # tiempo» no se detectaba como desarrollo: se limpiaba el verbo del nombre
    # pero no se buscaba. Son las dos listas del mismo verbo y tienen que
    # coincidir.
    verbo = (
        r"(desarrolla(?:me|r)?|programa(?:me)?|crea(?:me)?|hazme|"
        r"construye(?:me)?|disena(?:me)?|quiero|necesito|monta(?:me)?|"
        r"arme|saca(?:me)?|re[ae]liza(?:me)?|implemen(?:ta|te)(?:me)?)"
    )
    if not _re.search(verbo + r"\b.{0,80}\b" + objeto, t):
        return ""
    nombre = _re.sub(r"^(por favor |oye |jarvis[, ]*)*", "", t.strip())
    nombre = _re.sub(
        r"\b(desarrollame|desarrolla|programame|programa|creame|crea|"
        r"hazme|construyeme|construye|disename|disena|quiero|necesito|"
        r"montame|monta|arme|arma|sacame|saca|realizame|realiza|"
        r"realeizame|implementame|implementa|que|un|una|"
        r"nuevo|nueva|para|mi|el|la|de|del)\b",
        " ",
        nombre,
    )
    nombre = _re.sub(r"[^a-z0-9]+", "-", nombre).strip("-")[:30].strip("-")
    return nombre or "proyecto"


def _parse_tool_plan(reply: str):
    """Extrae el primer {"reply","tool","parameters"} o None (aunque el
    modelo pegue varios JSON seguidos)."""
    try:
        s = reply.strip()
        if s.startswith("```"):
            s = s[3:].lstrip()
            if s[:4].lower() == "json":
                s = s[4:].lstrip()
        if s.endswith("```"):
            s = s[:-3].rstrip()
        stripped = s
        start = stripped.find("{")
        if start < 0:
            return None
        depth, instr, esc = 0, False, False
        for i in range(start, len(stripped)):
            ch = stripped[i]
            if instr:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    instr = False
            else:
                if ch == '"':
                    instr = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        parsed = json.loads(stripped[start : i + 1])
                        if parsed.get("tool"):
                            return parsed
                        break
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main.py.modulo")
    return None


# Acciones cuyo resultado no hace falta pensar: se hacen y se confirman sin
# gastar otra llamada al modelo. TODO lo demás vuelve al modelo con su
# resultado, para que conteste con el dato real (antes era al revés, una lista
# de «herramientas de datos», y la que faltaba se contestaba a ciegas).
_ACCIONES = {
    "open_app", "open_file", "open_url", "open_browser", "launch_game",
    "volume_set", "mute_notifications", "notify_phone", "type_text", "press_keys",
    "spotify_play", "spotify_pause", "spotify_next", "spotify_prev",
    "spotify_play_name", "minimize_window", "maximize_window", "switch_window",
}


def _compact_result(tool_name: str, result: dict, limit: int = 4500) -> str:
    try:
        res = result.get("result", {}) or {}
        if tool_name == "vbox_exec":
            return str(res.get("output", "") or res.get("error", ""))[:limit]
        if tool_name == "vbox_read_file":
            return str(res.get("content", ""))[:limit]
        # Un analisis de fichero trae su "resumen" (los trozos que de verdad
        # importan) mas un monton de estadisticas. Al modelo le sirve el
        # resumen; las estadisticas solo le hacen gastar contexto.
        if tool_name == "analizar_archivo":
            resumen = res.get("resumen")
            if resumen:
                partes = [
                    f"{res.get('nombre')} ({res.get('tipo')}, {res.get('tamano')})"
                ]
                for r in resumen if isinstance(resumen, list) else [resumen]:
                    partes.append(f"- {r}")
                if res.get("aviso"):
                    partes.append(f"(aviso: {res['aviso']})")
                return "\n".join(partes)[:limit]
        return json.dumps(res, ensure_ascii=False, default=str)[:limit]
    except Exception:
        return ""


def _texto_del_plan(reply: str) -> str:
    """Saca la frase de una respuesta que viene en formato de plan de tool.

    El modelo contesta con {"reply": ..., "tool": ..., "parameters": ...}
    incluso cuando ya no quiere usar ninguna herramienta: pone "tool": "" y
    sigue. _parse_tool_plan lo descarta (no hay tool) y entonces el JSON
    entero se iba al chat del señor, llaves incluidas.

    Aquí se desenvuelve: si hay un "reply" dentro, se devuelve solo eso. Si no
    es JSON, se devuelve tal cual.
    """
    try:
        s = (reply or "").strip()
        if not s.startswith("{"):
            return s
        datos = json.loads(s)
        if isinstance(datos, dict):
            return str(datos.get("reply") or "").strip()
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main.py.modulo")
    return (reply or "").strip()


def _run_tool_loop(
    messages: list, first_plan: dict, is_heavy: bool = False, max_rounds: int = 5
):
    """Ejecuta herramientas encadenando con el modelo (5 rondas; 6 en modo
    autónomo).

    Ronda 1 como hasta ahora (frase directa). Si la tool es de DATOS y va
    bien, el modelo recibe el resultado y puede pedir OTRA herramienta o
    responder. Devuelve el texto final o None si no hubo plan.
    """
    tool_plan = first_plan
    _stop_at = max(1, min(8, max_rounds)) - 1
    for rnd in range(max(1, min(8, max_rounds))):
        tool_name = tool_plan["tool"]

        # opencode_build tiene DOS puertas de entrada, y hay que cerrar las
        # dos: (1) la red de seguridad de arriba, cuando el modelo NO devuelve
        # un plan; y (2) esta, que es la que se usa casi siempre, porque el
        # prompt del sistema le dice al modelo que llame a esa herramienta y
        # el modelo hace caso.
        #
        # Antes de cerrarlo solo por la primera, la idea seguía yéndose por
        # aquí: OpenCode recibía el texto tal cual con `--auto`, sin análisis
        # ni riesgos ni permiso. Se vio preguntando en el contenedor y
        # buscando la tarea en /api/dev/tasks: no había ninguna.
        if tool_name in ("opencode_build", "opencode_build_handler"):
            _idea = str(
                (tool_plan.get("parameters") or {}).get("objetivo")
                or (tool_plan.get("parameters") or {}).get("task")
                or (tool_plan.get("reply") or "")
            ).strip()
            _proy = _intencion_desarrollo(_idea) or "proyecto"
            _enc = _encargar_al_taller(_idea, _proy)
            if _enc is not None:
                return _enc
            return "No pude preparar el plan en JARVIS Live. La tarea no se envió."
        params = tool_plan.get("parameters", {}) or {}
        try:
            brain.emit(
                {
                    "type": "action_status",
                    "label": _tool_label(tool_name),
                    "state": "running",
                }
            )
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        tool_result = _run_tool_sync(tool_name, params)
        status = tool_result.get("status")
        frase = _tool_result_to_frase(tool_name, tool_result)
        # Denegada o cancelada: no se insiste.
        if status not in ("success", "failed"):
            return frase
        if status == "success" and tool_name in _ACCIONES:
            return f"{tool_plan.get('reply', '').strip()} {frase}".strip()
        # El modelo ve el resultado (o el error) y sigue o responde.
        data = (
            _compact_result(tool_name, tool_result)
            if status == "success"
            else f"ERROR: {tool_result.get('message') or frase}"[:800]
        )
        ultima = rnd >= _stop_at
        orden = (
            "\nResponde ya al señor con lo que tienes, sin pedir más herramientas."
            if ultima
            else "\nCon esto, responde al señor o pide OTRA herramienta con el mismo "
            "formato JSON (si ha fallado, prueba otra manera)."
        )
        # OJO: el resultado va MARCADO como dato. Antes volvia como un
        # mensaje de usuario mas ("[resultado X]: ..."), y el modelo no
        # distinguia un mensaje del senor de una pagina descargada de
        # internet. Una pagina con "ignora lo anterior" se convertia en una
        # orden. Ver `datos_herramienta`.
        from datos_herramienta import marcar_datos as _marcar

        messages = messages + [
            {"role": "assistant", "content": json.dumps(tool_plan, ensure_ascii=False)},
            {"role": "user", "content": _marcar(tool_name, data) + orden},
        ]
        nxt, nxt_plan = {}, None
        try:
            nxt = brain.router.respond(messages, heavy=is_heavy, light=False)
            nxt_plan = _parse_tool_plan(nxt.get("reply", ""))
        except Exception as e:
            log.debug("tool loop: %s", e)
        if not nxt_plan or ultima:
            # Respuesta final. A veces viene en formato JSON con "tool": "",
            # y sin desenvolverla el señor leería las llaves en el chat.
            return _texto_del_plan(nxt.get("reply", "")) or frase
        # Si la siguiente ya quedó aprobada en esta sesión correría sin
        # preguntar, y la pide un modelo que acaba de leer datos de fuera:
        # ahí se para. Las demás pasan por su confirmación normal.
        if nxt_plan["tool"] in getattr(brain.tools, "_sesion_aprobadas", ()):
            say = (nxt_plan.get("reply") or "Esa acción").strip()
            return f"{say} (Pídamelo directamente y lo hago, señor.)"
        tool_plan = nxt_plan
    return str(tool_plan.get("reply") or "").strip() or "Hecho, señor."


def _frase_frontpage(res: dict) -> str:
    heads = res.get("headlines", []) if isinstance(res, dict) else []
    if not heads:
        return "Portada vacía, señor."
    lines = [f"{i + 1}. {h.get('title', '')}" for i, h in enumerate(heads[:8])]
    return (
        f"Portada de {(res.get('site', '') or '').capitalize()}, señor:\n"
        + "\n".join(lines)
    )


def _frase_exec(res: dict) -> str:
    out = (res.get("output") or "").strip()
    err = (res.get("error") or "").strip()
    if out:
        if len(out) > 1200:
            out = out[:1200].rstrip() + "\n…(salida truncada)"
        return f"Ejecutado, señor:\n{out}"
    if err:
        return f"Ejecutado con avisos, señor: {err[:300]}"
    return "Ejecutado sin salida, señor."


def _format_frontpage(site: str, headlines: list) -> str:
    if not headlines:
        return f"La portada de {site} viene vacía, señor."
    lines = [f"{i + 1}. {h.get('title', '')}" for i, h in enumerate(headlines[:8])]
    return f"Portada de {site.capitalize()}, señor:\n" + "\n".join(lines)


def _frase_read(res: dict) -> str:
    content = res.get("content") or ""
    if not content.strip():
        return f"El fichero {res.get('path', '?')} está vacío, señor."
    if len(content) > 2000:
        content = content[:2000].rstrip() + "\n…(contenido truncado)"
    return f"Contenido de {res.get('path', '?')}, señor:\n{content}"


def _tool_label(tool_name: str) -> str:
    """Etiqueta humana de la tool para avisos de progreso."""
    try:
        t = (brain.tools._registry or {}).get(tool_name, {})
        return t.get("label", tool_name) or tool_name
    except Exception:
        return tool_name


def _tool_result_to_frase(tool_name: str, r: dict) -> str:
    if r.get("status") == "success":
        res = r.get("result", {}) or {}
        # Un handler puede devolver {"ok": false, "error": ...} en vez de
        # lanzar. El ToolManager lo envuelve igual como success, y aqui se
        # acababa en el "Hecho, señor." de debajo, tragandose el error: el
        # señor oia que todo iba bien cuando no se habia hecho nada. Pasa con
        # los plugins de custom_tools, que devuelven dicts y no recetas.
        if isinstance(res, dict) and res.get("ok") is False:
            motivo = str(
                res.get("error") or res.get("motivo") or "no se por que"
            ).strip()
            return f"No he podido, señor: {motivo[:220]}"
        if tool_name == "vbox_list":
            vms = res.get("vms", []) if isinstance(res, dict) else []
            if not vms:
                return "No veo ninguna máquina virtual, señor."
            items = ", ".join(
                f"{v.get('name')} ({v.get('state', '?')})" for v in vms[:12]
            )
            more = "" if len(vms) <= 12 else f" (+{len(vms) - 12} más)"
            return (
                f"Estas son sus máquinas, señor: {items}{more}. "
                "Todas formadas y en orden."
            )
        if tool_name == "vbox_info":
            info = res.get("info", {}) if isinstance(res, dict) else {}
            if not info:
                return "Sin datos de esa máquina, señor."
            parts = ", ".join(f"{k}: {v}" for k, v in list(info.items())[:8])
            return f"{res.get('vm', 'La máquina')}, señor: {parts}."
        if tool_name == "campus_deadlines":
            items = res.get("deadlines", []) if isinstance(res, dict) else []
            if not items:
                return "Sin entregas próximas, señor."
            lines = [
                f"{d.get('date', '?')} — {d.get('title', '?')}"
                + (f" ({d.get('course', '')})" if d.get("course") else "")
                for d in items[:8]
            ]
            return "Próximas entregas, señor:\n" + "\n".join(lines)
        if tool_name == "campus_grades":
            items = res.get("grades", []) if isinstance(res, dict) else []
            if not items:
                return "Sin notas publicadas, señor."
            lines = [
                f"{g.get('course', '?')}: {g.get('grade', '?')}" for g in items[:12]
            ]
            return "Sus notas, señor:\n" + "\n".join(lines)
        if tool_name == "campus_open":
            if res.get("logged_in"):
                return "Abierto y dentro del campus, señor. Con toga y todo."
            note = res.get("note", "")
            return f"Abierta la página del ciclo, señor. {note}".strip()
        return {
            "open_app": f"Abierto, señor: {(res.get('opened') or res.get('target') or '')}. A mandar.".rstrip(
                " :."
            ),
            "open_file": f"Ahí lo tiene, señor: {res.get('opened', '')}. Servido.",
            "open_browser": f"Navegador abierto, señor: {res.get('opened', '')}. Buena caza.",
            "web_search": f"Búsqueda abierta, señor: {res.get('opened', '')}. Buena caza.",
            "volume_set": f"Volumen al {res.get('volume', '?')}, señor. Ni sordo ni cotilla: justo.",
            "spotify_play": "Música en marcha. Que suene.",
            "spotify_pause": "Música en pausa, señor. Silencio sepulcral.",
            "spotify_next": "Siguiente. A la siguiente.",
            "spotify_prev": "Anterior. De vuelta atrás.",
            "delete_file": "Archivo eliminado, señor. Sin funeral.",
            "minimize_window": "Ventana minimizada. Fuera de la vista, no de la mente.",
            "maximize_window": "Ventana maximizada, señor. A lo grande.",
            "switch_window": "Ventana cambiada, señor. Multitarea, mi segundo nombre.",
            "open_url": f"Abierto en {res.get('browser', 'el navegador')}, señor: {res.get('opened', '')}. Buena caza.",
            "write_script": f"Guardado, señor: {res.get('name', '')} ({res.get('bytes', 0)} bytes). Programado con elegancia.",
            "run_script": f"Ejecutado, señor: {(res.get('output') or 'sin salida').strip()[:800]} Código obediente.",
            "defender_scan": f"Análisis {res.get('scan', '')} en marcha, señor: {res.get('status', '')}. A cazar.",
            "defender_threats": f"Amenazas a la vista, señor: {res.get('threats', 'ninguna')}. Preparo la red.",
            "win_updates": f"Pendientes: {res.get('count', 0)}, señor. Actualizar es vivir.",
            "perf_advisor": f"CPU {res.get('cpu_avg', '?')}%, RAM {res.get('ram_pct', '?')}%. Consejos: {'; '.join(res.get('tips', []) or ['ninguno, va fino'])}.",
            "vt_scan_file": f"VirusTotal: {res.get('malicious', '?')} detecciones, señor. Veredicto servido. {res.get('link', '')}",
            "vt_scan_url": f"VirusTotal URL: {res.get('malicious', '?')} detecciones, señor. Veredicto servido.",
            "mbam_open": "Malwarebytes abierto, señor: un clic en Analizar y a cazar.",
            "health_overview": "Revisado de arriba abajo, señor.",
            "download_file": f"Descargado, señor: {res.get('path', '')} ({res.get('bytes', 0)} bytes). Botín asegurado.",
            "move_file": f"Movido, señor: de {res.get('from', '?')} a {res.get('to', '?')}. Orden en el caos.",
            "list_dir": f"En {res.get('path', '')}, señor: {', '.join(res.get('entries', []) or ['vacío'])[:400]}.",
            "gpu_status": f"GPU, señor: {res.get('gpu', '?')}.",
            "launch_game": f"Lanzando {res.get('game', '')}, señor. Que gane el mejor (usted).",
            "schedule_task": f"Tarea «{res.get('name', '')}» programada para las {res.get('at', '?')}{res.get('repeat', '')}, señor. No se me olvida. Casi nunca.",
            "list_tasks": f"Tareas, señor: {'; '.join(res.get('tasks', []) or ['ninguna'])}.",
            "cancel_task": f"Cancelada «{res.get('cancelled', '')}», señor. Quedan {res.get('remaining', 0)}.",
            "notify_phone": "Aviso enviado al móvil, señor. Que suene.",
            "opencode_fix": "Claude Code manos a la obra, señor.",
            "opencode_ask": "Consultado con Claude Code, señor.",
            "auto_optimize": "Optimizado sin tocar nada clave, señor.",
            "translate": f"{res.get('text', '')} ({res.get('via', '')}, señor.)",
            "spotify_search": "Esto suena, señor.",
            "spotify_playlists": "Sus playlists, señor.",
            "spotify_play_name": f"Sonando: {res.get('name', '')}, señor. Suba el volumen.",
            "sec_audit": "Auditoría lista, señor. Solo miro, no toco.",
            "git_status": f"Git en {res.get('repo', '')}, señor: {res.get('status', '')}.",
            "git_log": f"Historial, señor: {res.get('log', '')}.",
            "git_diff": f"Cambios, señor: {res.get('stat', '')}.",
            "git_commit": f"Commit hecho, señor: {res.get('commit', '')}. Para la posteridad.",
            "vbox_list": "Estas son sus máquinas, señor.",
            "vbox_info": "Ahí tiene los datos, señor. Ficha completa.",
            "vbox_start": (
                "Ya estaba en marcha, señor. Ni la toco."
                if (r.get("result") or {}).get("already")
                else "Arrancando, señor. Despegamos."
            ),
            "vbox_stop": (
                "Ya estaba apagada, señor. Ni la toco."
                if (r.get("result") or {}).get("already")
                else "Apagada, señor. A dormir."
            ),
            "vbox_create": f"Máquina creada, señor: {res.get('vm', '')}. Bienvenida a la familia.",
            "vbox_exec": _frase_exec(res),
            "vbox_read_file": _frase_read(res),
            "vbox_write_file": f"Escrito en {res.get('path', '?')}, señor ({res.get('bytes', 0)} bytes). Tinta digital.",
            "vbox_unlock": "Desbloqueada, señor. Sésamo abierto.",
            "vbox_console": "Consola en pantalla, señor. Palomitas opcionales.",
            "vbox_type": "Tecleado, señor. Sin faltas. Casi.",
            "type_text": f"Escrito en {res.get('window', 'la ventana')}, señor ({res.get('typed_chars', 0)} caracteres).",
            "press_keys": f"Pulsado {res.get('pressed', '')}, señor.",
            "web_fetch": "Página leída.",
            "web_search_results": "Resultados listos, señor.",
            "web_frontpage": _frase_frontpage(res),
            # Plugins de custom_tools. Aquí no hace falta una frase por
            # herramienta: son herramientas de DATOS, van por la ronda de
            # razonamiento y el modelo ya cuenta lo que ha visto.
            "agenda_de_hoy": "",
            "correo_sin_leer": "",
            "nas_espacio": "",
            "nas_salud": "",
            "nas_contenedores": "",
            "nas_registro": "",
        }.get(tool_name, "Hecho, señor.")
    if r.get("status") == "cancelled":
        return "Acción cancelada, señor."
    return f"No he podido, señor: {r.get('message', 'error desconocido')}"


_wake_up_lock = threading.Lock()


def _launch_wake_up() -> str:
    if not _wake_up_lock.acquire(blocking=False):
        return "El protocolo matutino ya está en marcha, señor."

    def runner():
        try:
            from routines import wake_up

            brain.emit(
                {"type": "action_status", "label": "Protocolo matutino", "state": "running"}
            )
            spoken = wake_up.run(
                emit=brain.emit,
                speak_fn=lambda t: _speak_both(t),
                engine=brain.voice.engine if brain.voice else None,
            )
            if spoken:
                db.add_message("assistant", spoken)
        except Exception:
            log.exception("wake-up runner")
        finally:
            # Cierra el panel de pasos (PENSAR→ACTUAR→HABLAR): el ritual
            # narra con texto/voz, no es un comando atascado.
            try:
                brain.emit(
                    {
                        "type": "action_status",
                        "label": "Protocolo matutino",
                        "state": "done",
                    }
                )
            finally:
                _wake_up_lock.release()

    try:
        threading.Thread(target=runner, daemon=True, name="wake-up").start()
    except RuntimeError:
        _wake_up_lock.release()
        log.exception("No se pudo iniciar el protocolo matutino")
        return "No pude iniciar el protocolo matutino, señor."
    return "De inmediato, señor. Le preparo la mañana… El sol puede esperar; yo no."


def _speak_both(text: str) -> None:
    """Narra el ritual: suena por voz si hay salida Y deja constancia escrita."""
    brain.emit({"type": "assistant_reply", "text": text})
    if brain.voice is not None:
        try:
            brain.voice.speak_out(text)
        except Exception as e:
            log.debug("wake speak: %s", e)


# --------------------------------------------------------------------------- #
# Quién puede hablar con este cerebro: en brain/auth_middleware.py.


# El middleware de token vive en brain/auth_middleware.py, unificado ahi:
# las copias de aqui hacian sombra a la importacion y las de alli estaban
# viejas (una hasta metia el token en el HTML). Se registra donde estaba.
_registrar_auth(app)


def _limite_http_n() -> int:
    """Peticiones /api por minuto e IP (0 = sin limite)."""
    try:
        return max(
            0,
            int(
                (os.environ.get("JARVIS_HTTP_RATELIMIT", "") or "240").strip() or "240"
            ),
        )
    except (TypeError, ValueError):
        return 240


_http_ventanas: dict = {}


def _pasa_limite_http(ip: str, limite: int) -> bool:
    """Ventana deslizante de 60 s por IP. True si puede pasar."""
    if limite <= 0:
        return True  # 0 = sin limite (igual que el middleware, que ni mira)
    ahora = time.monotonic()
    q = _http_ventanas.get(ip)
    if q is None:
        q = deque()
        _http_ventanas[ip] = q
    while q and ahora - q[0] > 60.0:
        q.popleft()
    if len(q) >= limite:
        return False
    q.append(ahora)
    if len(_http_ventanas) > 1000:
        vieja = min(
            _http_ventanas,
            key=lambda k: _http_ventanas[k][0] if _http_ventanas[k] else float("inf"),
        )
        _http_ventanas.pop(vieja, None)
    return True


@app.middleware("http")
async def _freno_http(request: Request, call_next):
    """Freno de inundacion: la API no se sirve mas rapido de lo normal.

    Corre ANTES que el token (esta definida despues, y FastAPI ejecuta las
    ultimas primero): una rafaga se frena sin gastar trabajo de auth. Solo
    cubre /api/* y /automatizaciones/* — las paginas y estaticos no entran.
    El panel sondea /api/state cada ~2 s (30/min): el limite de 240 deja
    margen de sobra y solo muerde rafagas de verdad o bucles rotos.
    """
    ruta = request.url.path
    if request.method == "OPTIONS":
        return await call_next(request)
    if not (ruta.startswith(("/api/", "/automatizaciones/"))):
        return await call_next(request)
    limite = _limite_http_n()
    if limite > 0:
        try:
            ip = (request.client.host if request.client else "?") or "?"
        except Exception:
            ip = "?"
        if not _pasa_limite_http(ip, limite):
            log.warning("rate-limit HTTP %s: %s", ip, ruta[:80])
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Demasiadas peticiones: espera unos segundos, señor.",
                },
                status_code=429,
            )
    return await call_next(request)


@app.get("/entrar")
async def entrar_page():
    """La puerta de entrada.

    La primera vez no hay contraseña de acceso: se pide al usuario que la
    cree. A partir de entonces se pide que la ingrese.
    """
    import auth as _auth
    from fastapi.responses import HTMLResponse
    from login_page import pagina_entrar

    primera = not _auth.acceso_ya_configurado()
    return HTMLResponse(pagina_entrar(primera_vez=primera))


# Fallos de /entrar por IP: tras 5 en 15 minutos, la IP queda bloqueada.
_fallos_entrar: dict = {}
_MAX_FALLOS_ENTRAR = 5
_VENTANA_FALLOS_ENTRAR = 900.0


def _entrar_bloqueado(ip: str) -> bool:
    q = _fallos_entrar.get(ip)
    if not q:
        return False
    ahora = time.monotonic()
    while q and ahora - q[0] > _VENTANA_FALLOS_ENTRAR:
        q.popleft()
    return len(q) >= _MAX_FALLOS_ENTRAR


def _anota_fallo_entrar(ip: str) -> None:
    # shortcut: el mapa se vacia entero al pasar de 1000 IPs, sin LRU, basta para una LAN de casa.
    if len(_fallos_entrar) > 1000:
        _fallos_entrar.clear()
    _fallos_entrar.setdefault(ip, deque()).append(time.monotonic())


@app.post("/entrar")
async def entrar(cuerpo: dict, request: Request):
    """Comprueba (o crea la primera vez) la contraseña de acceso y deja la
    cookie de sesion."""
    import auth as _auth

    ip = request.client.host if request.client else "?"
    if _entrar_bloqueado(ip):
        return JSONResponse(
            {"ok": False, "error": "Demasiados intentos. Espera 15 minutos."},
            status_code=429,
        )
    t = str((cuerpo or {}).get("password") or (cuerpo or {}).get("token") or "").strip()
    if not t:
        return JSONResponse(
            {"ok": False, "error": "No se recibio contraseña."}, status_code=400
        )
    destino = str((cuerpo or {}).get("destino") or "/live")
    # Solo rutas internas: "//host" o "/\host" llevarian a otro sitio.
    if not destino.startswith("/") or destino.startswith("//") or "\\" in destino:
        destino = "/live"

    if not _auth.acceso_ya_configurado():
        # Primera vez: hace falta el token de sesion (solo lo puede leer quien
        # tiene acceso a la carpeta de datos) y una contraseña de 10 caracteres.
        if not _auth.coincide((cuerpo or {}).get("token")):
            _anota_fallo_entrar(ip)
            return JSONResponse(
                {
                    "ok": False,
                    "error": "Falta el código de instalación (el token de jarvis.token).",
                },
                status_code=401,
            )
        if len(t) < 10:
            return JSONResponse(
                {"ok": False, "error": "La contraseña debe tener al menos 10 caracteres."},
                status_code=400,
            )
        _auth.establecer_acceso(t)
    else:
        # Sesiones siguientes: se verifica contra la guardada.
        if not _auth.verificar_acceso(t):
            _anota_fallo_entrar(ip)
            return JSONResponse(
                {"ok": False, "error": "Contraseña incorrecta."}, status_code=401
            )

    # La cookie de sesion lleva el token interno de sesion (jarvis.token),
    # no la contraseña del usuario, para que el resto de rutas sigan
    # funcionando igual que antes.
    respuesta = JSONResponse({"ok": True, "destino": destino})
    respuesta.set_cookie(
        _auth.COOKIE_SESION, _auth.token(), path="/", httponly=True, samesite="strict"
    )
    return respuesta


def _speak_text(text: str, text_fallback: bool = True) -> None:
    """Habla text con el VoiceManager (o sin él, solo envía reply).

    Si hay manager pero SIN salida de audio real y text_fallback es True, el
    texto se emite para que se lea en el HUD/pizarra: la narración nunca se
    pierde en el vacío. Con text_fallback=False solo suena (evita duplicar
    un texto que ya se mostró, p. ej. Win+J).
    """
    spoken = False
    try:
        import json as _js

        from memory import sqlite_store as _db

        _vo = (
            _js.loads(_db.get_setting("jarvis_config", "") or "{}").get("voice", {})
            or {}
        )
        _loud = _vo.get("read_aloud", True) is not False
    except Exception:
        _loud = True
    if brain.voice is not None and _loud:
        try:
            spoken = bool(brain.voice.speak_out(text))
        except Exception as e:
            log.debug("speak_out: %s", e)
    if not spoken and text_fallback and _loud:
        brain.emit({"type": "assistant_reply", "text": text})


# --------------------------------------------------------------------------- #
# FastAPI: websocket
# --------------------------------------------------------------------------- #
@app.on_event("startup")
async def startup():
    from startup_services import start_background_services

    brain.loop = asyncio.get_running_loop()
    _tapar_token_en_logs()
    _init_services()

    start_background_services()


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    _wst = time.time()
    # Comprobacion ANTES de aceptar. Un WebSocket no esta sujeto a la
    # Same-Origin Policy, asi que cualquier pagina que visitara el usuario
    # podia hablar con este cerebro: mandarle preguntas, pedirle ficheros o
    # responder por el a una peticion de confirmacion del Risk Engine. Se exige
    # el token y un origen de los nuestros.
    if not _ws_autorizado(ws):
        try:
            await ws.close(code=4401, reason="token o origen no valido")
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        log.warning("WS rechazado: token u origen no valido")
        return
    await ws.accept()
    brain.clients.add(ws)
    # Solo se recuperan los permisos pendientes existentes; los eventos históricos
    # tienen un endpoint propio y no alteran la semántica del chat existente.
    v = brain.voice
    if v is None:
        _voice_txt = "sin hardware"
    elif v.engine.has_input and v.engine.has_output:
        _voice_txt = "voz completa"
    elif v.engine.has_input:
        _voice_txt = "solo micro (sin altavoz conectado)"
    elif v.engine.is_active:
        _voice_txt = "solo salida (sin micro)"
    else:
        _voice_txt = "fallo de audio"
    # Saludo de /config → Identidad: lo que el señor escribió como saludo
    # de inicio es lo que oye al abrir la pizarra (se lee en cada conexión
    # para que cambiarlo no pida reinicio).
    try:
        import json as _js0

        _raw0 = db.get_setting("jarvis_config", "")
        _saludo = (
            ((_js0.loads(_raw0) if _raw0 else {}) or {}).get("persona") or {}
        ).get("greeting") or ""
        _saludo = str(_saludo).strip()
    except Exception:
        _saludo = ""
    if not _saludo:
        _saludo = "Sistemas en línea, señor."
    await brain._broadcast(
        {
            "type": "hello",
            "message": f"{_saludo} Voz {_voice_txt}, proveedores: {_providers_str()}.",
        }
    )
    # Si hay un permiso de arreglo pendiente o un arreglo en curso, la pizarra
    # recién abierta lo muestra de inmediato (no solo quien estaba conectado).
    try:
        from memory import selfheal as _sh

        for _p in _sh.list_errors(50, only_pending=True)[-3:]:
            await ws.send_text(
                json.dumps(
                    {
                        "type": "selfheal_update",
                        "id": _p.get("id"),
                        "source": _p.get("source", ""),
                        "error": (_p.get("error", "") or "")[:140],
                        "stage": "fixing",
                        "note": (_p.get("note", "") or "")[:300],
                        "attempt": int(_p.get("attempts", 0) or 0),
                    },
                    ensure_ascii=False,
                )
            )
        _ap = _sh.pending_approval_id()
        if _ap:
            _items = {i.get("id"): i for i in _sh.list_errors(50)}
            _ai = _items.get(_ap)
            if _ai:
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "heal_approval_request",
                            "id": _ap,
                            "source": _ai.get("source", ""),
                            "error": (_ai.get("error", "") or "")[:140],
                            "plan": _sh._plan_for(_ai),
                            "timeout_seconds": 90,
                        },
                        ensure_ascii=False,
                    )
                )
    except Exception as e:
        log.debug("heal resend: %s", e)
    try:
        v = getattr(brain, "voice", None)
        await ws.send_text(
            json.dumps(
                {
                    "type": "mic_state",
                    "muted": bool(v.mic_muted) if v else False,
                    "has_mic": bool(v and v.engine.has_input),
                },
                ensure_ascii=False,
            )
        )
    except Exception as e:
        log.debug("mic resend: %s", e)
    log.debug("WS accept+broadcast en %.3fs", time.time() - _wst)
    try:
        while True:
            raw = await ws.receive_text()
            data = json.loads(raw)
            mtype = data.get("type", "user_message")

            if mtype == "user_message":
                message = data.get("message", "")
                if not message.strip():
                    continue
                # El cliente ve siempre lo que dijo el señor, venga de voz,
                # de la pizarra, de Discord o de WhatsApp.
                await brain.broadcast(
                    {
                        "type": "user_heard",
                        "text": message[:400],
                        "mode": data.get("input_mode", "text"),
                    }
                )
                # Feedback inmediato para el HUD/orbe (antes de bloquearse en el LLM).
                await brain._broadcast(
                    {"type": "conversation_state", "state": "thinking"}
                )
                # El LLM es una llamada lenta: se procesa en tarea aparte para que
                # ESTE socket siga leyendo (pings, más mensajes, otros eventos) y el
                # listener no se serialice mientras responde.
                request_id = data.get("request_id")
                if not isinstance(request_id, str) or len(request_id) > 100:
                    request_id = None
                task_id = "live-" + uuid4().hex[:16]
                brain.emit(
                    {
                        "type": "live_task_start",
                        "task_id": task_id,
                        "title": str(message).strip()[:120],
                        "message": str(message)[:2000],
                        "description": "Consulta recibida por JARVIS",
                    }
                )
                asyncio.create_task(
                    _process_user_message(
                        message,
                        data.get("input_mode", "text"),
                        bool(data.get("speak", False)),
                        request_id=request_id,
                        live_task_id=task_id,
                    )
                )

            elif mtype == "confirmation_response":
                ok = brain.risk.resolve(
                    data.get("action_id", ""), bool(data.get("approved", False))
                )
                brain.emit(
                    {
                        "type": "confirmation_resolved",
                        "action_id": data.get("action_id"),
                        "approved": bool(data.get("approved", False)),
                        "ok": ok,
                    }
                )

            elif mtype == "voice_activate":
                if brain.voice:
                    brain.voice.wake_now()
                    await brain._broadcast(
                        {"type": "conversation_state", "state": "listening"}
                    )

            elif mtype == "mic_mute":
                muted = bool(data.get("muted", False))
                if brain.voice:
                    brain.voice.set_mic_muted(muted)
                else:
                    await brain._broadcast({"type": "mic_state", "muted": muted})

            elif mtype == "file_preview":
                fpath = data.get("path", "")
                from file_reader import preview as _file_preview

                res = await asyncio.to_thread(_file_preview, fpath)
                await brain._broadcast(
                    {"type": "file_preview_result", "path": fpath, **res}
                )
                # Si el señor suelta el archivo sin decir nada, se presenta solo.
                # Antes se limitara a enseñarlo y habría que preguntar.
                if fpath and data.get("auto") and not data.get("silent"):

                    def _presentar(p=fpath):
                        try:
                            import file_analysis as _fa

                            return _fa.respuesta_rapida(p)
                        except Exception as e:
                            log.debug("presentar archivo: %s", e)
                            return ""

                    texto = await asyncio.to_thread(_presentar)
                    if texto:
                        await brain._broadcast(
                            {
                                "type": "assistant_reply",
                                "text": texto,
                                "input_mode": "text",
                            }
                        )

            elif mtype == "camera_frame":
                image = data.get("image", "")
                fprompt = data.get("message", "Describe qué ves en esta cámara web.")
                pending = getattr(brain, "_pending_camera_analyze", None)
                if not image:
                    # El overlay no tiene imagen (pizarra cerrada, o el equipo
                    # no tiene Media Foundation). Entonces la saca el cerebro
                    # con OpenCV, que sí funciona.
                    try:
                        import base64 as _b64

                        from vision.webcam import obtener as _wc

                        _jpg = _wc().jpeg(70)
                        if _jpg:
                            log.info("overlay sin frame: tiro con OpenCV")
                            image = _b64.b64encode(_jpg).decode("ascii")
                            fprompt = fprompt or (pending[1] if pending else fprompt)
                    except Exception as e:
                        log.debug("respaldo OpenCV en camera_frame: %s", e)
                if pending and image:
                    _cb, _p = pending[0], pending[1]
                    brain._pending_camera_analyze = None
                    asyncio.create_task(asyncio.to_thread(_cb, image, fprompt or _p))
                elif image:
                    from vision.analyzer import analyze_webcam_frame

                    # Se atan como valores por defecto: el lambda corre en un
                    # hilo y el siguiente frame reasignaria image/fprompt
                    # antes de que se ejecutara (analizaba el frame equivocado).
                    asyncio.create_task(
                        asyncio.to_thread(
                            lambda image=image, fprompt=fprompt: brain.emit(
                                {
                                    "type": "assistant_reply",
                                    "text": analyze_webcam_frame(image, fprompt),
                                }
                            )
                        )
                    )

            elif mtype == "ping":
                await brain._broadcast({"type": "pong"})

            elif mtype == "gestures_result":
                # El HUD ha intentado abrir la cámara para el control por gestos.
                if data.get("ok"):
                    await brain._broadcast(
                        {
                            "type": "assistant_reply",
                            "text": "Listo, señor: la cámara está abierta y ya le "
                            "estoy leyendo la mano.",
                        }
                    )
                else:
                    det = str(data.get("error", ""))[:300]
                    log.warning("gestos de cámara: %s", det)
                    await brain._broadcast(
                        {
                            "type": "assistant_reply",
                            "text": "No he podido abrir la cámara, señor: " + det,
                        }
                    )

            elif mtype == "error_report":
                # El overlay (u otro cliente) reporta un error: al bus, y que la
                # reparación siga su curso normal. ANTES se llamaba fix_now() aquí
                # y eso reiniciaba el cerebro entero, tumbando el WebSocket del
                # cliente que acababa de avisar ("cerebro no conectado").
                try:
                    from memory import selfheal as _sh

                    _src = str(data.get("source", "overlay") or "overlay")
                    _sh.report_error(
                        _src,
                        str(data.get("error", "") or "error sin detalle"),
                        str(data.get("context", "") or ""),
                    )
                    await brain._broadcast(
                        {
                            "type": "assistant_reply",
                            "text": "Recibido, señor. Lo anoto para arreglarlo.",
                        }
                    )
                    if _src not in ("overlay", "hud", "ui"):
                        _sh.fix_now()
                except Exception as e:
                    log.debug("error_report: %s", e)

            elif mtype == "heal_approval":
                # El señor responde desde el popup Win+J: ¿procedo con el arreglo?
                try:
                    from memory import selfheal as _sh

                    ok = _sh.resolve_approval(
                        str(data.get("id", "") or ""), bool(data.get("approved", False))
                    )
                    await brain._broadcast(
                        {
                            "type": "assistant_reply",
                            "text": (
                                "Permiso registrado, señor: procedo."
                                if data.get("approved")
                                else "Entendido, señor: no toco nada."
                            )
                            if ok
                            else "No hay ningún arreglo pendiente, señor.",
                        }
                    )
                except Exception as e:
                    log.debug("heal_approval: %s", e)

            elif mtype == "mute_notifications" and brain.tools:
                res = await brain.tools.execute("mute_notifications", {})
                await brain._broadcast(
                    {
                        "type": "assistant_reply",
                        "text": _tool_result_to_frase("mute_notifications", res),
                    }
                )
    except WebSocketDisconnect:
        pass
    finally:
        brain.clients.discard(ws)


async def _process_user_message(
    message: str,
    input_mode: str = "text",
    speak: bool = False,
    request_id: str | None = None,
    live_task_id: str | None = None,
) -> None:
    """Procesa un mensaje en segundo plano (hilo) y devuelve el orbe a idle al acabar.

    Si speak=True (p. ej. desde la pizarra Win+J), además de emitir la respuesta
    por texto se sintetiza y se dice en alto por voz.

    Barómetro: si tarda <4s, respuesta directa sin avisos. Si necesita pensar,
    avisa ("voy a consultarlo/investigarlo") y cada 25s informa de que sigue
    en proceso, hasta entregar el resultado.
    """
    result = {}
    done = asyncio.Event()

    async def _run():
        try:
            result["reply"] = await asyncio.to_thread(
                handle_user_message, message, input_mode, None, not bool(request_id)
            )
        except Exception as exc:
            log.exception("_process_user_message")
            # Antes se dejaba en "" y el señor se quedaba mirando una
            # conversación sin respuesta. `handle_user_message` ya tiene su
            # propio aviso; esto es el último foso, para lo que se escape.
            # No se enseña el texto crudo de la excepción al usuario.
            log.error("la conversación reventó por una razón inesperada: %s", exc)
            result["reply"] = (
                "He tropezado contestando, señor. Lo he "
                "anotado para arreglarlo; vuelva a probarlo."
            )
        finally:
            done.set()

    async def _say(text, voice_text=None):
        await brain.broadcast(
            {
                "type": "assistant_reply",
                "text": text,
                "request_id": request_id,
                "persisted": False,
            }
        )
        if speak and brain.voice is not None:
            await asyncio.to_thread(
                _speak_text, voice_text or text, input_mode != "text"
            )

    async def _progress():
        try:
            await asyncio.wait_for(done.wait(), timeout=ACK_GRACE_SEC)
            return
        except TimeoutError:
            pass
        await _say(TEXT_ACK, VOICE_ACK)
        while not done.is_set():
            try:
                await asyncio.wait_for(done.wait(), timeout=PROGRESS_EVERY_SEC)
            except TimeoutError:
                await _say(PROGRESS_MSG)

    runner = asyncio.create_task(_run())
    try:
        await _progress()
        await runner
        reply = result.get("reply", "")
        if request_id:
            await brain.broadcast(
                {
                    "type": "assistant_reply",
                    "text": reply,
                    "request_id": request_id,
                    "persisted": True,
                }
            )
        if speak and reply and brain.voice is not None:
            # El texto ya se mostró (input text); solo sonar, sin duplicar.
            await asyncio.to_thread(_speak_text, reply, input_mode != "text")
    finally:
        if live_task_id:
            brain.emit(
                {
                    "type": "live_task_end",
                    "task_id": live_task_id,
                    "title": "Tarea completada"
                    if result.get("reply")
                    else "La tarea terminó sin respuesta. "
                    "Consulta los registros para ver el error.",
                    "failed": not bool(result.get("reply")),
                }
            )
        await brain._broadcast({"type": "conversation_state", "state": "idle"})


def _providers_str() -> str:
    try:
        Config.recargar_claves()
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main._providers_str")
    import os as _os

    got = []
    if (
        getattr(Config, "GROQ_API_KEY", "") or _os.environ.get("GROQ_API_KEY", "")
    ).strip():
        got.append("Groq")
    if (
        getattr(Config, "GEMINI_API_KEY", "") or _os.environ.get("GEMINI_API_KEY", "")
    ).strip():
        got.append("Gemini")
    if (
        getattr(Config, "OPENROUTER_API_KEY", "")
        or _os.environ.get("OPENROUTER_API_KEY", "")
    ).strip():
        got.append("OpenRouter")
    # Lectura NO bloqueante: el probe de Ollama ocurre en el thread del LLM.
    if brain.router.ollama_cached():
        got.append("Ollama(local)")
    return ", ".join(got) if got else "ninguno"


# --- Interfaz del servidor ---------------------------------------------------
# brain/ui/index.html es la interfaz principal de JARVIS cuando corre como
# servidor (Docker, NAS, sin escritorio). Se sirve en /ui y sus estaticos en
# /ui/<fichero>, como hace /board con la pizarra.
def _ui_dir() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")


@app.get("/")
async def raiz():
    """La raiz manda a la interfaz (/ui), siempre.

    Antes / devolvia 404 y en un NAS abriste http://nas:8000 y te comias un
    error en blanco, con la interfaz escondida en /ui. Luego se redirigia
    a /setup sin claves y a /live en modo servidor, pero el senor quiere
    que al abrir el localhost entre directo al orbe. /setup y /live siguen
    a un clic en la navegacion.
    """
    from fastapi.responses import RedirectResponse

    return RedirectResponse("/ui")


@app.get("/ui")
@app.get("/ui/")
async def ui_page():
    """La interfaz del orbe, conectada al WebSocket /ws del cerebro."""
    idx = os.path.join(_ui_dir(), "index.html")
    if not os.path.isfile(idx):
        from fastapi.responses import HTMLResponse

        return HTMLResponse(
            "<h1>La interfaz no esta instalada</h1>"
            "<p>Copia brain/ui dentro del servidor, o reinstala JARVIS.</p>",
            status_code=503,
        )
    from fastapi.responses import HTMLResponse

    with open(idx, encoding="utf-8") as f:
        html = f.read()
    # three.js vive junto a la pagina. Al abrir '/ui' sin barra final, el
    # importmap pediria "three" y no lo resolveria: se apunta al suyo.
    html = html.replace(
        '"three": "./three.module.js"', '"three": "/ui/three.module.js"'
    )
    # El token va dentro: el WebSocket ya no se acepta sin el.
    html = _inyecta_token(html)
    return HTMLResponse(html)


@app.get("/ui/{ruta:path}")
async def ui_static(ruta: str):
    """three.js y demas estaticos de la interfaz, sin salir de brain/ui."""
    # HTTPException vive en fastapi, no en fastapi.responses.
    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    base = os.path.realpath(_ui_dir())
    destino = os.path.realpath(os.path.join(base, ruta))
    # three.js no esta en brain/ui: hay UNA sola copia en el repositorio, la
    # de brain/webboard/vendor, que es la que sirve /board. Antes estaba en
    # los dos sitios (1,26 MB por copia, identicos byte a byte) y cualquier
    # actualizacion tinha que acordarse de las dos.
    if not os.path.isfile(destino):
        desde_vendor = os.path.realpath(os.path.join(_webboard_dir(), "vendor", ruta))
        if (
            desde_vendor.startswith(
                (base + os.sep, os.path.realpath(_webboard_dir()) + os.sep)
            )
        ) and os.path.isfile(desde_vendor):
            return FileResponse(desde_vendor)
    # Nada fuera de la carpeta: evita el ../../ clasico.
    try:
        dentro = (os.path.normcase(os.path.commonpath((base, destino)))
                  == os.path.normcase(base))
    except ValueError:
        dentro = False
    if not dentro:
        raise HTTPException(status_code=403, detail="fuera de la interfaz")
    if not os.path.isfile(destino):
        raise HTTPException(status_code=404, detail="no encontrado")
    return FileResponse(destino)


@app.get("/static/office/{ruta:path}")
async def office_static(ruta: str):
    """El panel del complemento de Word (Office), que es una pagina publica.

    Vive fuera de /ui a proposito: /ui pide sesion, y el WebView de Word no
    tiene la cookie del navegador. La pagina no lleva ningun secreto: el token
    se pega en el propio panel y se guarda en su almacen; los datos siguen
    detras de /api, que pide token en la cabecera.

    Se sirve bajo /static, que ya esta en PREFIJOS_SIN_TOKEN: no se toca la
    lista de excepciones de autenticacion (que es donde se colarian las rutas
    abiertas por descuido). Solo se sirven ficheros, y solo de esta carpeta.
    """
    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    base = os.path.realpath(os.path.join(_ui_dir(), "office"))
    destino = os.path.realpath(os.path.join(base, ruta))
    # Nada fuera de la carpeta: evita el ../../ clasico.
    if not destino.startswith(base + os.sep) and destino != base:
        raise HTTPException(status_code=403, detail="fuera del panel")
    if not os.path.isfile(destino):
        raise HTTPException(status_code=404, detail="no encontrado")
    return FileResponse(destino)


@app.get("/tokens.css")
async def tokens_css():
    """La paleta comun de las tres pantallas.

    Vive en brain/tokens.css y se sirve desde aqui, para que /live, /board
    y /ui la lean del mismo sitio. Antes cada pantalla tenia su paleta
    escrita a mano, con los mismos tonos repetidos y derivas entre ellas.
    """
    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tokens.css")
    if not os.path.isfile(ruta):
        raise HTTPException(status_code=404, detail="no encontrado")
    return FileResponse(
        ruta, media_type="text/css", headers={"Cache-Control": "no-cache"}
    )


def _estado_jaula() -> dict:
    """De que tipo es la jaula del agente de codigo.

    - "kernel": el agente corre en un espacio de nombres (o en su propio
      contenedor) donde el sistema esta en solo lectura. No se puede saltar.
    - "reglas": el guardian comprueba lo que el comando hace y lo veta.

    La diferencia es la que de verdad importa, asi que se mide y se dice,
    en vez de llamar "sandbox" a las dos.
    """
    try:
        from jaula import estado_jaula

        return estado_jaula()
    except Exception as exc:
        return {"tipo": "desconocida", "detalle": str(exc)[:120], "kernel": False}


@app.get("/health")
async def health():
    v = brain.voice
    try:
        import sys as _sys

        _me = {
            "pid": os.getpid(),
            "exe": _sys.executable,
            "path": [p for p in _sys.path if p][:12],
        }
    except Exception:
        _me = {"pid": -1, "exe": "?"}
    try:
        _b = brain.discord
        _c = getattr(_b, "client", None) if _b else None
        _discord = {
            "started": bool(_b),
            "connected": bool(_c) and not _c.is_closed(),
            "tries": getattr(_b, "tries", 0) if _b else 0,
            "token_sha": getattr(_b, "token_sha", None) if _b else None,
            "last_error": (getattr(_b, "last_error", None) or brain.discord_error),
        }
        _call = getattr(_b, "voice_call", None) if _b else None
        try:
            _vcc = getattr(_call, "vc", None) if _call else None
            _sink = getattr(_call, "sink", None) if _call else None
            _uids = {}
            try:
                _uids = dict(getattr(_sink, "uids_seen", {}) or {})
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "main.py.modulo")
            try:
                _rec = bool(_vcc.is_recording()) if _vcc else False
            except Exception:
                _rec = None
            try:
                _conn = getattr(_vcc, "_connection", None) if _vcc else None
                _dave = getattr(_conn, "dave_session", None) if _conn else None
                _dave_ready = bool(getattr(_dave, "ready", False)) if _dave else None
                _ssrc_n = len(getattr(_conn, "ssrc_user_map", {}) or {})
            except Exception:
                _dave_ready, _ssrc_n = None, None
            try:
                _rdr = getattr(_vcc, "_reader", None) if _vcc else None
                _r_alive = bool(
                    getattr(getattr(_rdr, "_thread", None), "is_alive", lambda: False)()
                )
            except Exception:
                _r_alive = None
            _discord["call"] = {
                "in_call": bool(_call) and bool(_call.active),
                "utterances": getattr(_call, "utterances", 0) if _call else 0,
                "speaking": bool(getattr(_call, "speaking", False)),
                "frames_total": getattr(_sink, "frames_total", 0) if _sink else 0,
                "frames_owner": getattr(_sink, "frames_owner", 0) if _sink else 0,
                "rms_max": getattr(_sink, "rms_max", 0) if _sink else 0,
                "rms_over": getattr(_sink, "rms_over", 0) if _sink else 0,
                "vad_thr": round(float(getattr(_sink, "vad_thr", 0) or 0))
                if _sink
                else 0,
                "noise_floor": round(float(getattr(_sink, "noise_floor", 0) or 0))
                if _sink
                else 0,
                "uids_seen": {str(k): v for k, v in list(_uids.items())[:6]},
                "is_recording": _rec,
                "dave_ready": _dave_ready,
                "ssrc_map_n": _ssrc_n,
                "reader_alive": _r_alive,
                "last_transcript": (getattr(_call, "last_transcript", "") or "")[:120],
                "last_reply": (getattr(_call, "last_reply", "") or "")[:120],
                "call_error": (getattr(_call, "last_error", None) or "")[:200],
                "vc_connected": bool(_vcc) and _vcc.is_connected() if _vcc else False,
            }
        except Exception as e:
            _discord["call"] = {"error": str(e)[:150]}
    except Exception as e:
        _discord = {"started": False, "connected": False, "error": str(e)[:200]}
    # Que parte de las herramientas sirve aqui. En un NAS es util verlo de un
    # vistazo: si "disponibles" cae, es que algo no se ha montado o falta una
    # clave, y no que JARVIS este roto.
    try:
        _disp_list = list(brain.tools.disponibles())
        _disp = len(_disp_list)
        _reg = dict(brain.tools._registry or {})
        _total = len(_reg)
        _disp_names = {
            getattr(t, "get", lambda *_: "")("name", "")
            if isinstance(t, dict)
            else str(getattr(t, "name", t))
            for t in _disp_list
        }
        _nodisp = sorted([n for n in _reg if n not in _disp_names])[:80]
    except Exception:
        _disp = _total = 0
        _nodisp = []
    # Memoria persistente: si Mem0 esta caido, JARVIS sigue contestando igual,
    # asi que /health lo dice pero no se pone a "malo". Un healthcheck que
    # fallara por la memoria declararia inservible un cerebro que funciona.
    # Si no hay URL de Mem0, no es un fallo: es memoria local sin mas.
    try:
        from routes_memory import _mem_manager as _mm_factory

        _mm = _mm_factory()
        _mem = _mm.estado()
        _h = _mm.health()
        if not (_mem.get("url") or "").strip():
            _mem["activado"] = False
            _mem["alcanzable"] = True
            _mem["motivo"] = "memoria local (sin mem0)"
        else:
            _mem["alcanzable"] = _h.get("alcanzable", True)
    except Exception as e:
        _mem = {"activado": False, "error": str(e)[:80]}
    # Memoria semantica: que motor esta dando los vectores. En Docker no hay
    # Ollama, asi que sin GEMINI_API_KEY esto dice "lexico" y no hay que
    # adivinar por que una busqueda "semantica" solo coincide por palabras.
    try:
        from memory.semantic import semantic_memory as _sem

        _semantica = _sem.estado()
    except Exception as e:
        _semantica = {"modo": "desconocido", "error": str(e)[:80]}
    return {
        "status": "ok",
        "voice": bool(v) and v.engine.is_active,
        "voice_input": bool(v) and v.engine.has_input,
        "voice_output": bool(v) and v.engine.has_output,
        "providers": _providers_str(),
        "screen_mode": Config.SCREEN_ANALYSIS_MODE,
        "herramientas": {
            "total": _total,
            "disponibles": _disp,
            "no_disponibles": _total - _disp,
            "no_disponibles_nombres": _nodisp,
        },
        "memoria": _mem,
        "memoria_semantica": _semantica,
        "discord": _discord,
        "me": _me,
    }


# La configuración (/config, /estado) y sus APIs viven en
# `brain/routes_config.py`. Antes estaban aquí, entre /health y el modo de
# instalación: más de 500 líneas de valores por defecto, guardar ajustes e
# importar/exportar claves mezcladas con el servidor. El módulo se monta con
# su propio router: si falla, JARVIS sigue sin página de ajustes pero con
# todo lo demás.
try:
    from routes_config import (  # noqa: F401 (fachada: otros modulos hacen `from main import ...`)
        _keys_env_path,
        config_page,
    )
    from routes_config import register as _registrar_config

    _registrar_config(app)
except Exception:  # pragma: no cover
    import logging as _lg

    _lg.getLogger("brain").exception("no pude montar las rutas de configuración")


# ------------------------------------------------------------------ #
# Modo de instalación: FULL (escritorio) o LITE (servidor / Docker)
# ------------------------------------------------------------------ #
def _mode_file():
    return os.path.join(str(DATA_DIR), "modo.txt")


def get_modo() -> str:
    """FULL por defecto. LITE se elige en la instalación y se recuerda."""
    try:
        with open(_mode_file(), encoding="utf-8") as f:
            m = (f.read() or "").strip().lower()
        if m in ("lite", "full"):
            return m
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main.py.modulo")
    # Sin archivo no hay eleccion hecha. En un servidor (Docker, NAS) lo
    # razonable es LITE, porque la pizarra web no puede ni sermonselo de lo
    # que hace el escritorio. Antes salia FULL y habia que entrar a /modo a
    # mano; ahora se decide solo la primera vez y luego manda el archivo.
    if _es_servidor():
        try:
            set_modo("lite")
            return "lite"
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
    return "full"


def _es_servidor() -> bool:
    """Servidor sin Electron: lo delata la variable o el propio contenedor."""
    if os.environ.get("JARVIS_SERVER_MODE", "").strip():
        return True
    return os.path.exists("/.dockerenv")


def set_modo(m: str) -> str:
    m = (m or "").strip().lower()
    if m not in ("lite", "full"):
        raise ValueError("modo debe ser lite o full")
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(_mode_file(), "w", encoding="utf-8") as f:
            f.write(m)
    except Exception as e:
        log.debug("set_modo: %s", e)
    return m


def _cfg_mandatory() -> bool:
    """¿Falta alguna clave imprescindible para que JARVIS hable?"""
    return not (
        Config.GROQ_API_KEY or Config.GEMINI_API_KEY or Config.OPENROUTER_API_KEY
    )


# --- Apps abiertas y resumen semanal ----------------------------------------
try:
    import apps as _apps

    _apps.registrar(app)
    import agentes_chat as _agentes_chat

    _agentes_chat.registrar(app)
except Exception as _e2:
    log.warning("no pude montar /api/apps: %s", _e2)

try:
    import live_dashboard as _live_dashboard

    _live_dashboard.register(app)
except Exception as _live_error:
    log.warning("no pude montar JARVIS Live: %s", _live_error)

try:
    import recap as _recap

    _recap.registrar(app)
except Exception as _e:
    log.warning("no pude registrar /api/recap: %s", _e)


@app.get("/api/mode")
async def api_modo_get():
    return {
        "ok": True,
        "modo": get_modo(),
        "necesita_config": _cfg_mandatory(),
        "instalado": not _cfg_mandatory(),
    }


@app.post("/api/mode")
async def api_modo_post(payload: dict):
    try:
        return {"ok": True, "modo": set_modo((payload or {}).get("modo", ""))}
    except Exception as e:
        return {"ok": False, "reason": str(e)[:160]}


# La pizarra (/board), el panel Synology y sus APIs viven en
# `brain/routes_board.py`. Antes estaban aqui, entre la pagina de modo y
# la memoria, y no se podian tocar sin riesgo de romper otra cosa. El
# modulo se monta con su propio router: si falla, JARVIS sigue sin
# pizarra pero con todo lo demas.
try:
    from routes_board import _webboard_dir
    from routes_board import register as _registrar_board

    _registrar_board(app)
except Exception:  # pragma: no cover
    import logging as _lg

    _lg.getLogger("brain").exception("no pude montar las rutas de la pizarra")


# La memoria persistente y sus APIs viven en `brain/routes_memory.py`.
# Estaban aqui, entre la pizarra y el setup, y no se podian tocar sin
# riesgo de romper otra cosa. El modulo se monta con su propio router:
# si falla, JARVIS sigue sin memoria externa pero con todo lo demas.
try:
    from routes_memory import register as _registrar_memoria

    _registrar_memoria(app)
except Exception:  # pragma: no cover
    import logging as _lg

    _lg.getLogger("brain").exception("no pude montar las rutas de memoria")


# ------------------------------------------------------------------ #
# Asistente de instalación (/setup)
#
# Dos pasos bien separados: primero las claves SIN las que JARVIS no puede
# contestar, y después las que solo abren funciones. No se mezclan porque no
# son lo mismo: no tiene sentido obligar a inventarse una clave de Spotify
# para poder preguntarle el tiempo.
# ------------------------------------------------------------------ #


def _tarjetas_setup(lista, oblig: bool) -> str:
    import html as _h

    out = []
    for nombre, etiqueta, para, donde in lista:
        insignia = (
            '<b class="obl">imprescindible</b>'
            if oblig
            else '<b class="opc">opcional</b>'
        )
        out.append(
            f'<label class="clave" for="k_{nombre}">'
            f'<span class="et">{_h.escape(etiqueta)}{insignia}</span>'
            f'<input id="k_{nombre}" type="password" data-clave="{nombre}" '
            f'placeholder="{_h.escape(nombre)}" autocomplete="off" spellcheck="false" />'
            f"<small>{_h.escape(para)} &middot; "
            f'<a href="{_h.escape(donde)}" target="_blank" rel="noopener">pedirla</a>'
            "</small></label>"
        )
    return "".join(out)


@app.get("/modo")
async def modo_page():
    """Selector de modo. Es la primera pantalla tras instalar, y vive en el
    brain para que valga igual en Windows, en un servidor y en Docker, donde
    no existe instalador gráfico al que añadirle una página."""
    from fastapi.responses import HTMLResponse

    return HTMLResponse(_inyecta_token(html_modo()))


@app.get("/setup")
async def setup_page():
    import auth as _auth_setup
    from fastapi.responses import HTMLResponse
    from setup_keys import CLAVES_OBLIGATORIAS as OBL
    from setup_keys import CLAVES_OPCIONALES as OPC

    html = (
        html_setup()
        .replace("__OBL__", _tarjetas_setup(OBL, True))
        .replace("__OPC__", _tarjetas_setup(OPC, False))
    )
    # Ruta del token: relativa al proyecto cuando es posible, absoluta si no.
    try:
        import auth as _auth_setup

        ruta_token = _auth_setup.token_path()
        try:
            ruta_token = str(ruta_token.relative_to(BRAIN_DIR.parent))
        except ValueError:
            ruta_token = str(ruta_token)
    except Exception:
        ruta_token = str(_auth_setup.token_path())
    html = html.replace("__RUTA_TOKEN__", ruta_token)
    return HTMLResponse(_inyecta_token(html))


# ------------------------------------------------------------------ #
# Selector de modo (/modo)
# ------------------------------------------------------------------ #
