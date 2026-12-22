"""El orquestador: JARVIS dirige, OpenCode ejecuta.

Una tarea recorre el ciclo real completo:

  IDEA -> ANÁLISIS -> PLAN + RIESGOS -> APROBACIÓN -> OPENCODE ->
  EJECUCIÓN -> PERMISOS -> PREGUNTAS -> TESTS -> VALIDACIÓN -> RESULTADO

Cada paso escribe en la base de datos y publica eventos en el bus que JARVIS
ya usa. JARVIS Live escucha ese bus; Discord escucha el mismo.

Aquí no hay ningún temporizador que simule progreso: lo que se muestra son
llamadas a herramientas, ficheros tocados, permisos pedidos y tests leídos de
la salida real de OpenCode. Si OpenCode no ha dicho nada, no aparece nada.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable

from . import adapter as oc
from . import inbox, planner, service, store

log = logging.getLogger("brain.opencode.manager")

# A qué cubo de tiempo pertenece cada estado (§37 y §39: ejecución y espera
# se cuentan por separado).
_CUBO = {
    "ANALYZING": "analysis",
    "PLANNING": "planning",
    "WAITING_PLAN_APPROVAL": "approval",
    "STARTING_OPENCODE": "execution",
    "RUNNING": "execution",
    "TESTING": "tests",
    "WAITING_PERMISSION": "permission",
    "WAITING_USER": "question",
}


# Cuánto aguanta un turno de OpenCode SIN dar señales de vida antes de darlo
# por muerto.
#
# `send_prompt()` deja la llamada abierta hasta dos horas: OpenCode contesta
# cuando la sesión queda libre, así que un turno de verdad puede tardar todo lo
# que haga falta. El problema es el otro caso, comprobado en el contenedor: si
# OpenCode no tiene ningún modelo configurado, acepta el encargo, no lo ejecuta
# y NUNCA cierra el turno. La petición se queda colgada, el hilo que la espera
# no termina, y la tarea se queda en RUNNING durante horas sin decir nada.
#
# Diez minutos sin ningún mensaje nuevo, ningún fichero tocado y ninguna
# pregunta es tiempo de sobra para que cualquier trabajo real dé señales. Un
# desarrollo largo no se dispara: sigue hablando y sigue escribiendo ficheros.
#
# Se puede cambiar con JARVIS_OPENCODE_SIN_PROGRESO (segundos) para quien
# tenga un presupuesto de tiempo distinto, y para probar el camino sin tener
# que esperar diez minutos.


# El mixin con la ejecucion (lanzar, vigilar, validar, cerrar) y las
# tres funciones de modulo sobre la carpeta del proyecto.
from .ejecucion import EjecucionMixin
from .proyectos import (
    _a_carpeta_segura,
    _nombre_de_proyecto,
)


class TaskManager(EjecucionMixin):
    """Todas las tareas de desarrollo con OpenCode, con su ciclo completo."""

    def __init__(self, emit: Callable[[dict], None] | None = None):
        self._emit = emit
        self._tareas: dict[str, dict] = {}
        self._adaptadores: dict[str, oc.OpenCodeAdapter] = {}
        self._hilos: dict[str, threading.Thread] = {}
        self._cancelar: dict[str, threading.Event] = {}
        self._vistos: dict[str, set] = {}
        self._lock = threading.RLock()
        inbox.set_manager(self)

    # ------------------------------------------------------------------ #
    # Bus de eventos
    # ------------------------------------------------------------------ #
    def set_emit(self, fn) -> None:
        self._emit = fn

    def _publicar(self, tipo: str, tarea: dict | None = None, **campos) -> dict:
        evento = {"type": tipo, "at": time.time(), **campos}
        if tarea is not None:
            evento["task_id"] = tarea["id"]
            historial = tarea["payload"].setdefault("events", [])
            historial.append({"type": tipo, "at": evento["at"], **campos})
            if len(historial) > 400:
                del historial[:-400]
        if self._emit:
            try:
                self._emit(evento)
            except Exception as exc:
                log.debug("no se pudo publicar %s: %s", tipo, exc)
        return evento

    # ------------------------------------------------------------------ #
    # Estados y tiempos
    # ------------------------------------------------------------------ #
    def _set_status(self, tarea: dict, estado: str, detalle: str = "") -> None:
        ahora = time.time()
        p = tarea["payload"]
        anterior = tarea.get("status")
        if anterior == estado and estado not in ("TESTING",):
            p["current_action"] = detalle or p.get("current_action", "")
            self._guardar(tarea)
            return
        inicio = p.get("phase_started")
        cubo = _CUBO.get(anterior or "")
        if inicio and cubo:
            p["timings"][cubo] = p["timings"].get(cubo, 0.0) + (ahora - inicio)
        tarea["status"] = estado
        p["phase"] = estado
        p["phase_started"] = ahora
        if detalle:
            p["current_action"] = detalle[:300]
        if estado in ("WAITING_PERMISSION", "WAITING_USER"):
            p["waiting_since"] = ahora
        else:
            p["waiting_since"] = None
        if estado in ("RUNNING", "TESTING") and not tarea.get("started_at"):
            tarea["started_at"] = ahora
        if estado in ("COMPLETED", "COMPLETED_WITH_WARNINGS", "FAILED", "CANCELLED"):
            tarea["finished_at"] = ahora
        self._publicar(
            "opencode.state",
            tarea,
            state=estado,
            previous=anterior,
            detail=detalle or estado,
        )
        self._publicar(
            "action_status",
            tarea,
            label=detalle or f"OpenCode: {estado}",
            state="waiting_approval"
            if estado in ("WAITING_PERMISSION", "WAITING_USER")
            else "running",
        )
        self._guardar(tarea)

    def _guardar(self, tarea: dict) -> None:
        store.guardar(tarea)
        with self._lock:
            self._tareas[tarea["id"]] = tarea

    # ------------------------------------------------------------------ #
    # Ciclo de vida público
    # ------------------------------------------------------------------ #
    def crear(
        self,
        idea: str,
        project_path: str = "",
        model: str = "",
        agent: str = "",
        del_usuario: bool = False,
    ) -> dict:
        idea = (idea or "").strip()
        if not idea:
            return {"ok": False, "error": "Dime qué quieres que haga JARVIS."}
        if len(idea) > 4000:
            idea = idea[:4000]
        project_path = _a_carpeta_segura(project_path, idea, del_usuario=del_usuario)
        if not project_path:
            project_path = self._ruta_por_defecto(idea)
        tarea = store.nueva(idea, project_path, model, agent)
        self._guardar(tarea)
        self._publicar(
            "opencode.task_created", tarea, detail=f"Nueva tarea: {idea[:120]}"
        )
        self._publicar(
            "live_task_start",
            tarea,
            task_id=tarea["id"],
            title=f"OpenCode · {idea[:80]}",
            message=idea,
            description="Desarrollo con OpenCode",
        )
        return {"ok": True, "task": self.resumen(tarea)}

    def analizar(self, task_id: str) -> dict:
        tarea = self._tareas.get(task_id) or store.cargar(task_id)
        if tarea is None:
            return {"ok": False, "error": "Esa tarea no existe."}
        if tarea["status"] in ("ANALYZING", "PLANNING"):
            return {
                "ok": True,
                "task": self.resumen(tarea),
                "message": "Ese análisis ya está en marcha.",
            }
        with self._lock:
            if self._hilos.get(task_id) and self._hilos[task_id].is_alive():
                return {
                    "ok": True,
                    "task": self.resumen(tarea),
                    "message": "Esa tarea ya está trabajando.",
                }
            self._set_status(tarea, "ANALYZING", "Leyendo el proyecto de verdad…")
            hilo = threading.Thread(
                target=self._analizar,
                args=(tarea,),
                daemon=True,
                name=f"jarvis-plan-{task_id}",
            )
            self._hilos[task_id] = hilo
            hilo.start()
        return {
            "ok": True,
            "task": self.resumen(tarea),
            "message": "JARVIS está analizando el proyecto.",
        }

    def _analizar(self, tarea: dict) -> None:
        """Lee el proyecto, pide el diseño, predice riesgos y escribe el prompt."""
        try:
            with self._lock:
                if (
                    tarea["status"] == "CANCELLED"
                    or self._hilos.get(tarea["id"]) is not threading.current_thread()
                ):
                    return
                self._publicar(
                    "opencode.analysis_started",
                    tarea,
                    detail=f"Analizando {tarea['project_path']}",
                )
                self._set_status(
                    tarea, "PLANNING", "Diseñando la solución y los riesgos…"
                )
            resultado = planner.analizar(tarea["idea"], tarea["project_path"])
            diseno = resultado["design"]
            riesgos = planner.predecir_riesgos(diseno, resultado["scan"], tarea["idea"])
            estimacion = planner.estimar(diseno, riesgos)
            prompt = planner.construir_prompt(
                tarea["idea"],
                diseno,
                resultado["scan"],
                riesgos,
                tarea["project_path"],
                tarea["payload"].get("notes"),
            )
            with self._lock:
                if (
                    tarea["status"] == "CANCELLED"
                    or self._hilos.get(tarea["id"]) is not threading.current_thread()
                ):
                    return
                p = tarea["payload"]
                p["analysis"] = {
                    "source": resultado["source"],
                    "model_error": resultado.get("model_error", ""),
                    "scan": resultado.get("scan", {}),
                    "facts": resultado.get("facts", ""),
                }
                p["plan"] = diseno
                p["risks"] = riesgos
                p["estimate"] = estimacion
                p["prompt"] = prompt
                self._set_status(
                    tarea,
                    "WAITING_PLAN_APPROVAL",
                    f"Plan listo: {len(diseno.get('pasos') or [])} pasos, "
                    f"{len(riesgos)} riesgos. {estimacion['label']}.",
                )
                self._publicar(
                    "opencode.plan_ready",
                    tarea,
                    detail=f"{len(diseno.get('pasos') or [])} pasos, "
                    f"{len(riesgos)} riesgos. {estimacion['label']}",
                )
            # Pedida por chat: se aprueba sola (fuera del candado: `aprobar` lo toma).
            if tarea["payload"].get("auto_aprobar"):
                self._publicar("opencode.auto_approved", tarea,
                               detail="Plan aprobado automáticamente (pedido por chat).")
                self.aprobar(tarea["id"])
        except Exception as exc:
            with self._lock:
                if (
                    tarea["status"] == "CANCELLED"
                    or self._hilos.get(tarea["id"]) is not threading.current_thread()
                ):
                    return
                log.exception("análisis fallido en %s", tarea["id"])
                tarea["payload"]["error"] = f"No se pudo analizar el proyecto: {exc}"[
                    :300
                ]
                self._set_status(tarea, "FAILED", tarea["payload"]["error"])

    def revisar(self, task_id: str, nota: str) -> dict:
        tarea = self._tareas.get(task_id) or store.cargar(task_id)
        if tarea is None:
            return {"ok": False, "error": "Esa tarea no existe."}
        if tarea["status"] not in ("WAITING_PLAN_APPROVAL", "FAILED", "DRAFT"):
            return {
                "ok": False,
                "error": "El plan solo se puede modificar antes de aprobarlo.",
            }
        nota = (nota or "").strip()
        if not nota:
            return {"ok": False, "error": "Dime qué quieres cambiar del plan."}
        scan = (tarea["payload"].get("analysis") or {}).get(
            "scan"
        ) or planner.scan_project(tarea["project_path"])
        diseno, cambios, error = planner.revisar(
            tarea["payload"].get("plan") or {}, nota, scan, tarea["project_path"]
        )
        if error and not cambios:
            return {"ok": False, "error": error}
        p = tarea["payload"]
        p["notes"].append(nota[:600])
        p["revisions"].append(
            {"at": time.time(), "note": nota[:600], "changes": cambios, "error": error}
        )
        p["plan"] = diseno
        p["risks"] = planner.predecir_riesgos(diseno, scan, tarea["idea"])
        p["estimate"] = planner.estimar(diseno, p["risks"])
        p["prompt"] = planner.construir_prompt(
            tarea["idea"], diseno, scan, p["risks"], tarea["project_path"], p["notes"]
        )
        self._set_status(
            tarea,
            "WAITING_PLAN_APPROVAL",
            "Plan modificado: " + ("; ".join(cambios[:3]) or "sin cambios de fondo"),
        )
        self._publicar("opencode.plan_revised", tarea, detail="; ".join(cambios[:4]))
        return {"ok": True, "task": self.resumen(tarea), "changes": cambios}

    def lanzar_tarea(self, task_id: str, reanudar: bool = False) -> dict:
        """Arranca una tarea ya planificada en OpenCode.

        Es publico porque lo llama el Agent Manager: el trabajo entra en su
        cola y su worker es quien lanza esto. El orquestador sigue siendo
        el que sabe de sesiones, permisos y preguntas; el Agent Manager, el
        que sabe de prioridades y de limites.
        """
        tarea = self._tareas.get(task_id) or store.cargar(task_id)
        if tarea is None:
            return {"ok": False, "error": "Esa tarea no existe."}
        if tarea.get("status") == "CANCELLED":
            return {"ok": False, "error": "Esa tarea se detuvo: no se lanza."}
        prompt = (tarea.get("payload") or {}).get("prompt")
        if not prompt:
            return {"ok": False, "error": "Todavia no hay plan ni prompt."}
        self._lanzar(tarea, prompt, reanudar=reanudar)
        return {"ok": True, "task": self.resumen(tarea)}

    def aprobar(self, task_id: str) -> dict:
        with self._lock:
            tarea = self._tareas.get(task_id) or store.cargar(task_id)
            if tarea is None:
                return {"ok": False, "error": "Esa tarea no existe."}
            if tarea["status"] != "WAITING_PLAN_APPROVAL":
                return {"ok": False, "error": f"La tarea está en {tarea['status']}."}
            if not tarea["payload"].get("prompt"):
                return {"ok": False, "error": "Todavía no hay plan ni prompt."}
            tarea["payload"]["approved_at"] = time.time()
            self._set_status(
                tarea, "STARTING_OPENCODE", "Plan aprobado. En cola para OpenCode."
            )
        # El trabajo entra en la cola del Agent Manager, que es quien lo
        # ejecuta. Antes lo lanzaba el orquestador por su cuenta y la cola
        # del Agent Manager se quedaba vacia para siempre: tenia worker,
        # prioridades y limites, y no encolaba nadie.
        #
        # Si la cola no esta disponible (por ejemplo en una prueba), se
        # lanza igual de directa: el trabajo del senor no puede quedarse
        # sin hacer por un problema de la cola.
        encolado = None
        try:
            import agent_manager as _am

            encolado = _am.encolar(
                "agent_opencode",
                {"task_id": task_id},
                task_id=task_id,
                prioridad=_am.PRIORIDAD_ALTA,
            )
        except Exception as exc:
            log.info("no pude encolar el trabajo en el Agent Manager: %s", exc)
        if not (encolado or {}).get("ok"):
            resultado = self.lanzar_tarea(task_id)
            if not resultado.get("ok"):
                return resultado
            return {
                "ok": True,
                "task": self.resumen(tarea),
                "message": "Enviando a OpenCode.",
            }
        return {
            "ok": True,
            "task": self.resumen(tarea),
            "message": "Enviando a OpenCode.",
            "job": encolado.get("id", ""),
        }

    def reintentar(self, task_id: str) -> dict:
        """Reintenta: si la sesión de OpenCode sigue viva, se continúa en ella."""
        tarea = self._tareas.get(task_id) or store.cargar(task_id)
        if tarea is None:
            return {"ok": False, "error": "Esa tarea no existe."}
        if store.vivo(tarea["status"]):
            return {"ok": False, "error": "Esa tarea todavía está en marcha."}
        p = tarea["payload"]
        if not (p.get("approved_at") or tarea.get("started_at")):
            return {
                "ok": False,
                "error": "La tarea necesita un plan aprobado antes de ejecutarse.",
            }
        if tarea["status"] == "WAITING_PLAN_APPROVAL":
            return {
                "ok": False,
                "error": "Aprueba el plan actualizado para iniciar la tarea.",
            }
        reanudar = bool(tarea.get("opencode_session_id"))
        if reanudar:
            texto = (
                f"Continúa con el trabajo anterior en esta misma sesión. "
                f"Retoma desde donde lo dejaste y termina el plan:\n"
                f"{p.get('prompt') or tarea['idea']}"[:6000]
            )
        else:
            texto = p.get("prompt") or ""
        if not texto:
            return {"ok": False, "error": "No hay prompt guardado para reintentar."}
        p["attempts"] = int(p.get("attempts") or 0) + 1
        p["error"] = ""
        p["recoverable"] = False
        tarea["finished_at"] = None
        self._lanzar(tarea, texto, reanudar=reanudar)
        return {
            "ok": True,
            "task": self.resumen(tarea),
            "message": (
                "Continuando la sesión de OpenCode."
                if reanudar
                else "Relanzando la tarea en OpenCode."
            ),
        }

    def cancelar(self, task_id: str, motivo: str = "") -> dict:
        tarea = self._tareas.get(task_id) or store.cargar(task_id)
        if tarea is None:
            return {"ok": False, "error": "Esa tarea no existe."}
        evento = self._cancelar.get(task_id)
        if evento:
            evento.set()
        adaptador = self._adaptadores.get(task_id)
        if adaptador is not None:
            try:
                adaptador.pause()
            except Exception as exc:
                log.debug("interrupción de OpenCode: %s", exc)
        detalle = motivo or "Detenida por el usuario. Lo ya escrito se queda."
        if tarea["status"] != "WAITING_PLAN_APPROVAL" and not store.vivo(
            tarea["status"]
        ):
            return {"ok": False, "error": f"La tarea ya estaba en {tarea['status']}."}
        # La tarea aprobada entra en la cola del Agent Manager antes de
        # ejecutarse: si se cancela cuando el trabajo aún está en cola, el
        # worker lo cogería igual y la tarea "detenida" resucitaría sola.
        try:
            import agent_manager as _am

            for trabajo in _am.trabajos_activos():
                if str(trabajo.get("task_id") or "") == str(task_id):
                    try:
                        _am.cancelar(str(trabajo.get("id")), detalle)
                    except Exception as exc:
                        log.debug(
                            "no pude cancelar el trabajo %s: %s", trabajo.get("id"), exc
                        )
        except Exception as exc:
            log.debug("no pude revisar la cola al cancelar %s: %s", task_id, exc)
        with self._lock:
            self._set_status(tarea, "CANCELLED", detalle)
        self._publicar("opencode.error", tarea, detail=detalle, cancelled=True)
        self._publicar(
            "live_task_end",
            tarea,
            task_id=tarea["id"],
            title="OpenCode · tarea detenida",
            failed=False,
        )
        self._cerrar(tarea)
        return {"ok": True, "task": self.resumen(tarea), "message": detalle}

    def pausar(self, task_id: str) -> dict:
        """Interrumpe el turno de OpenCode sin matar la sesión."""
        tarea = self._tareas.get(task_id)
        adaptador = self._adaptadores.get(task_id)
        if tarea is None or adaptador is None:
            return {"ok": False, "error": "Esa tarea no está ejecutándose."}
        # Se guarda de qué estado venía: al reanudar hay que volver a él, no
        # inventar un RUNNING que puede no ser el correcto.
        tarea.setdefault("payload", {})["estado_antes_de_pausa"] = tarea.get("status")
        res = adaptador.pause()
        if res.get("ok"):
            tarea["status"] = "PAUSED"
            store.guardar(tarea)
            self._publicar(
                "opencode.stopped",
                tarea,
                detail=res.get("detail", "Turno interrumpido."),
            )
        return res

    def reanudar(self, task_id: str) -> dict:
        """Continúa una tarea pausada, con la MISMA sesión de OpenCode.

        No es reintentar: `reintentar()` lanza la misión otra vez desde el
        principio, y aquí lo que se quiere es seguir donde se dejó, con los
        cambios ya escritos. Por eso no crea sesión nueva: si no encuentra la
        sesión guardada, lo dice en vez de duplicar trabajo.
        """
        tarea = self._tareas.get(task_id) or store.cargar(task_id)
        if tarea is None:
            return {"ok": False, "error": "Esa tarea no existe."}
        if tarea.get("status") not in (
            "PAUSED",
            "WAITING_USER",
            "WAITING_PERMISSION",
            "ERROR",
        ):
            return {
                "ok": False,
                "error": f"La tarea está en {tarea.get('status')}: no está "
                f"pausada, así que no hay nada que reanudar.",
            }
        adaptador = self._adaptadores.get(task_id) or self._recolocar(tarea)
        if adaptador is None:
            return {
                "ok": False,
                "error": "No encuentro la sesión de OpenCode. Reintenta la "
                "tarea para empezar de cero.",
            }
        res = adaptador.resume()
        if not res.get("ok"):
            return res
        # Se vuelve al estado que tinha antes de la pausa, si se sabe.
        anterior = (tarea.get("payload") or {}).get(
            "estado_antes_de_pausa"
        ) or "RUNNING"
        if anterior not in store.ESTADOS_VIVOS:
            anterior = "RUNNING"
        tarea["status"] = anterior
        (tarea.get("payload") or {}).pop("estado_antes_de_pausa", None)
        store.guardar(tarea)
        self._tareas[task_id] = tarea
        self._publicar(
            "opencode.started", tarea, detail=res.get("detail", "Reanudada.")
        )
        return {"ok": True, "status": anterior}

    def responder(self, task_id: str, question_id: str, answer: dict) -> dict:
        """Entrega la respuesta del usuario a OpenCode."""
        tarea = self._tareas.get(task_id) or store.cargar(task_id)
        adaptador = self._adaptadores.get(task_id)
        if tarea is None:
            return {"ok": False, "error": "Esa tarea no existe."}
        if adaptador is None:
            # La sesión puede haber sobrevivido aunque JARVIS no la vigilase.
            adaptador = self._recolocar(tarea)
        if adaptador is None:
            return {"ok": False, "error": "No hay sesión de OpenCode para responder."}
        if not isinstance(answer, dict) or not answer:
            return {"ok": False, "error": "La respuesta está vacía."}
        res = adaptador.send_answer(question_id, answer)
        if not res.get("ok"):
            return {
                "ok": False,
                "error": res.get("error", "OpenCode no aceptó la respuesta."),
            }
        p = tarea["payload"]
        for pregunta in p.get("questions", []):
            if pregunta.get("id") == question_id:
                pregunta["status"] = "respondida"
                pregunta["answered_at"] = time.time()
                pregunta["answer"] = answer
        p.setdefault("answers", []).append(
            {
                "question_id": question_id,
                "answer": answer,
                "at": time.time(),
                "origin": "JARVIS Live",
            }
        )
        self._cerrar_esperas(tarea, adaptador)
        return {"ok": True, "message": "Respuesta enviada a OpenCode."}

    def decidir_permiso(self, task_id: str, permission_id: str, decision: str) -> dict:
        """Devuelve la decisión al Permission Manager de OpenCode."""
        tarea = self._tareas.get(task_id) or store.cargar(task_id)
        adaptador = self._adaptadores.get(task_id)
        if tarea is None:
            return {"ok": False, "error": "Esa tarea no existe."}
        if decision not in oc.PERMISSION_DECISIONS:
            return {"ok": False, "error": "Decisión no válida para OpenCode."}
        if adaptador is None:
            adaptador = self._recolocar(tarea)
        # Antes incluso de buscar la sesión: ¿esta solicitud sigue viva? Una
        # que ya se resolvió, o que caducó, no se vuelve a enviar. Se comprueba
        # antes que la sesión porque el motivo importa más que el síntoma: si la
        # decisión es antigua, decir "no hay sesión" manda al señor a mirar el
        # sitio equivocado.
        p = tarea.get("payload") or {}
        el_permiso = next(
            (x for x in p.get("permissions", []) if x.get("id") == permission_id), None
        )
        if el_permiso is None:
            return {
                "ok": False,
                "error": "Ese permiso ya no está en la tarea: no se envía nada.",
            }
        if el_permiso.get("status") != "pending":
            return {
                "ok": False,
                "error": f"Ese permiso ya está {el_permiso.get('status')}: "
                f"no se vuelve a enviar.",
            }
        if el_permiso.get("expires_at") and time.time() > float(
            el_permiso["expires_at"]
        ):
            el_permiso["status"] = "caducado"
            store.guardar(tarea)
            return {
                "ok": False,
                "error": "Ese permiso caducó antes de decidirse: "
                "OpenCode tendrá que pedirlo otra vez.",
            }
        if adaptador is None:
            return {"ok": False, "error": "No hay sesión de OpenCode para responder."}
        res = adaptador.reply_permission(permission_id, decision)
        if not res.get("ok"):
            return {
                "ok": False,
                "error": res.get("error", "OpenCode no aceptó la decisión."),
            }
        for permiso in p.get("permissions", []):
            if permiso.get("id") == permission_id:
                # OJO: el estado vive en inglés ("pending") porque es lo que
                # genera el adaptador de OpenCode y lo que mira
                # permisos_pendientes(). Aqui se escribia "resuelta", en
                # castellano, y se mezclaban los dos vocabularios: por eso
                # una comprobación que buscase "pending" después de resolver
                # no encontraba nada.
                permiso["status"] = "resolved"
                permiso["decision"] = decision
                permiso["resolved_at"] = time.time()
                if permiso.get("requested_at"):
                    permiso["wait_seconds"] = round(
                        permiso["resolved_at"] - permiso["requested_at"], 1
                    )
        self._cerrar_esperas(tarea, adaptador)
        return {
            "ok": True,
            "message": f"Permiso enviado a OpenCode: {oc.PERMISSION_LABEL.get(decision, decision)}.",
        }

    # ------------------------------------------------------------------ #
    # Consultas
    # ------------------------------------------------------------------ #
    def obtener(self, task_id: str) -> dict | None:
        tarea = self._tareas.get(task_id) or store.cargar(task_id)
        return self.detalle(tarea) if tarea else None

    def listar(self, limit: int = 20) -> list[dict]:
        filas = store.cargar_todas(limit)
        return [self.resumen(f) for f in filas]

    def preguntas_pendientes(self) -> list[dict]:
        salida = []
        with self._lock:
            tareas = list(self._tareas.values())
        for tarea in tareas:
            if tarea["status"] not in ("WAITING_USER", "WAITING_PERMISSION"):
                continue
            for pregunta in tarea["payload"].get("questions", []):
                if pregunta.get("status") == "pending":
                    salida.append({**pregunta, "task_id": tarea["id"]})
        return salida

    def permisos_pendientes(self) -> list[dict]:
        salida = []
        for tarea in self._tareas.values():
            if tarea["status"] != "WAITING_PERMISSION":
                continue
            for permiso in tarea["payload"].get("permissions", []):
                if permiso.get("status") == "pending":
                    salida.append({**permiso, "task_id": tarea["id"]})
        return salida

    def estado(self) -> dict:
        """Lo que ve el panel: servidor, sesión y tareas vivas."""
        servidor = service.describe()
        tareas = [
            self.resumen(t) for t in self._tareas.values() if store.vivo(t["status"])
        ]
        vivas = [
            t
            for t in tareas
            if t["status"]
            in ("RUNNING", "TESTING", "STARTING_OPENCODE", "ANALYZING", "PLANNING")
        ]
        return {
            "ok": True,
            "opencode": servidor,
            "running": bool(vivas),
            "state": self._estado_opencode(tareas),
            "tasks": sorted(tareas, key=lambda t: -(t.get("updated_at") or 0)),
            "message": "" if vivas else "OpenCode no está ejecutando ninguna tarea.",
            "waiting": {
                "permissions": len(self.permisos_pendientes()),
                "questions": len(self.preguntas_pendientes()),
            },
        }

    @staticmethod
    def _estado_opencode(tareas: list[dict]) -> str:
        for tarea in tareas:
            if tarea["status"] == "WAITING_PERMISSION":
                return "WAITING_PERMISSION"
        for tarea in tareas:
            if tarea["status"] == "WAITING_USER":
                return "WAITING_USER"
        for tarea in tareas:
            if tarea["status"] in ("RUNNING", "TESTING", "STARTING_OPENCODE"):
                return "RUNNING"
        for tarea in tareas:
            if tarea["status"] in ("ANALYZING", "PLANNING", "WAITING_PLAN_APPROVAL"):
                return "PLAN"
        return "IDLE"

    # ------------------------------------------------------------------ #
    # Ejecución real
    # ------------------------------------------------------------------ #

    # ------------------------------------------------------------------ #
    # Cierre
    # ------------------------------------------------------------------ #

    # ------------------------------------------------------------------ #
    # Recuperación (§31): qué se puede hacer con una tarea interrumpida
    # ------------------------------------------------------------------ #
    def recuperar(self) -> list[dict]:
        """Al arrancar: las tareas que quedaron a medias se explican, no se relanzan."""
        informe = []
        servidor = service.describe()
        for tarea in store.cargar_todas(60):
            if not store.vivo(tarea["status"]):
                continue
            p = tarea["payload"]
            p["recoverable"] = bool(servidor.get("ok")) and bool(
                tarea.get("opencode_session_id")
            )
            p["error"] = "JARVIS se reinició mientras OpenCode estaba trabajando. " + (
                "La sesión sigue viva: puedes continuar en ella."
                if p["recoverable"]
                else "No hay servidor de OpenCode disponible ahora mismo."
            )
            self._set_status(tarea, "FAILED", p["error"])
            self._publicar(
                "opencode.error", tarea, detail=p["error"], recoverable=p["recoverable"]
            )
            self._publicar(
                "live_task_end",
                tarea,
                task_id=tarea["id"],
                title="OpenCode · interrumpida",
                failed=True,
            )
            informe.append(
                {
                    "task_id": tarea["id"],
                    "idea": tarea["idea"],
                    "recoverable": p["recoverable"],
                }
            )
        with self._lock:
            self._tareas.clear()
        return informe

    # ------------------------------------------------------------------ #
    # Utilidades internas
    # ------------------------------------------------------------------ #

    def _ruta_por_defecto(self, idea: str = "") -> str:
        """Dónde se trabaja si el señor no dice dónde: una carpeta SUYA.

        Antes devolvía `ROOT_DIR`, que es el propio JARVIS. Está comprobado: al
        pedir «una web para llevar los gastos» el plan SALIÓ diciendo que
        escribiera `/app/brain/models.py`, `/app/brain/routes.py` y
        `/app/brain/app.py`. Si el señor aprueba eso, OpenCode le pisa el
        cerebro a JARVIS por una app de gastos. Aquí se cueló por dos sitios:
        el plannerreceive la ruta, y además `tools/opencode_tools` usa su
        propia carpeta (`DATA_DIR/proyectos`), así que los dos caminos
        escribían en sitios distintos.

        Ahora la idea nueva va a `DATA_DIR/proyectos/<nombre>`, y aunque
        alguien pase una ruta dentro del código de JARVIS a propósito, se
        comprueba abajo: solo se permite si la idea habla de tocar JARVIS.
        """
        # La carpeta de proyectos nunca esta dentro del codigo de JARVIS.
        # Ver brain/carpeta_proyectos.py: en el escritorio, DATA_DIR esta
        # dentro del repositorio, y el agente escribia ahi.
        try:
            from carpeta_proyectos import carpeta_de_proyectos

            base = str(carpeta_de_proyectos())
        except Exception:
            base = os.getcwd()
        nombre = _nombre_de_proyecto(idea) or "proyecto"
        destino = os.path.join(base, nombre)
        try:
            os.makedirs(destino, exist_ok=True)
        except OSError:
            pass
        return destino

    # ------------------------------------------------------------------ #
    # Vistas para el panel
    # ------------------------------------------------------------------ #
    def resumen(self, tarea: dict) -> dict:
        p = tarea.get("payload") or {}
        vivo = store.vivo(tarea.get("status", "DRAFT"))
        ahora = time.time()
        inicio = tarea.get("started_at")
        creado = tarea.get("created_at")
        transcurrido = (
            ((tarea.get("finished_at") or ahora) - (creado or ahora)) if creado else 0.0
        )
        estimacion = p.get("estimate") or {}
        restante = None
        nota_estimacion = ""
        if vivo and estimacion.get("max") and inicio:
            restante = max(0, int(estimacion["max"] - (ahora - inicio)))
            nota_estimacion = (
                f"Estimación actualizada (aproximada): ~{restante} min restantes"
                if restante
                else "La estimación inicial se ha superado."
            )
        return {
            "id": tarea["id"],
            "idea": tarea.get("idea", ""),
            "status": tarea.get("status", "DRAFT"),
            "project_path": tarea.get("project_path", ""),
            "session_id": tarea.get("opencode_session_id", ""),
            "model": tarea.get("opencode_model", ""),
            "agent": p.get("current_agent", ""),
            "created_at": creado,
            "started_at": inicio,
            "approved": bool(p.get("approved_at") or inicio),
            "finished_at": tarea.get("finished_at"),
            "updated_at": tarea.get("updated_at"),
            "elapsed": round(max(0.0, transcurrido), 1),
            "changed_files": [
                {
                    "path": cambio.get("path"),
                    "action": cambio.get("action"),
                    "additions": cambio.get("additions"),
                    "deletions": cambio.get("deletions"),
                }
                for cambio in (p.get("changes") or [])[:15]
                if isinstance(cambio, dict) and cambio.get("path")
            ],
            "current_step": p.get("current_step"),
            "current_action": p.get("current_action", ""),
            "steps_total": len((p.get("plan") or {}).get("pasos") or []),
            "risks": len(p.get("risks") or []),
            "estimate": estimacion,
            "estimate_remaining": restante,
            "estimate_note": nota_estimacion,
            "progress": 100
            if tarea.get("status") in ("COMPLETED", "COMPLETED_WITH_WARNINGS")
            else (0 if not vivo else None),
            "permissions_pending": len(
                [x for x in p.get("permissions", []) if x.get("status") == "pending"]
            ),
            "questions_pending": len(
                [x for x in p.get("questions", []) if x.get("status") == "pending"]
            ),
            "changes": len(p.get("changes") or []),
            "tests_ran": bool((p.get("tests") or {}).get("ran")),
            "error": p.get("error", ""),
            "recoverable": bool(p.get("recoverable")),
            "state": self._estado_de(tarea),
        }

    @staticmethod
    def _estado_de(tarea: dict) -> str:
        """Estado de OpenCode tal y como lo ve el usuario (§29)."""
        estado = tarea.get("status", "DRAFT")
        if estado in ("RUNNING", "TESTING", "STARTING_OPENCODE"):
            return "RUNNING"
        if estado == "WAITING_PERMISSION":
            return "WAITING_PERMISSION"
        if estado == "WAITING_USER":
            return "WAITING_USER"
        if estado in ("COMPLETED",):
            return "COMPLETED"
        if estado == "COMPLETED_WITH_WARNINGS":
            return "COMPLETED_WITH_WARNINGS"
        if estado in ("FAILED", "CANCELLED"):
            return "ERROR"
        if estado == "WAITING_PLAN_APPROVAL":
            return "WAITING_PLAN_APPROVAL"
        if estado in ("ANALYZING", "PLANNING"):
            return "PREPARING"
        return "DRAFT"

    def detalle(self, tarea: dict) -> dict:
        p = tarea.get("payload") or {}
        base = self.resumen(tarea)
        base.update(
            {
                "analysis": {
                    "source": (p.get("analysis") or {}).get("source", ""),
                    "model_error": (p.get("analysis") or {}).get("model_error", ""),
                    "facts": (p.get("analysis") or {}).get("facts", ""),
                    "scan": (p.get("analysis") or {}).get("scan", {}),
                },
                "plan": p.get("plan") or {},
                "risks": p.get("risks") or [],
                "estimate": p.get("estimate") or {},
                "prompt": p.get("prompt", ""),
                "prompt_chars": len(p.get("prompt", "")),
                "events": (p.get("events") or [])[-120:],
                "permissions": p.get("permissions") or [],
                "questions": p.get("questions") or [],
                "answers": p.get("answers") or [],
                "changes": p.get("changes") or [],
                "tools": (p.get("tools_used") or [])[-40:],
                "tests": p.get("tests") or {},
                "result": p.get("result") or {},
                "summary": p.get("summary") or {},
                "timings": p.get("timings") or {},
                "notes": p.get("notes") or [],
                "revisions": p.get("revisions") or [],
                "opencode": p.get("opencode") or {},
                "final_message": p.get("final_message", ""),
                "attempts": p.get("attempts", 0),
            }
        )
        return base

    def tasks_snapshot(self) -> dict:
        return self.estado()


_manager: TaskManager | None = None


def get_manager(emit=None) -> TaskManager:
    global _manager
    if _manager is None:
        _manager = TaskManager(emit)
    elif emit is not None:
        _manager.set_emit(emit)
    return _manager
