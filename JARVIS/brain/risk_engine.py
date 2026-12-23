"""Permission & Risk Engine (sección 6 de la especificación).

- Ninguna acción se ejecuta directo desde el LLM: siempre pasa por el Tool
  Manager, que consulta a este motor.
- Auditoría de todo lo ejecutado, sin excepción.
- Las acciones "sensibles" requieren confirmación por voz Y popup (doble canal)
  con un timeout configurable (30s por defecto).
"""

import asyncio
import logging
import threading
import time
import uuid
from collections.abc import Awaitable, Callable

from memory import sqlite_store as db

log = logging.getLogger("risk_engine")

# Los cuatro niveles que pide el diseño (LOW/MEDIUM/HIGH/CRITICAL). `sensitive`
# se conserva porque hay herramientas ya etiquetadas asi y quitarlo las dejaria
# con un nivel que el motor no reconoce; se trata como synonym de `high`.
RISK_LEVELS = ("low", "medium", "high", "critical", "sensitive")

SINONIMOS_NIVEL = {"sensitive": "high"}

# Lo que NO se puede deshacer o afecta al equipo entero. No basta con pedir
# confirmacion: estas nunca se ejecutan sin que el senor lo diga, y se avisa
# aunque la herramienta venga marcada como de riesgo bajo.
CRITICAL_KEYWORDS = (
    "desinstalar",
    "uninstall",
    "formatear",
    "format",
    "borrar_disco",
    "wipe",
    "apagar_equipo",
    "shutdown_hard",
    "cambio_de_red",
    "desactivar_seguridad",
    "firewall_off",
    "borrar_todo",
    "drop_table",
    "rm_rf",
)

HIGH_KEYWORDS = (
    "delete",
    "remove",
    "borrar",
    "eliminar",
    "shutdown",
    "apagar",
    "restart",
    "reboot",
    "suspend",
    "hibernate",
    "kill",
    "matar",
    "wifi_off",
    "firewall",
    "netsh",
    # Los mismos verbos, en espanol. Antes `reiniciar_sistema`
    # se clasificaba como "low" porque la lista solo miraba en
    # ingles, y `instalar_programa` como "low" tambien.
    "reiniciar",
    "reinicio",
    "reboot_",
    "apagar_",
    "encender",
    "instalar",
    "instalacion",
    "desinstalar",
    "descargar",
    "download",
    "abrir_",
    "open_",
    "abrir",
    "open",
    "enviar",
    "send_",
    "ejecutar",
    "execute_",
    "run_",
    "crear_",
    "create_",
    "programar",
    "schedule",
)

SENSITIVE_KEYWORDS = HIGH_KEYWORDS  # se mantiene el nombre por compatibilidad

MEDIUM_KEYWORDS = (
    "volume",
    "volumen",
    "media",
    "spotify_play",
    "spotify_pause",
    "window_",
    "minimizar",
    "maximizar",
    "cerrar_ventana",
)


def classify(action_type: str) -> str:
    """Nivel de riesgo de una acción, por heurística si no viene etiquetada.

    El orden importa: se mira primero lo CRITICO (que no depende del nombre
    de la herramienta sino de lo que hace), luego MEDIUM, y despues HIGH.
    """
    # «opencode» contiene «open»: sin quitarlo, hasta mirar el estado de una
    # tarea era de riesgo alto y pedía confirmación.
    a = action_type.lower().replace("opencode", "")
    if any(k in a for k in CRITICAL_KEYWORDS):
        return "critical"
    if any(k in a for k in MEDIUM_KEYWORDS):
        return "medium"
    if any(k in a for k in HIGH_KEYWORDS):
        return "high"
    return "low"


_ORDEN_NIVEL = ("low", "medium", "high", "critical")


def _mas_alto(a: str, b: str) -> str:
    """El nivel mas peligroso de los dos.

    `sensitive` es sinonimo de `high` (RISK_LEVELS lo conserva), asi que se
    traduce antes de comparar.
    """
    a = SINONIMOS_NIVEL.get(a, a)
    b = SINONIMOS_NIVEL.get(b, b)
    ia = _ORDEN_NIVEL.index(a) if a in _ORDEN_NIVEL else 0
    ib = _ORDEN_NIVEL.index(b) if b in _ORDEN_NIVEL else 0
    return a if ia >= ib else b


# Palabras que jamas se pueden dejar como ambito concedido. Son acciones
# que no se "autorizan de una vez": se ejecutan o no se ejecutan, previa
# confirmacion del senor en ese momento concreto.
AMBITOS_PROHIBIDOS = (
    "desinstalar",
    "uninstall",
    "formatear",
    "format",
    "borrar_disco",
    "wipe",
    "apagar_equipo",
    "shutdown",
    "cambio_de_red",
    "desactivar_seguridad",
    "firewall",
    "borrar_todo",
    "drop_table",
    "rm_rf",
    "docker_rm",
    "docker_rmi",
    "rm_rf",
    "disk_format",
    "wipe_disk",
)


def puede_concederse(alcance: str) -> dict:
    """Se puede dejar este ambito concedido y recordable?

    {"ok": bool, "nivel": str, "error": str}
    """
    a = (alcance or "").strip().lower()
    if not a:
        return {"ok": False, "nivel": "low", "error": "Falta el alcance."}
    for palabra in AMBITOS_PROHIBIDOS:
        if palabra in a:
            return {
                "ok": False,
                "nivel": "critical",
                "error": f"Ese ambito ({a}) no se puede dejar concedido: "
                "son acciones que se piden una a una.",
            }
    nivel = classify(a)
    if nivel in ("critical", "high"):
        return {
            "ok": False,
            "nivel": nivel,
            "error": f"Ese ambito ({a}) es de riesgo {nivel} y no se "
            "puede dejar concedido de antemano.",
        }
    return {"ok": True, "nivel": nivel, "error": ""}


def normalizar_nivel(nivel: str) -> str:
    """Deja el nivel en uno de los cuatro canónicos."""
    n = (nivel or "low").strip().lower()
    return SINONIMOS_NIVEL.get(n, n if n in RISK_LEVELS else "low")


class PendingConfirmation:
    """Representa una confirmación pendiente con timeout."""

    def __init__(
        self,
        action_id: str,
        description: str,
        timeout_seconds: int,
        cancel_callback: Callable[[], Awaitable[None]] | None = None,
        tool_name: str = "",
    ):
        self.action_id = action_id
        self.description = description
        self.timeout_seconds = timeout_seconds
        self.created_at = time.monotonic()
        self.cancel_callback = cancel_callback
        # El nombre de la herramienta que se quiere ejecutar. Sin esto, cuando
        # el señor dice «permite siempre» no se sabe qué ámbito hay que dejar
        # concedido, y lo único que se puede hacer es resolver esta vez.
        self.tool_name = tool_name
        self.result: bool | None = None
        self._loop = asyncio.get_running_loop()
        self._event = asyncio.Event()

    def set_result(self, approved: bool) -> None:
        self.result = approved
        self._loop.call_soon_threadsafe(self._event.set)

    async def wait(self) -> bool:
        try:
            await asyncio.wait_for(self._event.wait(), timeout=self.timeout_seconds)
        except TimeoutError:
            if self.result is None and self.cancel_callback is not None:
                try:
                    await self.cancel_callback()
                except Exception as e:
                    log.warning("cancel_callback falló: %s", e)
        return bool(self.result)


class RiskEngine:
    """Gestiona la puerta de seguridad: espera confirmación o ejecuta directo."""

    def __init__(
        self, emit, confirmation_timeout: int | None = None, session_id: str = ""
    ):
        """emit(ws_message: dict) → envía mensajes al app."""
        self.emit = emit
        self.timeout = confirmation_timeout or 30
        # La sesión de JARVIS. Las autorizaciones de sesión solo valen dentro de
        # ella: al reiniciar el proceso se genera otra y las anteriores dejan de
        # contar, que es justo lo que evita que "acuerdos" sobrevivan a un
        # reinicio sin que nadie los haya vuelto a dar.
        import os as _os
        import uuid as _uuid

        self.session_id = (
            session_id or _os.environ.get("JARVIS_SESSION_ID") or _uuid.uuid4().hex[:12]
        )
        self._pending: dict[str, PendingConfirmation] = {}
        self._pending_lock = threading.RLock()

    async def check(self, tool: dict, params: dict) -> bool:
        """True → ejecutar. False → no ejecutar.

        Riesgo low      → ejecuta sin pedir nada.
        Riesgo medium   → ejecuta (se registra en auditoría con confirmed=None).
        Riesgo high     → pide confirmación (voz + popup), timeout 30s.
                          'sensitive' es el mismo nivel con otro nombre.
        Riesgo critical → NUNCA se ejecuta automáticamente: pide confirmación y
                          avisa por el bus como incidente, porque es de las que
                          no tienen vuelta atrás.
        """
        name = tool.get("name", "?")
        # Auto-aprobacion de sesion: si el ToolManager ya marco esta herramienta
        # como aprobada en esta sesion (herramientas de _MURO_SESION que ya se
        # usaron al menos una vez), se ejecuta directo sin volver a preguntar.
        # Esto da autonomia real dentro de la sesion sin dejar la puerta abierta
        # permanentemente.
        if tool.get("auto_approved"):
            db.add_audit(name, params, "low", True, "success", "auto-sesion")
            return True

        # El nivel declarado por la herramienta Y el que se deduce del nombre.
        # Antes solo se usaba el declarado, y como las 133 herramientas lo
        # declaran, `classify()` era codigo muerto y `CRITICAL_KEYWORDS` no
        # protegia nada. Ahora se queda con EL MAS ALTO de los dos: una
        # herramienta que se diga `low` pero que se llame `desinstalar_*` es
        # critica, aunque su etiqueta diga otra cosa.
        declarado = normalizar_nivel(tool.get("risk_level") or "low")
        deducido = classify(name)
        riesgo = _mas_alto(declarado, deducido)
        risk = riesgo
        if risk not in RISK_LEVELS:
            risk = "medium"
        # El Decision Engine traduce nivel → política. Aquí no se decide nada
        # nuevo: se pregunta a la pieza que traduce, y si algún día no está,
        # se aplica la regla de siempre (preguntar cuando el riesgo es alto).
        try:
            import decision_engine as _de

            _politica = _de.decidir(risk, contexto=name)
        except Exception as _e:
            log.debug("Decision Engine no disponible, se aplica la regla base: %s", _e)
            _politica = {
                "decision": "USER_APPROVAL"
                if risk in ("high", "critical")
                else ("LOW_RISK" if risk == "medium" else "AUTONOMOUS"),
                "requiere_confirmacion": risk in ("high", "critical"),
                "nivel": risk,
                "motivo": "regla base del Risk Engine",
            }

        requires = tool.get("requires_confirmation", False) or bool(
            _politica["requiere_confirmacion"]
        )
        if risk == "critical":
            self.emit(
                {
                    "type": "incident.created",
                    "severity": "high",
                    "source": "risk_engine",
                    "description": f"Acción crítica preparada: {name}",
                    "action": name,
                    "decision": _politica["decision"],
                    "motivo": _politica["motivo"],
                }
            )

        # Antes de preguntar, se mira si el señor ya lo autorizó para esta categoría
        # exacta (FASE 7). El alcance es la herramienta con su tipo de
        # operación: una autorización NO se amplía sola a otra herramienta.
        if requires:
            try:
                import authz as _authz

                alcance = tool.get("scope") or f"{name}"
                previa = _authz.esta_autorizado(alcance, session_id=self.session_id)
                if previa.get("ok") and risk != "critical":
                    # Las críticas nunca se recordan, ni siquiera si alguien lo
                    # pidió: se comprueba en _authz.concede(), y aquí se
                    # repite a propósito para que quede claro en el código.
                    db.add_audit(
                        name,
                        params,
                        risk,
                        True,
                        "success",
                        f"autorizado:{previa.get('decision')}",
                    )
                    self.emit(
                        {
                            "type": "authz.applied",
                            "action": name,
                            "scope": alcance,
                            "decision": previa.get("decision"),
                        }
                    )
                    return True
                if not previa.get("ok") and "denegada" in str(previa.get("motivo")):
                    db.add_audit(
                        name, params, risk, False, "cancelled", "denegado previamente"
                    )
                    return False
            except Exception as _e:
                log.debug("memoria de autorizaciones no disponible: %s", _e)

        if not requires:
            db.add_audit(name, params, risk, None, "success", "auto")
            return True

        action_id = uuid.uuid4().hex[:8]
        description = tool.get("confirm_text", "").format(**params) or (
            f"Voy a ejecutar: {name} ({params}). ¿Confirma?"
        )

        pending = PendingConfirmation(
            action_id, description, self.timeout, tool_name=name
        )
        with self._pending_lock:
            self._pending[action_id] = pending

        # Doble canal: popup en la app (esta emit) + anuncio por voz (en main.py).
        self.emit(
            {
                "type": "confirmation_request",
                "action_id": action_id,
                "description": description,
                "timeout_seconds": self.timeout,
            }
        )
        log.info("Confirmación requerida para %s (%s)", name, action_id)

        approved = await pending.wait()
        with self._pending_lock:
            self._pending.pop(action_id, None)

        if approved:
            db.add_audit(name, params, risk, True, "success", "confirmado por usuario")
        else:
            if pending.result is None:
                db.add_audit(
                    name, params, risk, False, "timeout", "sin respuesta en 30s"
                )
            else:
                db.add_audit(name, params, risk, False, "cancelled", "usuario denegó")
        return approved

    def resolve(self, action_id: str, approved: bool) -> bool:
        with self._pending_lock:
            p = self._pending.get(action_id)
            if (
                not p
                or p.result is not None
                or time.monotonic() >= p.created_at + p.timeout_seconds
            ):
                return False
            p.set_result(approved)
            return True
