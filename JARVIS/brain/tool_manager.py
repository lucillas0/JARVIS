"""Tool Manager (sección 12.3 de la especificación).

El LLM nunca llama a un handler directo: propone {"tool": ..., "parameters": {...}},
el orchestrator valida contra el Risk Engine, y solo entonces se ejecuta.
"""

import asyncio
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from typing import ClassVar

from risk_engine import RiskEngine

log = logging.getLogger("tool_manager")


def _limite_herramientas() -> int:
    """Llamadas por minuto y herramienta (0 = sin limite)."""
    try:
        return max(
            0,
            int((os.environ.get("JARVIS_TOOL_RATELIMIT", "") or "60").strip() or "60"),
        )
    except (TypeError, ValueError):
        return 60


# Herramientas que se describen siempre, las de un solo uso, y el conjunto de
# nombres que se usan como base para la eleccion por relevancia.
_TRABAJO_UNA_VEZ: set = set()


# Palabras que no dicen nada de qué herramienta hace falta. Sin esta lista, un
# «que» o un «para» daba por relevantes 76 herramientas y el prompt se comía el
# límite de tokens por minuto del proveedor.
_VACIAS = frozenset(
    "que como para una uno unos unas los las del con por sin sobre mas muy pero "
    "este esta esto ese esa eso esos esas estos estas hay fue son ser sus mis tus "
    "donde cuando cuanto quien cual porque puedes puede quiero quieres necesito "
    "dime haz hazme dame favor senor jarvis hoy ayer tengo tiene sirve explica "
    "explicame algo todo toda todos nada bien ahora luego".split()
)
# Cuántas herramientas, además de las de siempre, van con su descripción entera.
_MAX_DESCRITAS = 12


def _raices(texto: str) -> set:
    """Raíces de 5 letras: «borrar» y «borra», «archivo» y «archivos» casan."""
    return {p[:5] for p in _norm_tokens(texto) if p not in _VACIAS}


def _norm_tokens(texto: str) -> list:
    """Palabras de un texto, sin tildes, para ver si encaja con la peticion."""
    import re
    import unicodedata as _ud

    t = _ud.normalize("NFKD", (texto or "").lower())
    t = "".join(c for c in t if not _ud.combining(c))
    return [p for p in re.findall(r"[a-z0-9]{3,}", t)]


class ToolManager:
    # ------------------------------------------------------------------ #
    # El muro: lo que toca el exterior SIEMPRE pide permiso
    # ------------------------------------------------------------------ #
    #
    # Antes cada herramienta decia su propio nivel de riesgo, y se dejaron
    # en "low" ocho que no lo son: `open_app`, `open_file`, `open_browser`,
    # `open_url`, `vbox_start`, `vbox_stop`, `campus_open` y
    # `schedule_task`. Medido: 133 herramientas, 74 en "low" y 47 en
    # "medium", y esas ocho se ejecutaban sin preguntar NADA.
    #
    # Por que es un agujero de verdad: son justo las que una inyeccion de
    # prompt querria usar ("abre este ejecutable", "programa esto para
    # dentro de una hora"). Y son visibles: abren una ventana en la mesa
    # del señor.
    #
    # El muro se aplica AL REGISTRAR, no en cada llamada: asi una
    # herramienta nueva (incluida una que crie la autocorreccion) no puede
    # colarse por debajo. El nombre manda.
    #
    # Dos niveles:
    #   * _MURO_SEMPRE: herramientas que SIEMPRE piden confirmacion. Son
    #     acciones destructivas o que afectan al equipo entero. Nunca se
    #     auto-ejecutan.
    #   * _MURO_SESION: herramientas que piden confirmacion UNA VEZ por
    #     sesion. Despues de la primera aprobacion, pueden auto-ejecutarse
    #     acciones similares en la misma sesion (hasta que JARVIS se cierre).
    #     Esto da autonomia real sin dejar la puerta abierta permanentemente.
    _MURO_SEMPRE = (
        # Acciones destructivas o de efecto irreversible
        "uninstall_program",
        "pip_install",
        "npm_install",
        "run_command",
        "exec_command",
        "run_shell",
        "execute_command",
        "transfer_money",
        "make_payment",
        "vbox_stop",
        "vbox_create",
        "schedule_task",
        "create_task",
        "create_reminder",
        "set_alarm",
        "create_calendar_event",
        "add_calendar_event",
        "take_photo",
        "capture_screen",
        "start_recording",
    )
    # Pueden auto-ejecutarse tras una aprobacion previa en la sesion actual.
    _MURO_SESION = (
        # Abrir cosas en la maquina del señor
        "open_app",
        "open_file",
        "open_browser",
        "open_url",
        "open_folder",
        "open_folder_in_explorer",
        "campus_open",
        "launch_app",
        "abrir",
        # Mandar y recibir cosas
        "download_file",
        "download_image",
        "send_email",
        "send_message",
        "send_whatsapp",
        "send_discord",
        "ssh_exec",
        "ssh_upload",
        "ssh_download",
        "vbox_exec",
        "vbox_write_file",
        "vbox_start",
        # Instalaciones de bajo impacto
        "install_program",
    )
    _MURO_NIVEL = "medium"

    def __init__(self, risk_engine: RiskEngine):
        self.risk = risk_engine
        self._registry: dict[str, dict] = {}
        self._no_disponibles: list[dict] = []
        # Herramientas de _MURO_SESION que ya fueron aprobadas al menos una vez
        # en esta sesion. Al cerrar el proceso, se vacia: nada queda concedido
        # de forma permanente.
        self._sesion_aprobadas: set[str] = set()
        # Ventanas deslizantes para el limite por herramienta: nombre ->
        # marcas de tiempo (monotonico) de las ultimas llamadas.
        self._ventanas: dict[str, deque] = {}
        self._register_defaults()

    def _pasa_limite(self, nombre: str) -> str:
        """Ventana deslizante de 60 s por herramienta. Devuelve "" o motivo."""
        limite = _limite_herramientas()
        if limite <= 0 or not nombre:
            return ""
        ahora = time.monotonic()
        q = self._ventanas.get(nombre)
        if q is None:
            q = deque()
            self._ventanas[nombre] = q
        while q and ahora - q[0] > 60.0:
            q.popleft()
        if len(q) >= limite:
            return (
                f"limite de {limite} llamadas/minuto para {nombre}: "
                f"espera unos segundos"
            )
        q.append(ahora)
        if len(self._ventanas) > 400:
            # Poda: fuera la herramienta con la llamada mas antigua.
            vieja = min(
                self._ventanas,
                key=lambda k: (
                    self._ventanas[k][0] if self._ventanas[k] else float("inf")
                ),
            )
            self._ventanas.pop(vieja, None)
        return ""

    def _pasa_el_muro(self, tool: dict) -> dict:
        """Si la herramienta toca el exterior, tiene que pedir permiso.

        Se corrige aqui y no en el sitio donde se declara, para que el
        motivo quede en UN solo sitio y no se dependa de que cada autor
        se acuerde.
        """
        nombre = str(tool.get("name") or "")
        if not nombre:
            return tool
        # Si la heuristica dice que es de riesgo alto, la tiene que ser.
        # Esto pilla las herramientas que no estan en la lista escrita
        # pero que su nombre dice lo que dice.
        try:
            from risk_engine import classify as _clasificar

            if _clasificar(nombre) in ("high", "critical"):
                tool["requires_confirmation"] = True
                tool.setdefault(
                    "confirm_text",
                    f"El señor va a confirmar: {nombre.replace('_', ' ')}",
                )
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "tool_manager.py.modulo")
        if nombre in self._MURO_SEMPRE:
            # Siempre pedir confirmacion: acciones destructivas o irreversibles
            nivel = str(tool.get("risk_level", "low")).lower()
            if nivel in ("low", "medium"):
                tool["risk_level"] = "high"
            tool["requires_confirmation"] = True
            tool.setdefault(
                "confirm_text", f"El señor va a confirmar: {nombre.replace('_', ' ')}"
            )
        elif nombre in self._MURO_SESION:
            # Pedir confirmacion la primera vez en cada sesion; despues,
            # se auto-ejecuta hasta que JARVIS se cierre.
            nivel = str(tool.get("risk_level", "low")).lower()
            if nivel in ("low",):
                tool["risk_level"] = self._MURO_NIVEL
            tool["requires_confirmation"] = True
            tool.setdefault(
                "confirm_text", f"El señor va a confirmar: {nombre.replace('_', ' ')}"
            )
        return tool

    def register(self, tool: dict) -> None:
        """tool = {"name","risk_level","requires_confirmation","parameters",
                  "confirm_text","handler"}

        Las que no pueden funcionar en este sistema se registran igualmente,
        para que /api/tools no cambie de forma entre el escritorio y un NAS,
        pero se marcan. El modelo las ve en el catalogo y no las prueba.
        """
        self._registry[tool["name"]] = self._pasa_el_muro(tool)

    # Herramientas que en Linux no tienen sentido: dependen de la API de
    # Windows, de VirtualBox o de un escritorio. NO son peso muerto en el
    # escritorio, asi que no se quitan: se declaran para que el router sepa
    # que estan ahi pero que no puede pasar el rato llamando a algo que
    # siempre va a fallar.
    #
    # Verificado dentro del contenedor, no de memoria: son 14 de 109. Las
    # otras 95 contestan con elegancia ("Campus sin credenciales", "no hay
    # telefonopaired") y no molestan.
    _SOLO_WINDOWS: ClassVar[set] = {
        # Gestion de ventanas: la hace la API de Windows, no hay equivalente.
        "minimize_window",
        "maximize_window",
        "switch_window",
        # Teclas multimedia: nircamds de Windows.
        "spotify_play",
        "spotify_next",
        "spotify_prev",
        # Defender y auditorias que lanzan PowerShell.
        "defender_scan",
        "defender_threats",
        "defender_quarantine",
        "win_updates",
        "perf_advisor",
        "sec_audit",
        # VirtualBox entero.
        "vbox_list",
        "vbox_info",
        "vbox_ip",
        "vbox_net",
        "vbox_start",
        "vbox_stop",
        "vbox_create",
        "vbox_exec",
        "vbox_read_file",
        "vbox_write_file",
        "vbox_unlock",
        "vbox_console",
        "vbox_type",
    }
    # Estas no son de Windows pero tampoco pueden funcionar en un contenedor
    # sin webcam: abren PowerShell para enumerar dispositivos DirectShow.
    _SIN_CAMARA: ClassVar[set] = {"camara_estado", "camara_reparar"}

    def disponibles(self) -> list[dict]:
        """Lo que el modelo puede usar de verdad en esta máquina."""
        return [t for n, t in self._registry.items() if n not in self._solo_windows()]

    def no_disponibles(self) -> list[dict]:
        return [
            dict(t, motivo=motivo)
            for n, t in self._registry.items()
            for motivo in [self._motivo(n)]
            if motivo
        ]

    def _solo_windows(self) -> set[str]:
        # En Windows no se filtra nada: todo lo de la lista funciona. Solo en
        # Linux (NAS, servidor) se retiran del catalogo las que no pueden.
        if os.name == "nt":
            return set()
        return self._SOLO_WINDOWS | self._SIN_CAMARA

    def _motivo(self, nombre: str) -> str:
        if nombre in self._SOLO_WINDOWS:
            return "Solo funciona en Windows."
        if nombre in self._SIN_CAMARA:
            return "Necesita una cámara y un escritorio; en un servidor no hay."
        return ""

    def _register_defaults(self) -> None:
        try:
            from tools import (
                auto_tools,
                camera_tools,
                campus_tools,
                code_tools,
                dev_task_tools,
                diag_tools,
                git_tools,
                github_tools,
                install_tools,
                memory_tools,
                mobile_tools,
                office_tools,
                opencode_tools,
                raspberry_tools,
                ssh_tools,
                syshealth_tools,
                system_tools,
                translate_tools,
                virtualbox_tools,
                web_tools,
                wordpress_tools,
            )

            all_tools = (
                system_tools.TOOLS
                + system_tools.WINDOW_TOOLS
                + system_tools.MEDIA_TOOLS
                + system_tools.NAV_TOOLS
                + virtualbox_tools.VB_TOOLS
                + campus_tools.CAMPUS_TOOLS
                + raspberry_tools.RASPBERRY_TOOLS
                + wordpress_tools.WORDPRESS_TOOLS
                + office_tools.OFFICE_TOOLS
                + ssh_tools.SSH_TOOLS
                + code_tools.CODE_TOOLS
                + syshealth_tools.HEALTH_TOOLS
                + auto_tools.AUTO_TOOLS
                + git_tools.GIT_TOOLS
                + translate_tools.TRANSLATE_TOOLS
                + opencode_tools.OCODE_TOOLS
                + dev_task_tools.DEV_TOOLS
                + diag_tools.DIAG_TOOLS
                + install_tools.INSTALL_TOOLS
                + github_tools.TOOLS
                + mobile_tools.MOBILE_TOOLS
                + camera_tools.CAMERA_TOOLS
                + memory_tools.MEMORY_TOOLS
                + system_tools.danger_tools()
                + system_tools.FILE_TOOLS
                + web_tools.TOOLS
            )
            try:
                from tools import custom_tools as _custom

                all_tools = list(all_tools) + list(
                    getattr(_custom, "CUSTOM_TOOLS", []) or []
                )
            except Exception as e:
                log.debug("custom_tools no cargadas: %s", e)
            try:
                from tools import home_assistant_tools as _ha

                _ha.registrar(self)
            except Exception as e:
                log.debug("home_assistant_tools no cargadas: %s", e)
            for t in all_tools:
                if t["name"] not in self._registry:
                    self.register(t)
            log.info("ToolManager: %d herramientas registradas", len(self._registry))
        except Exception as e:
            log.error("Error registrando herramientas: %s", e)
            import traceback

            traceback.print_exc()

    def reload_custom(self) -> int:
        """Recarga en caliente las herramientas creadas por la autocorrección."""
        try:
            import importlib

            from tools import custom_tools as _custom

            importlib.reload(_custom)
            n = 0
            for t in list(getattr(_custom, "CUSTOM_TOOLS", []) or []):
                if t.get("name") and t["name"] not in self._registry:
                    self.register(t)
                    n += 1
            log.info("ToolManager: %d custom tools nuevas", n)
            return n
        except Exception as e:
            log.warning("reload_custom: %s", e)
            return 0

    def list_tools(self) -> list[dict]:
        return [
            {
                "name": t["name"],
                "risk_level": t.get("risk_level", "low"),
                "requires_confirmation": bool(t.get("requires_confirmation")),
                "parameters": t.get("parameters") or {},
            }
            for t in self._registry.values()
        ]

    def aprobadas_sesion(self) -> list[str]:
        """Lista las herramientas de _MURO_SESION ya aprobadas en esta sesion."""
        return sorted(self._sesion_aprobadas)

    def revocar_sesion(self, nombre: str) -> bool:
        """Revoca la aprobacion de sesion de una herramienta. La proxima vez
        que se use, pedira confirmacion de nuevo."""
        self._sesion_aprobadas.discard(nombre)
        return True

    def _herramientas_de_una_vez(self) -> set:
        global _TRABAJO_UNA_VEZ
        if _TRABAJO_UNA_VEZ:
            return _TRABAJO_UNA_VEZ
        base = {
            # Lo básico para manejar el equipo, siempre a la vista.
            "read_file",
            "write_file",
            "run_command",
            "open_app",
            "open_file",
            "web_search",
            "web_fetch",
            "say",
            "analizar_archivo",
            "campus_courses",
            "campus_notas",
            "system_diagnose",
            "vbox_list",
            "memory_search",
        }
        # En un servidor, el trabajo de verdad es sobre ficheros, asi que
        # list_dir entra siempre en el catalogo. Y open_app / vbox_list salen:
        # abren cosas de Windows y no tienen sentido aqui, y lo que pasaba es
        # que el modelo las elegia en vez de mirar el NAS, y contestaba con
        # "Sin carpetas de apuntes, senor" cuando le preguntaban por /mnt/nas.
        if self._solo_windows():
            base = (base | {"list_dir"}) - {"open_app", "open_file", "vbox_list"}
        got = set()
        for t in self._registry.values():
            d = ((t.get("description") or "") + " " + t.get("name", "")).lower()
            if "solo" in d and "una" in d:
                got.add(t.get("name", ""))
        _TRABAJO_UNA_VEZ = got | base
        return _TRABAJO_UNA_VEZ

    def describe_for_prompt(self, consulta: str = "") -> str:
        """Las herramientas, pero solo las que el señor puede necesitar.

        Antes iban las 108 enteras, unas 3.700 palabras, siempre. Con eso el
        prompt se iba de 8.000 tokens y Groq lo rechazaba entero: la petición
        fallaba y la respuesta llegaba tarde y de otro proveedor, que es
        justamente lo que hacia que perdiera el hilo.

        Ahora van siempre los nombres (baratos) y la descripción completa
        solo de las que de verdad encajan con lo que acaba de decir.
        """
        registro = list(self.disponibles()) or list(self._registry.values())
        if not registro:
            return "sin herramientas"
        q = _raices(consulta)
        una_vez = self._herramientas_de_una_vez()
        relevantes, resto = set(), []
        for t in registro:
            nombre = t.get("name", "")
            # Sin consulta solo van las de un uso; con consulta, todas y el
            # filtro de relevancia se hace despues.
            if nombre in una_vez:
                relevantes.add(nombre)
            else:
                resto.append(t)
        if q:
            puntos = []
            for t in resto:
                nombre = str(t.get("name", ""))
                # Que coincida el nombre pesa más que una palabra de la descripción.
                n = 3 * len(q & _raices(nombre.replace("_", " ")))
                n += len(q & _raices(t.get("description", "")))
                if n:
                    puntos.append((-n, nombre))
            relevantes.update(nombre for _, nombre in sorted(puntos)[:_MAX_DESCRITAS])
        lineas, otros = [], []
        for t in registro:
            nombre = t.get("name", "")
            desc = (t.get("description") or "").strip()
            if not desc:
                continue
            if nombre in relevantes:
                p = ", ".join(
                    f"{k}: {v}" for k, v in (t.get("parameters") or {}).items()
                )
                riesgo = t.get("risk_level", "low")
                lineas.append(f"- {nombre}({p}) [riesgo: {riesgo}] :: {desc}")
            else:
                # Las que no encajan van solo con el nombre. Con la descripción
                # entera sumaban casi 8.000 caracteres y el proveedor rechazaba
                # la petición entera.
                otros.append(nombre)
        if otros:
            lineas.append(
                "Otras herramientas (solo si de verdad hacen falta): "
                + ", ".join(otros)
            )
        return "\n".join(lineas)

    def execute_now_safe(self, name: str, params: dict) -> dict:
        """Versión bloqueante para lanzar desde hilos sin event loop activo."""
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(self.execute(name, params))
        finally:
            loop.close()

    async def execute(
        self, name: str, params: dict, auto_approved: bool = False
    ) -> dict:
        """Ejecuta una herramienta pasando por el Risk Engine. Devuelve dict de resultado."""
        tool = self._registry.get(name)
        if not tool:
            self.risk.emit(
                {
                    "type": "action_status",
                    "label": f"Herramienta {name}",
                    "state": "failed",
                }
            )
            try:
                from memory import selfheal as _sh

                _sh.report_error(
                    "missing_tool",
                    f"No tengo herramienta: {name}",
                    f"params={str(params)[:300]}",
                )
                _sh.fix_now()
            except Exception as exc:
                log.debug("autorreparacion no pudo registrar %s: %s", name, exc)
            return {
                "status": "failed",
                "message": f"No conozco esa herramienta: {name}",
            }

        # Limite por herramienta: un modelo en bucle no puede freir ni la
        # red ni la maquina a base de repetir la misma llamada.
        _motivo_limite = self._pasa_limite(name)
        if _motivo_limite:
            self.risk.emit(
                {
                    "type": "action_status",
                    "label": f"Herramienta {name}",
                    "state": "failed",
                }
            )
            log.warning("rate-limit %s: %s", name, _motivo_limite)
            return {
                "status": "failed",
                "message": f"Límite de uso: {_motivo_limite}, señor.",
            }

        # Si es una herramienta de _MURO_SESION y ya fue aprobada al menos
        # una vez en esta sesion, se auto-ejecuta sin pedir confirmacion
        # de nuevo. Esto da autonomia real sin dejar la puerta abierta
        # permanentemente: al cerrar JARVIS, el _sesion_aprobadas se vacia.
        if name in self._MURO_SESION and name in self._sesion_aprobadas:
            tool = dict(tool)  # copia para no modificar el registro
            tool["requires_confirmation"] = False
            tool["risk_level"] = "low"
            tool["auto_approved"] = True

        # Auto-aprobación explícita (cola autónoma de bajo riesgo). Se usa una
        # copia para no mutar el registro ni conceder permiso permanente.
        if auto_approved:
            tool = dict(tool)
            tool["requires_confirmation"] = False
            tool["risk_level"] = "low"
            tool["auto_approved"] = True

        self.risk.emit(
            {
                "type": "action_status",
                "label": tool.get("label", name),
                "state": "running",
            }
        )

        ok = await self.risk.check(tool, params)
        if not ok:
            self.risk.emit(
                {
                    "type": "action_status",
                    "label": tool.get("label", name),
                    "state": "cancelled",
                }
            )
            _db_audit = _record(tool, params, confirmed=False, result="cancelled")
            return {"status": "cancelled", "message": "Cancelado (sin confirmación)."}

        # Si la ejecucion tuvo exito y la herramienta es de _MURO_SESION,
        # la anotamos como aprobada para el resto de la sesion.
        if name in self._MURO_SESION:
            self._sesion_aprobadas.add(name)

        handler: Callable = tool.get("handler")
        try:
            if asyncio.iscoroutinefunction(handler):
                result = await handler(params)
            else:
                result = handler(params)
            self.risk.emit(
                {
                    "type": "action_status",
                    "label": tool.get("label", name),
                    "state": "done",
                }
            )
            _record(
                tool,
                params,
                confirmed=True,
                result="success",
                details=str(result)[:500],
            )
            return {"status": "success", "result": result}
        except Exception as e:
            log.exception("Herramienta %s falló", name)
            self.risk.emit(
                {
                    "type": "action_status",
                    "label": tool.get("label", name),
                    "state": "failed",
                }
            )
            _record(tool, params, confirmed=True, result="failed", details=str(e))
            try:
                from memory import selfheal as _sh

                _sh.report_error(f"tool:{name}", e, f"params={str(params)[:300]}")
                _sh.fix_now()
            except Exception as exc:
                log.debug(
                    "autorreparacion no pudo registrar el fallo de %s: %s", name, exc
                )
            return {"status": "failed", "message": str(e)}


def _record(tool: dict, params: dict, confirmed, result, details=""):
    from memory import sqlite_store as db

    risk = tool.get("risk_level") or "low"
    return db.add_audit(tool.get("name", "?"), params, risk, confirmed, result, details)
