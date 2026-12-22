"""Cola de tareas autónoma (Problema #10 del top 10 de la auditoría).

Permite ejecutar acciones de bajo riesgo sin confirmación humana constante,
dentro de una cola ordenada y con historial de ejecución. Las tareas de la
cola se procesan en segundo plano una tras otra, emitiendo eventos por el
WebSocket para que JARVIS Live muestre el progreso real.

Diseño:
  * Las tareas se encolan con un nombre, descripción, herramienta y parámetros.
  * Solo se admiten herramientas de bajo riesgo (_MURO_SESION del ToolManager).
  * Se ejecuta una a la vez, sin bloquear el hilo principal.
  * Cada tarea guarda su estado: pendiente, ejecutando, completada, fallida.
  * Se puede consultar el estado de la cola desde JARVIS Live.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path

from config import DATA_DIR, Config

log = logging.getLogger("brain.autonomous_queue")

# --------------------------------------------------------------------------- #
# Herramientas que la cola autónoma PUEDE ejecutar sin confirmación humana.
# Son de bajo riesgo y de solo lectura (o efecto reversible menor). Se
# respetan estrictamente: nada de escritura destructiva, shell, instalaciones
# ni cambios de configuración entra aquí.
# --------------------------------------------------------------------------- #
AUTO_EXECUTE_LOW_RISK = {
    "memory_search",
    "system_diagnose",
    "web_search",
    "web_fetch",
    "say",
    "campus_courses",
    "campus_notas",
    "filetree_find",
    "list_dir",
    "analizar_archivo",
    "clima",
    "noticias",
}

# Ruta de persistencia de la cola (sobrevive a reinicios).
_DB_PATH = str(Path(DATA_DIR) / "autonomous_queue.sqlite3")


def _aq_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS autonomous_queue (
            id TEXT PRIMARY KEY,
            nombre TEXT NOT NULL,
            descripcion TEXT DEFAULT '',
            herramienta TEXT NOT NULL,
            parametros TEXT DEFAULT '{}',
            estado TEXT NOT NULL DEFAULT 'pendiente',
            max_reintentos INTEGER DEFAULT 3,
            reintentos INTEGER DEFAULT 0,
            creada_en REAL NOT NULL,
            iniciada_en REAL DEFAULT 0,
            terminada_en REAL DEFAULT 0,
            error TEXT DEFAULT '',
            resultado TEXT DEFAULT ''
        )
    """)
    conn.commit()
    return conn


class EstadoTarea(Enum):
    PENDIENTE = "pendiente"
    EJECUTANDO = "ejecutando"
    COMPLETADA = "completada"
    FALLIDA = "fallida"
    CANCELADA = "cancelada"


@dataclass
class TareaCola:
    id: str
    nombre: str
    descripcion: str
    herramienta: str
    parametros: dict
    estado: EstadoTarea = EstadoTarea.PENDIENTE
    creada_en: float = field(default_factory=time.time)
    iniciada_en: float | None = None
    terminada_en: float | None = None
    error: str | None = None
    resultado: str | None = None
    reintentos: int = 0
    max_reintentos: int = 3

    def a_dict(self) -> dict:
        d = asdict(self)
        d["estado"] = self.estado.value
        return d


class ColaAutonoma:
    """Cola FIFO de tareas autónomas para acciones de bajo riesgo."""

    def __init__(self, emit, tool_manager=None, max_concurrent: int = 1):
        self.emit = emit
        self.tool_manager = tool_manager
        self.max_concurrent = max_concurrent
        self._cola: deque[TareaCola] = deque()
        self._ejecutando: dict[str, TareaCola] = {}
        self._historial: list[TareaCola] = []
        self._lock = threading.RLock()
        self._hilo: threading.Thread | None = None
        self._activo = False
        self._evento = threading.Event()
        self._cargar_pendientes()

    def _cargar_pendientes(self) -> None:
        """Carga tareas pendientes desde SQLite (superviven a reinicios)."""
        try:
            conn = _aq_conn()
            with self._lock:
                filas = conn.execute(
                    "SELECT id, nombre, descripcion, herramienta, parametros,"
                    " max_reintentos, estado, reintentos FROM autonomous_queue"
                    " WHERE estado='pendiente'"
                ).fetchall()
            conn.close()
            for f in filas:
                import json as _js

                t = TareaCola(
                    id=f["id"],
                    nombre=f["nombre"],
                    descripcion=f["descripcion"],
                    herramienta=f["herramienta"],
                    parametros=_js.loads(f["parametros"] or "{}"),
                    max_reintentos=f["max_reintentos"] or 3,
                )
                t.estado = EstadoTarea(f["estado"] or "pendiente")
                t.reintentos = f["reintentos"] or 0
                self._cola.append(t)
            if self._cola:
                log.info(
                    "Cola autónoma: %d tareas pendientes recuperadas", len(self._cola)
                )
        except Exception as exc:
            log.debug("no se pudieron cargar tareas pendientes: %s", exc)

    def _persistir_tarea(self, tarea: TareaCola) -> None:
        """Guarda o actualiza una tarea en SQLite."""
        try:
            conn = _aq_conn()
            import json as _js

            conn.execute(
                "INSERT INTO autonomous_queue (id, nombre, descripcion, herramienta,"
                " parametros, estado, max_reintentos, reintentos, creada_en,"
                " iniciada_en, terminada_en, error, resultado)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET"
                " nombre=excluded.nombre, descripcion=excluded.descripcion,"
                " herramienta=excluded.herramienta, parametros=excluded.parametros,"
                " estado=excluded.estado, max_reintentos=excluded.max_reintentos,"
                " reintentos=excluded.reintentos, iniciada_en=excluded.iniciada_en,"
                " terminada_en=excluded.terminada_en, error=excluded.error,"
                " resultado=excluded.resultado",
                (
                    tarea.id,
                    tarea.nombre,
                    tarea.descripcion,
                    tarea.herramienta,
                    _js.dumps(tarea.parametros or {}, ensure_ascii=False),
                    tarea.estado.value,
                    tarea.max_reintentos,
                    tarea.reintentos,
                    getattr(tarea, "creada_en", time.time()),
                    getattr(tarea, "iniciada_en", None),
                    getattr(tarea, "terminada_en", None),
                    tarea.error or "",
                    tarea.resultado or "",
                ),
            )
            conn.commit()
            conn.close()
        except Exception as exc:
            log.debug("no se pudo persistir tarea %s: %s", tarea.id, exc)

    def _borrar_tarea(self, tarea_id: str) -> None:
        """Borra una tarea terminada de SQLite."""
        try:
            conn = _aq_conn()
            conn.execute("DELETE FROM autonomous_queue WHERE id=?", (tarea_id,))
            conn.commit()
            conn.close()
        except Exception as exc:
            log.debug("no se pudo borrar tarea %s: %s", tarea_id, exc)

    # ------------------------------------------------------------------ #
    # API pública
    # ------------------------------------------------------------------ #
    def encolar(
        self,
        nombre: str,
        descripcion: str,
        herramienta: str,
        parametros: dict | None = None,
        max_reintentos: int = 3,
    ) -> str:
        """Añade una tarea a la cola. Devuelve su id."""
        with self._lock:
            tarea = TareaCola(
                id=f"aq-{uuid.uuid4().hex[:8]}",
                nombre=nombre,
                descripcion=descripcion,
                herramienta=herramienta,
                parametros=parametros or {},
                max_reintentos=max_reintentos,
            )
            self._cola.append(tarea)
        self._persistir_tarea(tarea)
        self._disparar_procesamiento()
        self.emit(
            {
                "type": "autonomous_queue.task_added",
                "tarea": tarea.a_dict(),
            }
        )
        return tarea.id

    def estado_cola(self) -> dict:
        """Devuelve el estado completo de la cola para JARVIS Live."""
        with self._lock:
            return {
                "pendientes": [t.a_dict() for t in self._cola],
                "ejecutando": [t.a_dict() for t in self._ejecutando.values()],
                "historial": [t.a_dict() for t in self._historial[-50:]],
                "activa": self._activo,
                "total_procesadas": len(self._historial),
            }

    def cancelar(self, tarea_id: str) -> bool:
        """Cancela una tarea pendiente."""
        with self._lock:
            for i, t in enumerate(self._cola):
                if t.id == tarea_id:
                    t.estado = EstadoTarea.CANCELADA
                    self._cola.remove(t)
                    self._historial.append(t)
                    self.emit(
                        {
                            "type": "autonomous_queue.task_cancelled",
                            "tarea_id": tarea_id,
                        }
                    )
                    return True
            if tarea_id in self._ejecutando:
                # No podemos matar un hilo en marcha, pero marcamos para cancelar
                t = self._ejecutando[tarea_id]
                t.estado = EstadoTarea.CANCELADA
                t.terminada_en = time.time()
                self._historial.append(t)
                self.emit(
                    {
                        "type": "autonomous_queue.task_cancelled",
                        "tarea_id": tarea_id,
                    }
                )
                return True
        return False

    def limpiar_historial(self) -> int:
        """Borra el historial completado/fallido."""
        with self._lock:
            n = len(self._historial)
            self._historial.clear()
            return n

    # ------------------------------------------------------------------ #
    # Motor interno
    # ------------------------------------------------------------------ #
    def _disparar_procesamiento(self) -> None:
        """Arranca el hilo de procesamiento si no está activo."""
        if self._activo:
            return
        self._activo = True
        self._hilo = threading.Thread(
            target=self._bucle_procesamiento, daemon=True, name="autonomous-queue"
        )
        self._hilo.start()

    def _bucle_procesamiento(self) -> None:
        """Procesa la cola una tarea a la vez."""
        while True:
            tarea = None
            with self._lock:
                if not self._cola and not self._ejecutando:
                    self._activo = False
                    self._hilo = None
                    return
                if self._cola and len(self._ejecutando) < self.max_concurrent:
                    tarea = self._cola.popleft()
                    tarea.estado = EstadoTarea.EJECUTANDO
                    tarea.iniciada_en = time.time()
                    self._ejecutando[tarea.id] = tarea

            if tarea is None:
                self._evento.wait(1.0)
                self._evento.clear()
                continue

            self._ejecutar_tarea(tarea)

            with self._lock:
                self._ejecutando.pop(tarea.id, None)
                if tarea.estado in (
                    EstadoTarea.COMPLETADA,
                    EstadoTarea.FALLIDA,
                    EstadoTarea.CANCELADA,
                ):
                    self._historial.append(tarea)
                # Si falló y tiene reintentos, la volvemos a poner al final
                if (
                    tarea.estado == EstadoTarea.FALLIDA
                    and tarea.reintentos < tarea.max_reintentos
                ):
                    tarea.reintentos += 1
                    tarea.estado = EstadoTarea.PENDIENTE
                    tarea.iniciada_en = None
                    self._cola.append(tarea)

    def _ejecutar_tarea(self, tarea: TareaCola) -> None:
        """Ejecuta una tarea individual."""
        self.emit(
            {
                "type": "autonomous_queue.task_started",
                "tarea": tarea.a_dict(),
            }
        )

        try:
            if self.tool_manager is None:
                raise RuntimeError("Tool Manager no disponible")

            import asyncio

            # Auto-ejecución de bajo riesgo sin confirmación humana constante.
            # Si la herramienta está en AUTO_EXECUTE_LOW_RISK y el flag está
            # activado, se ejecuta directo (riesgo bajo, efecto reversible).
            _auto = (
                Config.AUTO_EJECUTAR_BAJO_RIESGO
                and tarea.herramienta in AUTO_EXECUTE_LOW_RISK
            )
            if _auto:
                log.info(
                    "Cola autónoma: auto-ejecución de bajo riesgo %s", tarea.herramienta
                )

            # Ejecutar la herramienta de forma asíncrona en el loop actual
            loop = asyncio.new_event_loop()
            try:
                resultado = loop.run_until_complete(
                    self.tool_manager.execute(
                        tarea.herramienta, tarea.parametros, auto_approved=_auto
                    )
                )
            finally:
                loop.close()

            if resultado.get("status") == "success":
                tarea.estado = EstadoTarea.COMPLETADA
                tarea.resultado = str(resultado.get("result", ""))[:1000]
                tarea.terminada_en = time.time()
                self._persistir_tarea(tarea)
                self.emit(
                    {
                        "type": "autonomous_queue.task_completed",
                        "tarea": tarea.a_dict(),
                        "resultado": tarea.resultado,
                    }
                )
                log.info("Cola autónoma: tarea %s completada", tarea.id)
            else:
                tarea.estado = EstadoTarea.FALLIDA
                tarea.error = resultado.get("message", "Error desconocido")
                tarea.terminada_en = time.time()
                self._persistir_tarea(tarea)
                self.emit(
                    {
                        "type": "autonomous_queue.task_failed",
                        "tarea": tarea.a_dict(),
                        "error": tarea.error,
                    }
                )
                log.warning("Cola autónoma: tarea %s falló: %s", tarea.id, tarea.error)

        except Exception as exc:
            tarea.estado = EstadoTarea.FALLIDA
            tarea.error = str(exc)[:500]
            tarea.terminada_en = time.time()
            self.emit(
                {
                    "type": "autonomous_queue.task_failed",
                    "tarea": tarea.a_dict(),
                    "error": tarea.error,
                }
            )
            log.exception("Cola autónoma: tarea %s lanzó excepción", tarea.id)


# Instancia global (se inicializa desde main.py al arrancar)
cola_autonoma: ColaAutonoma | None = None


def iniciar(emit, tool_manager=None) -> ColaAutonoma:
    """Crea y arranca la cola autónoma global."""
    global cola_autonoma
    cola_autonoma = ColaAutonoma(emit=emit, tool_manager=tool_manager)
    return cola_autonoma


def obtener() -> ColaAutonoma | None:
    """Devuelve la instancia global si existe."""
    return cola_autonoma
