"""La ejecucion del trabajo: como se lanza, se vigila y se valida.

POR QUE ESTE MODULO
-------------------
El `TaskManager` de `manager.py` eran 1.211 lineas con 45 metodos, todo en
un solo fichero. Eso no se puede revisar de un vistazo, y hacia que dos
cosas distintas (el API publico y la maquinaria de fondo) vivieran
juntas.

Aqui van los 16 metodos que ejecutan y vigilan el trabajo contra OpenCode:
lanzar, ejecutar, vigilar, leer mensajes, registrar tests, revisar
permisos y preguntas, validar, cerrar y resumir.

COMO ESTA HECHO
----------------
Es un MIXIN, no un modulo con funciones sueltas. Los metodos usan `self`
(`self._adaptadores`, `self._tareas`, ...), y con un mixin `self` es
exactamente el mismo objeto de antes: no hay que pasarle nada, no cambia
ninguna llamada y el comportamiento es identico. Lo unico que cambia es
donde esta el codigo.

Lo que hace falta de `manager.py` son cinco constantes de tiempo, el
adaptador de OpenCode, la bandeja de preguntas y el almacen de tareas. Todo
lo demas lo trae cada metodo en su propio import.
"""

from __future__ import annotations

import logging
import os
import threading
import time

# Las constantes de tiempo y la lista de comandos que cuentan como
# "instalar" (que es lo que dispara el aviso de dependencias). Estaban en
# manager.py, en medio de 1.200 lineas.
_POLL = 1.2  # cada cuánto se mira la sesión real
_GUARDAR = 4.0  # cada cuánto se vuelca la tarea a la base de datos
_CAMBIOS = 8.0  # cada cuánto se releen los cambios del proyecto
_SIN_PROGRESO = 600.0
# Se puede cambiar con JARVIS_OPENCODE_SIN_PROGRESO (segundos) para quien
# no quiere esperar diez minutos. OJO: esto se lee AL IMPORTAR el modulo.
# Para que un cambio en caliente de la variable surta efecto, hay que
# recargar este modulo (importlib.reload).
try:
    _ajuste = float(os.environ.get("JARVIS_OPENCODE_SIN_PROGRESO", "") or 0)
    if _ajuste >= 5.0:
        _SIN_PROGRESO = _ajuste
except (TypeError, ValueError):
    pass
_TEST_CMDS = ("npm install", "pip install", "npm ci", "yarn add", "pnpm add")

# Y los modulos que usa: el adaptador de OpenCode, la bandeja de
# preguntas y el almacen de tareas.
from . import adapter as oc
from . import inbox

log = logging.getLogger("brain.dev")


def _politica_auto() -> str:
    try:
        from config import Config as _Cfg

        return (getattr(_Cfg, "AUTO_APROBAR", "off") or "off").strip().lower()
    except Exception:
        return "off"


def _tope_autos() -> int:
    try:
        from config import Config as _Cfg

        return int(getattr(_Cfg, "AUTO_APROBAR_MAX", 10) or 10)
    except Exception:
        return 10


def debe_auto_aprobar(accion: str, autos_ya: int = 0):
    """¿Se auto-aprueba este permiso? Puro: se prueba sin OpenCode.

    Devuelve (sí/no, motivo_o_política, nivel). Motivos de no: "off"
    (el señor no activó nada), "riesgo" (pide más de lo permitido),
    "cupo" (ya se auto-aprobaron demasiados en esta tarea).
    HIGH y CRITICAL nunca pasan, diga lo que diga la política.
    """
    politica = _politica_auto()
    if politica not in ("low", "medium"):
        return (False, "off", "")
    try:
        from risk_engine import _ORDEN_NIVEL
        from risk_engine import classify as _clasificar

        nivel = str(_clasificar(accion or "")).lower()
        orden = {n: i for i, n in enumerate(_ORDEN_NIVEL)}
    except Exception:
        return (False, "riesgo", "")
    if orden.get(nivel, 99) > orden.get(politica, 0):
        return (False, "riesgo", nivel)
    if autos_ya >= _tope_autos():
        return (False, "cupo", nivel)
    return (True, politica, nivel)


class EjecucionMixin:
    """Lo que hace el trabajo: lanzarlo, vigilarlo y darlo por bueno.

    Se mezcla con `TaskManager`, que tiene el API publico.
    """

    def _recolocar(self, tarea: dict) -> oc.OpenCodeAdapter | None:
        """Vuelve a enganchar una sesión existente sin crear otra."""
        session_id = tarea.get("opencode_session_id")
        if not session_id:
            return None
        adaptador = oc.OpenCodeAdapter(
            emit=lambda evento, t=tarea: self._publicar(
                evento["type"],
                t,
                **{k: v for k, v in evento.items() if k not in ("type", "at")},
            )
        )
        resultado = adaptador.attach(session_id, tarea.get("project_path", ""))
        if not resultado.get("ok"):
            return None
        with self._lock:
            self._adaptadores[tarea["id"]] = adaptador
        return adaptador

    def _cerrar(self, tarea: dict) -> None:
        task_id = tarea["id"]
        adaptador = self._adaptadores.pop(task_id, None)
        if adaptador is not None:
            try:
                adaptador.stop()
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "orchestrator/ejecucion.py.modulo")
        with self._lock:
            self._cancelar.pop(task_id, None)
            self._hilos.pop(task_id, None)
        self._guardar(tarea)

    def _fallo(self, tarea: dict, error: str) -> None:
        tarea["payload"]["error"] = (error or "")[:400]
        self._set_status(tarea, "FAILED", tarea["payload"]["error"])
        self._publicar("opencode.error", tarea, detail=tarea["payload"]["error"])
        self._publicar(
            "live_task_end",
            tarea,
            task_id=tarea["id"],
            title="OpenCode · falló",
            failed=True,
        )

    def _resumen(self, tarea: dict, comprobaciones: list[dict]) -> dict:
        p = tarea["payload"]
        # Solo interesan las comprobaciones que son diccionarios. Una que
        # llegue en otra forma no puede hacer revirar el cierre: si esta
        # función peta, el hilo de la tarea muere y el trabajo se queda
        # abierto para siempre sin estado ni error.
        checks = [c for c in (comprobaciones or []) if isinstance(c, dict)]
        t = p.get("timings") or {}
        total = (tarea.get("finished_at") or time.time()) - (
            tarea.get("created_at") or time.time()
        )
        esperando = (t.get("permission", 0.0) or 0.0) + (t.get("question", 0.0) or 0.0)
        ficheros = p.get("changes") or []
        pruebas = p.get("tests") or {}
        resumen = p.get("final_message") or ""
        if not resumen:
            resumen = (p.get("plan") or {}).get("objetivo") or tarea["idea"]
        return {
            "resumen": " ".join(str(resumen).split())[:1200],
            "archivos": [c["path"] for c in ficheros][:80],
            "archivos_conteo": {
                "nuevos": len([c for c in ficheros if c["action"] == "added"]),
                "modificados": len([c for c in ficheros if c["action"] == "modified"]),
                "borrados": len([c for c in ficheros if c["action"] == "deleted"]),
            },
            "tests": {
                "ejecutados": bool(pruebas.get("ran")),
                "resumen": (
                    pruebas.get("summary")
                    or ("No se han ejecutado tests." if not pruebas.get("ran") else "")
                ),
            },
            "permisos": {
                "total": len(
                    [
                        x
                        for x in p.get("permissions", [])
                        if x.get("status") in ("resolved", "resuelta")
                    ]
                ),
                "espera": round(t.get("permission", 0.0) or 0.0, 1),
            },
            "preguntas": {"total": len(p.get("questions", []))},
            "tiempos": {
                "total": round(total, 1),
                "analisis": round(t.get("analysis", 0.0) or 0.0, 1),
                "plan": round(t.get("planning", 0.0) or 0.0, 1),
                "aprobacion": round(t.get("approval", 0.0) or 0.0, 1),
                "ejecucion": round(t.get("execution", 0.0) or 0.0, 1),
                "permisos": round(t.get("permission", 0.0) or 0.0, 1),
                "preguntas": round(t.get("question", 0.0) or 0.0, 1),
                "tests": round(t.get("tests", 0.0) or 0.0, 1),
                "esperando_usuario": round(esperando, 1),
            },
            # `c.get("detail")` y no `c["detail"]`: esta función solo pinta el
            # resumen, y si le falta una clave no debe reventar. Antes sí
            # reventaba, y al reventar en el hilo de la tarea el trabajo
            # hecho se quedaba sin cerrar para siempre. Una comprobación mal
            # formada se ve como un error sin texto; no como una tarea viva
            # para siempre.
            "errores": [
                str(c.get("detail") or c.get("nombre") or "")
                for c in checks
                if not c.get("ok") and c.get("grave")
            ][:6],
            "advertencias": [
                str(c.get("detail") or c.get("nombre") or "")
                for c in checks
                if not c.get("ok") and not c.get("grave")
            ][:6],
        }

    @staticmethod
    def _texto_tests(tests: dict) -> str:
        if not tests or not tests.get("ran"):
            return "No se han ejecutado tests."
        return " ".join((tests.get("summary") or "Tests ejecutados").split())[:200]

    def _validar(self, tarea: dict, respuesta: dict, cambios: list[dict]) -> list[dict]:
        """Comprobaciones finales (§35). Cada una con su veredicto y su motivo."""
        p = tarea["payload"]
        comprobaciones = []
        comprobaciones.append(
            {
                "name": f"{tarea.get('agent') or (tarea.get('payload') or {}).get('agent') or 'El agente'} terminó el turno",
                "ok": bool(respuesta.get("ok")),
                "grave": True,
                "detail": (respuesta.get("error") or respuesta.get("reply") or "")[
                    :300
                ],
            }
        )
        esperados = set()
        for paso in (p.get("plan") or {}).get("pasos") or []:
            for ruta in paso.get("archivos") or []:
                esperados.add(str(ruta).lower())
        tocados = {str(c["path"]).lower() for c in cambios}
        faltan = sorted(
            ruta
            for ruta in esperados
            if ruta not in tocados
            and os.path.basename(ruta).lower()
            not in {os.path.basename(t).lower() for t in tocados}
        )[:6]
        comprobaciones.append(
            {
                "name": "Ficheros previstos en el plan",
                "ok": (not esperados) or not faltan,
                "grave": bool(faltan) and not cambios,
                "detail": (
                    "Todos los ficheros previstos aparecen en los cambios."
                    if not faltan
                    else "El plan mencionaba: " + ", ".join(faltan)
                ),
            }
        )
        tests = p.get("tests") or {}
        # Solo se exigen si el plan los prevé: una página suelta no los lleva.
        previstos = bool((p.get("plan") or {}).get("tests"))
        comprobaciones.append(
            {
                "name": "Tests ejecutados",
                "ok": bool(tests.get("ran")) or not previstos,
                "grave": False,
                "detail": self._texto_tests(tests)
                if previstos or tests.get("ran")
                else "El plan no preveía tests.",
            }
        )
        errores = [h for h in p.get("tools_used", []) if h.get("status") == "error"]
        comprobaciones.append(
            {
                "name": "Errores de herramientas",
                "ok": not errores,
                "grave": False,
                "detail": (
                    "Ninguna herramienta falló."
                    if not errores
                    else f"{len(errores)} llamadas fallaron: "
                    + "; ".join(f"{h['name']}: {h['detail'][:80]}" for h in errores[:3])
                ),
            }
        )
        scan = (p.get("analysis") or {}).get("scan") or {}
        git = scan.get("git") or {}
        comprobaciones.append(
            {
                "name": "Estado de Git",
                "ok": True,
                "grave": False,
                "detail": (
                    f"Rama {git.get('branch')} con {len(cambios)} ficheros tocados por OpenCode."
                    if git.get("repo")
                    else "La carpeta no está en Git: no hay vuelta atrás automática."
                ),
            }
        )
        servicios = [
            c
            for c in cambios
            if any(
                s in str(c["path"]).lower()
                for s in ("docker", "compose", ".env", "config", "service", "systemd")
            )
        ]
        comprobaciones.append(
            {
                "name": "Servicios afectados",
                "ok": True,
                "grave": False,
                "detail": (
                    "Ningún fichero de configuración o servicio tocado."
                    if not servicios
                    else "Ha tocado ficheros de servicio: "
                    + ", ".join(c["path"] for c in servicios[:4])
                    + ". Puede hacer falta reiniciar algo: JARVIS no lo hace sin permiso."
                ),
            }
        )
        pendientes = [q for q in p.get("questions", []) if q.get("status") == "pending"]
        comprobaciones.append(
            {
                "name": "Preguntas respondidas",
                "ok": not pendientes,
                "grave": False,
                "detail": (
                    "Ninguna pregunta sin responder."
                    if not pendientes
                    else f"{len(pendientes)} preguntas siguen esperando respuesta."
                ),
            }
        )
        return comprobaciones

    def _finalizar(
        self, tarea: dict, adaptador: oc.OpenCodeAdapter, respuesta: dict
    ) -> None:
        p = tarea["payload"]
        cambios = adaptador.get_changes() or p.get("changes", [])
        if cambios:
            p["changes"] = cambios
        p["opencode"] = {
            **(p.get("opencode") or {}),
            "session_id": adaptador.session_id,
        }
        texto_final = respuesta.get("reply") or ""
        p["final_message"] = texto_final[:4000]
        comprobaciones = self._validar(tarea, respuesta, cambios)
        fallos = [c for c in comprobaciones if not c["ok"] and c["grave"]]
        avisos = [c for c in comprobaciones if not c["ok"] and not c["grave"]]
        if respuesta.get("ok") is False or fallos:
            resultado = "failed"
        elif avisos:
            resultado = "completed_with_warnings"
        else:
            resultado = "completed"

        # "Completada" sin haber tocado un fichero no es completada. Pasa
        # cuando OpenCode acepta el trabajo y no tiene con qué ejecutarlo: en
        # el contenedor se comprobó que no hay NI UN proveedor configurado, así
        # que acepta el encargo, no hace nada y devuelve vacío. Decir
        # "Implementación completada" con cero ficheros es mentarle al señor
        # sobre lo único que ha pedido.
        sin_hacer = not cambios and not (texto_final or "").strip()
        atascada = bool(p.get("atascada"))
        sin_presupuesto = bool(p.get("presupuesto_agotado"))
        # OJO: hay que mirar TAMBIÉN "completed_with_warnings". Si hay avisos
        # pero ningún fichero, el resultado es "completada con matices" y la
        # tarea se daba por buena igual. Con avisos de por medio la condición
        # de antes no se cumplía y se escapaba.
        if sin_hacer and resultado in ("completed", "completed_with_warnings"):
            resultado = "failed"
            fallos = list(fallos) + [
                {
                    "nombre": "opencode-trabajo",
                    "ok": False,
                    "grave": True,
                    # La clave se llama `detail` y no `detalle` porque es la que
                    # lee `_resumen()`. Con `detalle` salía un `KeyError: 'detail'`
                    # al cerrar, el hilo de la tarea moría y la tarea se quedaba
                    # en RUNNING para siempre sin decir nada. Se vio porque el
                    # vigilante dejó de guardar y el contenedor tenía el
                    # `Exception in thread jarvis-dev-…` enterrado en los logs.
                    "detail": (
                        "OpenCode no ha tocado ningún fichero ni ha contestado nada."
                    ),
                }
            ]
            comprobaciones = comprobaciones + fallos[-1:]

        p["result"] = {
            "status": resultado,
            "checks": comprobaciones,
            "errors": [c for c in fallos],
            "warnings": avisos,
            "final_message": texto_final[:2000],
        }
        p["summary"] = self._resumen(tarea, comprobaciones)
        # El estado con matices existe de verdad: si OpenCode termino pero
        # hay avisos (por ejemplo, no corrio los tests del proyecto), la
        # tarea NO se marca como completada sin mas. Antes se colapsaba a
        # COMPLETED y el "Implementación completada" mentia por omision.
        if resultado == "failed":
            estado = "FAILED"
        elif resultado == "completed_with_warnings":
            estado = "COMPLETED_WITH_WARNINGS"
        else:
            estado = "COMPLETED"
        if sin_presupuesto:
            try:
                from config import Config as _Cfg3

                _mins = float(getattr(_Cfg3, "TAREA_MINUTOS_MAX", 180) or 180)
            except Exception:
                _mins = 180
            mensaje = (
                f"Se acabó el presupuesto ({_mins:g} min), señor: la tarea se "
                "paró sola antes de seguir gastando tiempo. Revise el plan y "
                "reláncela si merece la pena."
            )
        elif atascada:
            mensaje = (
                f"OpenCode se quedó parado: {int(_SIN_PROGRESO // 60)} "
                "minutos sin hacer ni decir nada."
            )
        elif respuesta.get("error"):
            mensaje = f"OpenCode: {respuesta['error']}"
        elif sin_hacer:
            mensaje = "OpenCode terminó sin devolver una respuesta ni generar archivos."
        elif estado == "COMPLETED_WITH_WARNINGS":
            detalle_avisos = "; ".join(
                str(a.get("detail") or a.get("nombre") or "aviso")[:160]
                for a in avisos[:3]
            )
            mensaje = (
                "Implementación terminada con matices, señor: "
                + detalle_avisos
                + (" …" if len(avisos) > 3 else "")
            )
        elif estado == "COMPLETED":
            mensaje = "Implementación completada."
        else:
            mensaje = "OpenCode terminó con problemas: " + "; ".join(
                str(fallo.get("detail") or fallo.get("name") or "sin detalle")
                for fallo in fallos[:3]
            )
        self._set_status(tarea, estado, mensaje)
        # Aviso al móvil al terminar: si el señor no está delante del panel,
        # se entera igual (Discord si hay puente, si no ntfy). Un aviso que
        # falla no rompe el cierre: ya hay demasiadas formas de que un hilo
        # muera aquí como para sumar otra.
        try:
            from orchestrator import inbox as _inbox

            _inbox.notificar(
                f"JARVIS · tarea {estado.lower().replace('_', ' ')}: "
                f"{(tarea.get('idea') or '')[:120]}. {mensaje}"[:400]
            )
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "orchestrator/ejecucion.py.aviso-movil")
        self._publicar(
            "opencode.completed" if estado != "FAILED" else "opencode.error",
            tarea,
            detail=(p["summary"].get("resumen") or "")[:240],
            result=resultado,
        )
        self._publicar(
            "live_task_end",
            tarea,
            task_id=tarea["id"],
            title=(
                "OpenCode · completada"
                if estado == "COMPLETED"
                else (
                    "OpenCode · con matices"
                    if estado == "COMPLETED_WITH_WARNINGS"
                    else (
                        "OpenCode · sin hacer nada"
                        if sin_hacer
                        else "OpenCode · con problemas"
                    )
                )
            ),
            failed=estado == "FAILED",
        )
        # JARVIS lo comunica en el chat: Claude Code ya terminó.
        try:
            ficheros = [str(c.get("path")) for c in (p.get("changes") or []) if c.get("path")]
            if estado == "FAILED":
                aviso = f"La tarea «{(tarea.get('idea') or '')[:80]}» ha fallado, señor: {mensaje}"
            else:
                aviso = (
                    f"Terminado, señor: «{(tarea.get('idea') or '')[:80]}». "
                    + (f"Ficheros: {', '.join(ficheros[:6])}. " if ficheros else "")
                    + (mensaje if estado != "COMPLETED" else "")
                )
            self._publicar("assistant_reply", tarea, text=aviso.strip()[:500])
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "orchestrator/ejecucion.py.aviso-chat")

    def _cerrar_esperas(self, tarea: dict, adaptador: oc.OpenCodeAdapter) -> None:
        """Si ya no queda nada pendiente de esta tarea, sigue trabajando."""
        if tarea["status"] not in ("WAITING_PERMISSION", "WAITING_USER"):
            return
        p = tarea["payload"]
        if any(x.get("status") == "pending" for x in p.get("permissions", [])):
            return
        if any(x.get("status") == "pending" for x in p.get("questions", [])):
            return
        espera = time.time() - (p.get("waiting_since") or time.time())
        detalle = (
            f"Esperó {int(espera // 60)} min {int(espera % 60)} s por tu decisión."
            if espera >= 5
            else "OpenCode sigue trabajando."
        )
        self._set_status(tarea, "RUNNING", detalle)

    def _revisar_preguntas(self, tarea: dict, adaptador: oc.OpenCodeAdapter) -> None:
        pendientes = adaptador.pending_questions()
        p = tarea["payload"]
        for pregunta in pendientes:
            if any(x.get("id") == pregunta["id"] for x in p.get("questions", [])):
                continue
            pregunta["asked_at"] = time.time()
            pregunta["status"] = "pending"
            p.setdefault("questions", []).append(pregunta)
            self._set_status(tarea, "WAITING_USER", "OpenCode necesita una decisión.")
            self._publicar(
                "opencode.question_requested",
                tarea,
                question_id=pregunta["id"],
                question=pregunta.get("question"),
                detail=pregunta.get("question"),
            )
            inbox.notificar(inbox.mensaje_pregunta(tarea, pregunta, len(pendientes)))
        for guardada in p.get("questions", []):
            if guardada.get("status") == "pending" and not any(
                x.get("id") == guardada.get("id") for x in pendientes
            ):
                # Ya no está pendiente en OpenCode: se-answer-ó o se canceló allí.
                guardada["status"] = "respondida"
                guardada["resolved_at"] = time.time()
                if guardada.get("asked_at"):
                    guardada["wait_seconds"] = round(
                        guardada["resolved_at"] - guardada["asked_at"], 1
                    )
        self._cerrar_esperas(tarea, adaptador)

    def _revisar_permisos(self, tarea: dict, adaptador: oc.OpenCodeAdapter) -> None:
        pendientes = adaptador.pending_permissions()
        p = tarea["payload"]
        ids = {str(x.get("id")) for x in pendientes}
        for permiso in pendientes:
            if any(x.get("id") == permiso["id"] for x in p.get("permissions", [])):
                continue
            permiso["requested_at"] = time.time()
            permiso["status"] = "pending"
            p.setdefault("permissions", []).append(permiso)
            self._set_status(
                tarea,
                "WAITING_PERMISSION",
                f"OpenCode pide permiso: {permiso.get('action')}",
            )
            self._publicar(
                "opencode.permission_requested",
                tarea,
                permission_id=permiso["id"],
                action=permiso.get("action"),
                detail=permiso.get("detail") or permiso.get("message"),
            )
            inbox.notificar(inbox.mensaje_permiso(tarea, permiso, len(pendientes)))
            self._auto_aprobar_si_toca(tarea, adaptador, permiso)
        for guardado in p.get("permissions", []):
            if (
                guardado.get("status") == "pending"
                and str(guardado.get("id")) not in ids
            ):
                guardado["status"] = "resuelta"
                guardado["resolved_at"] = time.time()
                if guardado.get("requested_at"):
                    guardado["wait_seconds"] = round(
                        guardado["resolved_at"] - guardado["requested_at"], 1
                    )
                self._publicar(
                    "opencode.permission_resolved",
                    tarea,
                    permission_id=guardado.get("id"),
                    decision=guardado.get("decision", "resuelta"),
                    detail="Permiso resuelto",
                )
        self._cerrar_esperas(tarea, adaptador)

    def _auto_aprobar_si_toca(self, tarea: dict, adaptador, permiso: dict) -> None:
        """Auto-aprueba el permiso si la política del señor lo permite.

        La decisión (qué nivel pasa, cuántos por tarea) vive en
        `debe_auto_aprobar`, que se puede probar sin OpenCode. Aquí solo
        se ejecuta: decisión "once", marca en el historial y aviso.
        """
        p = tarea.get("payload") or {}
        autos = sum(1 for x in p.get("permissions", []) if x.get("auto_aprobado"))
        veredicto = debe_auto_aprobar(str(permiso.get("action") or ""), autos)
        if not veredicto[0]:
            if veredicto[1] == "cupo":
                log.info(
                    "cupo de auto-aprobaciones lleno en %s: %s vuelve a preguntar",
                    tarea.get("id"),
                    permiso.get("id"),
                )
            return
        _politica, nivel = veredicto[1], veredicto[2]
        try:
            res = self.decidir_permiso(tarea["id"], permiso["id"], "once")
        except Exception as exc:
            log.debug("auto-aprobación de %s: %s", permiso.get("id"), exc)
            return
        if res.get("ok"):
            permiso["auto_aprobado"] = True
            permiso["auto_nivel"] = nivel
            self._publicar(
                "opencode.permission_resolved",
                tarea,
                permission_id=permiso.get("id"),
                decision="once",
                detail=(f"Auto-aprobado por política {_politica} (riesgo {nivel})."),
            )
            log.info(
                "auto-aprobado %s en %s (riesgo %s)",
                permiso.get("id"),
                tarea.get("id"),
                nivel,
            )

    def _registrar_test(self, tarea: dict, info: dict, clave: str, parte: dict) -> None:
        """Solo entra aquí lo que OpenCode ha ejecutado de verdad."""
        p = tarea["payload"]
        tests = p.setdefault(
            "tests", {"ran": False, "passed": None, "failed": None, "runs": []}
        )
        ya = next((r for r in tests["runs"] if r.get("key") == clave), None)
        if ya is None:
            # La herramienta se ve por primera vez (normalmente "running"; si
            # el turno va rapido, OpenCode ya la devuelve terminada y tambien
            # cuenta: lo que importa es lo que ha ejecutado de verdad).
            ya = {
                "key": clave,
                "command": info["detail"][:200],
                "started_at": time.time(),
            }
            tests["runs"].append(ya)
            tests["ran"] = True
            if len(tests["runs"]) > 20:
                del tests["runs"][:-20]
            if tarea["status"] not in ("WAITING_PERMISSION", "WAITING_USER"):
                self._set_status(
                    tarea, "TESTING", f"Ejecutando tests: {info['detail'][:120]}"
                )
            self._publicar(
                "opencode.test_started",
                tarea,
                command=info["detail"][:200],
                detail=f"Tests: {info['detail'][:160]}",
            )
        if not ya.get("finished") and info["status"] in ("completed", "error"):
            ya["finished"] = True
            estado = (parte or {}).get("state") or {}
            salida = oc.texto_tool(estado)
            ya["output"] = salida[:4000]
            ya["duration"] = round(time.time() - ya.get("started_at", time.time()), 1)
            for campo in ("passed", "failed", "errors", "skipped"):
                valor = oc.contar_tests(salida).get(campo)
                if valor is not None:
                    tests[campo] = valor
            tests["summary"] = oc.resumen_tests(salida)
            tests["last_command"] = info["detail"][:200]
            if tarea["status"] == "TESTING":
                self._set_status(tarea, "RUNNING", "OpenCode sigue trabajando.")
            self._publicar(
                "opencode.test_finished",
                tarea,
                command=info["detail"][:200],
                detail=tests["summary"] or "Tests terminados.",
                passed=tests.get("passed"),
                failed=tests.get("failed"),
                ok=(info["status"] == "completed"),
            )

    def _nota_herramienta(self, tarea: dict, parte: dict) -> None:
        info = oc.resumir_parte(parte)
        if not info:
            return
        p = tarea["payload"]
        herramientas = p.setdefault("tools_used", [])
        clave = info.get("call") or f"{info['name']}:{info['detail']}"
        previa = next((h for h in herramientas if h.get("key") == clave), None)
        if previa is None:
            herramientas.append(
                {
                    "key": clave,
                    "name": info["name"],
                    "status": info["status"],
                    "detail": info["detail"],
                    "at": time.time(),
                }
            )
            if len(herramientas) > 120:
                del herramientas[:-120]
            self._publicar(
                "opencode.tool_call",
                tarea,
                tool=info["name"],
                status=info["status"],
                detail=info["detail"],
            )
        else:
            previa["status"] = info["status"]
            previa["detail"] = info["detail"]
        p["current_action"] = f"{info['name']}: {info['detail']}"[:240]
        if info["name"] != "bash":
            return
        comando = (info["detail"] or "").lower()
        if oc.es_comando_de_tests(info["detail"]):
            self._registrar_test(tarea, info, clave, parte)
        elif any(c in comando for c in _TEST_CMDS):
            p.setdefault("installed", []).append(info["detail"][:160])

    def _leer_mensajes(self, tarea: dict, adaptador: oc.OpenCodeAdapter) -> None:
        """Traduce los mensajes reales de OpenCode a eventos y a estado."""
        with self._lock:
            vistos = self._vistos.setdefault(tarea["id"], set())
        mensajes = adaptador.get_messages(limit=25)
        p = tarea["payload"]
        for mensaje in reversed(mensajes):
            mid = str(mensaje.get("id") or "")
            if not mid or mid in vistos:
                continue
            vistos.add(mid)
            tipo = str(mensaje.get("type") or "")
            if tipo == "assistant":
                p["current_agent"] = str(mensaje.get("agent") or "OpenCode")[:60]
                for parte in mensaje.get("content") or []:
                    if not isinstance(parte, dict):
                        continue
                    if parte.get("type") == "tool":
                        self._nota_herramienta(tarea, parte)
                    elif (
                        parte.get("type") == "text"
                        and (parte.get("text") or "").strip()
                    ):
                        texto = " ".join(parte["text"].split())
                        p["current_action"] = texto[:240]
                        self._publicar("opencode.output", tarea, detail=texto[:240])
            elif tipo == "user" and (mensaje.get("text") or "").strip():
                p["current_action"] = " ".join(mensaje["text"].split())[:240]
            elif tipo == "idle":
                p["last_outcome"] = str(mensaje.get("outcome") or "")
                if mensaje.get("error"):
                    self._publicar(
                        "opencode.error",
                        tarea,
                        detail=str(
                            (mensaje.get("error") or {}).get("message")
                            or mensaje.get("error")
                        )[:240],
                    )

    def _vigilar(
        self,
        tarea: dict,
        adaptador: oc.OpenCodeAdapter,
        hilo_prompt: threading.Thread,
        cancelar: threading.Event,
    ) -> bool:
        """Bucle de vigilancia: lee la sesion real y refleja lo que pasa.

        Devuelve True si el señor detuvo la tarea a mitad.
        """
        ultimo_guardado = 0.0
        ultimo_cambios = 0.0
        # Cualquier señal de vida (un mensaje nuevo, un fichero escrito, una
        # pregunta) postpone el reloj de estancamiento. Ver `_SIN_PROGRESO`.
        inicio_turno = time.time()
        ultimo_movimiento = inicio_turno
        p = tarea["payload"]
        for marca in ("presupuesto_agotado", "atascada", "atascada_desde"):
            p.pop(marca, None)
        while True:
            if cancelar.is_set():
                return True

            # Cada lectura va por separado. Antes estaban todas juntas en un
            # `try` común, y eso rompía el reloj de estancamiento en los dos
            # sentidos: si una fallaba, se saltaba la cuenta del movimiento
            # (una tarea que trabajaba bien acababa dada por muerta) y si no
            # fallaba, la comprobación entera quedaba dentro del `try`
            # (una tarea muerta no se daba por muerta nunca). Las dos cosas se
            # vieron en la prueba de atascamiento.
            try:
                antes = len(self._vistos.get(tarea["id"], ()))
                self._leer_mensajes(tarea, adaptador)
            except Exception as exc:
                log.debug("mensajes de %s: %s", tarea["id"], exc)
            try:
                self._revisar_permisos(tarea, adaptador)
            except Exception as exc:
                log.debug("permisos de %s: %s", tarea["id"], exc)
            try:
                self._revisar_preguntas(tarea, adaptador)
            except Exception as exc:
                log.debug("preguntas de %s: %s", tarea["id"], exc)

            ahora = time.time()
            if len(self._vistos.get(tarea["id"], ())) != antes:
                ultimo_movimiento = ahora

            try:
                if ahora - ultimo_cambios > _CAMBIOS:
                    cambios = adaptador.get_changes()
                    previos = len(p.get("changes") or [])
                    if cambios:
                        ultimo_cambios = ahora
                        if len(cambios) != previos:
                            ultimo_movimiento = ahora
                        p["changes"] = cambios
                        self._publicar(
                            "opencode.file_changed",
                            tarea,
                            detail=", ".join(
                                f"{c['mark']} {c['path']}" for c in cambios[:4]
                            ),
                        )
                if ahora - ultimo_guardado > _GUARDAR:
                    ultimo_guardado = ahora
                    self._guardar(tarea)
            except Exception as exc:
                log.debug("vigilancia de %s: %s", tarea["id"], exc)

            # Presupuesto de tiempo: una autonomía sin techo no es autonomía.
            # Va fuera de los `try` como el reloj de estancamiento: siempre.
            try:
                from config import Config as _Cfg2

                tope_min = float(getattr(_Cfg2, "TAREA_MINUTOS_MAX", 180) or 180)
            except Exception:
                tope_min = 180
            if tope_min > 0 and ahora - inicio_turno > tope_min * 60:
                p["presupuesto_agotado"] = True
                self._publicar(
                    "opencode.error",
                    tarea,
                    detail=(
                        f"Presupuesto agotado: {tope_min:g} min. "
                        "Solicitando la interrupcion del turno."
                    ),
                )
                log.warning(
                    "tarea %s supera %s min: se para por presupuesto",
                    tarea["id"],
                    tope_min,
                )
                return False

            # El reloj de estancamiento va FUERA de los `try`: tiene que
            # comprobarlo siempre, aunque todo lo de arriba falle.
            if time.time() - ultimo_movimiento > _SIN_PROGRESO:
                p["atascada"] = True
                p["atascada_desde"] = ultimo_movimiento
                self._publicar(
                    "opencode.error",
                    tarea,
                    detail=(
                        f"OpenCode lleva {int(_SIN_PROGRESO // 60)} minutos "
                        "sin hacer ni decir nada. Se da la tarea por parada."
                    ),
                )
                log.warning(
                    "el turno de %s lleva %.0f s sin movimiento: se solicita la interrupcion",
                    tarea["id"],
                    time.time() - ultimo_movimiento,
                )
                return False
            if not hilo_prompt.is_alive():
                return False
            time.sleep(_POLL)

    def _ejecutar(
        self, tarea: dict, prompt: str, reanudar: bool, cancelar: threading.Event
    ) -> None:
        task_id = tarea["id"]
        adaptador = self._adaptadores.get(task_id)
        if adaptador is None:
            adaptador = oc.OpenCodeAdapter(
                emit=lambda evento, t=tarea: self._publicar(
                    evento["type"],
                    t,
                    **{k: v for k, v in evento.items() if k not in ("type", "at")},
                )
            )
            with self._lock:
                self._adaptadores[task_id] = adaptador
        self._set_status(
            tarea,
            "STARTING_OPENCODE",
            f"Abriendo sesión de {getattr(adaptador, 'nombre_motor', 'OpenCode')}…"
            if not reanudar
            else f"Recuperando la sesión de {getattr(adaptador, 'nombre_motor', 'OpenCode')}…",
        )
        arranque = (
            adaptador.attach(tarea["opencode_session_id"], tarea["project_path"])
            if reanudar and tarea.get("opencode_session_id")
            else adaptador.start(
                tarea["project_path"],
                title=tarea["idea"][:100],
                model=tarea.get("opencode_model", ""),
                agent=tarea.get("opencode_agent", ""),
            )
        )
        if not arranque.get("ok"):
            if reanudar:
                log.info(
                    "no se pudo continuar la sesión %s: %s",
                    tarea.get("opencode_session_id"),
                    arranque.get("error"),
                )
                arranque = adaptador.start(
                    tarea["project_path"],
                    title=tarea["idea"][:100],
                    model=tarea.get("opencode_model", ""),
                    agent=tarea.get("opencode_agent", ""),
                )
                if arranque.get("ok"):
                    tarea["payload"]["revisions"].append(
                        {
                            "at": time.time(),
                            "note": "La sesión anterior ya no existía; "
                            "se abrió una nueva con el mismo prompt.",
                        }
                    )
            if not arranque.get("ok"):
                self._fallo(tarea, arranque.get("error", "No se pudo abrir OpenCode."))
                self._cerrar(tarea)
                return
        tarea["opencode_session_id"] = adaptador.session_id
        tarea["payload"]["opencode"] = {
            "url": arranque.get("url", ""),
            "source": arranque.get("source", ""),
            "session_id": adaptador.session_id,
            "workspace": tarea["project_path"],
        }
        self._guardar(tarea)
        self._set_status(tarea, "RUNNING", f"{getattr(adaptador, 'nombre_motor', 'OpenCode')} está trabajando.")

        respuesta: dict = {}

        def _mandar() -> None:
            respuesta.update(adaptador.send_prompt(prompt, stop_event=cancelar))

        hilo_prompt = threading.Thread(
            target=_mandar, daemon=True, name=f"oc-prompt-{task_id}"
        )
        hilo_prompt.start()
        cancelada = self._vigilar(tarea, adaptador, hilo_prompt, cancelar)
        if cancelada:
            # El señor la detuvo: la tarea ya esta en CANCELLED y explicada.
            # Validar "el resultado" aqui seria tellar algo que no ha pasado.
            # Se remata el proceso por si el evento llego por otro camino que
            # no paso por `cancelar()` (que ya hace su propio pause).
            try:
                adaptador.pause()
            except Exception as exc:
                log.debug("pause tras cancelar %s: %s", task_id, exc)
            hilo_prompt.join(timeout=15)
            self._publicar(
                "opencode.stopped",
                tarea,
                detail="Detenida por el usuario. Lo ya escrito se queda.",
            )
            self._cerrar(tarea)
            return
        if tarea["payload"].get("presupuesto_agotado") or tarea["payload"].get(
            "atascada"
        ):
            detener = (
                "El turno superó su límite. Solicitando la interrupción a OpenCode."
            )
            self._set_status(tarea, "RUNNING", detener)
            while True:
                try:
                    parada = adaptador.pause()
                except Exception as exc:
                    log.warning("No se pudo interrumpir %s: %s", task_id, exc)
                    parada = {}
                hilo_prompt.join(timeout=5)
                if parada.get("ok") and not hilo_prompt.is_alive():
                    break
                if cancelar.wait(5):
                    return
            respuesta["ok"] = False
        else:
            hilo_prompt.join()
        # Ultima lectura: el turno se cierra con sus ultimas llamadas a
        # herramientas y con la salida de los tests, y llegan justo al final.
        try:
            self._leer_mensajes(tarea, adaptador)
            self._revisar_permisos(tarea, adaptador)
            self._revisar_preguntas(tarea, adaptador)
        except Exception as exc:
            log.debug("lectura final de %s: %s", tarea["id"], exc)
        self._finalizar(tarea, adaptador, respuesta)
        self._cerrar(tarea)

    def _lanzar(self, tarea: dict, prompt: str, reanudar: bool) -> None:
        evento = threading.Event()
        with self._lock:
            self._cancelar[tarea["id"]] = evento
            self._vistos[tarea["id"]] = set()
        if tarea.get("finished_at"):
            self._publicar(
                "live_task_start",
                tarea,
                task_id=tarea["id"],
                title=f"OpenCode · {tarea['idea'][:80]}",
                message=tarea["idea"],
                description="Desarrollo con OpenCode",
            )
        tarea["finished_at"] = None
        hilo = threading.Thread(
            target=self._ejecutar,
            args=(tarea, prompt, reanudar, evento),
            daemon=True,
            name=f"jarvis-dev-{tarea['id']}",
        )
        with self._lock:
            self._hilos[tarea["id"]] = hilo
        self._publicar(
            "opencode.starting",
            tarea,
            detail=(
                "Continuando la sesión " + (tarea.get("opencode_session_id") or "")
                if reanudar
                else "Abriendo sesión de OpenCode"
            ),
        )
        hilo.start()
