"""Background initialization for optional services."""

import logging
import threading

log = logging.getLogger(__name__)


def start_background_services():
    # El índice del campus se levanta en segundo plano: así la primera pregunta
    # sobre sus cursos no espera a que se lea el Moodle entero.
    def _campus_bg():
        try:
            from integrations import vms as _vms_boot

            _vms_boot.al_arrancar()
        except Exception as e:
            log.debug("vms boot: %s", e)
        try:
            from integrations import campus_index as _ix

            _ix.indexar_al_arrancar()
            # Los apuntes van después: primero el índice de cursos, que es lo
            # que dice qué actividades hay, y luego se leen.
            from integrations import campus_apuntes as _ap

            _ap.indexar_al_arrancar()
        except Exception as e:
            log.debug("campus index: %s", e)

    threading.Thread(target=_campus_bg, name="campus-boot", daemon=True).start()

    # Memoria persistente: se toca una vez para saber si Mem0 esta, y para que
    # la PRIMERA pregunta no pague el timeout de conexion. Con el servicio
    # parado, este probe marca el cliente como caido y las siguientes llamadas
    # responden al momento, en vez de esperar cada vez.
    def _memoria_bg():
        try:
            from memory.manager import manager

            m = manager()
            if not m.activo():
                log.info(
                    "[MEMORY] Memoria persistente desactivada "
                    "(MEMORY_ENABLED=0). JARVIS sigue con la local."
                )
                return
            r = m.health()
            if r.get("alcanzable"):
                log.info("[MEMORY] Servicio disponible en %s", m.estado().get("url"))
            else:
                log.warning(
                    "[MEMORY] Mem0 no responde (%s). JARVIS contesta "
                    "igual; no habrá recuerdos nuevos hasta que vuelva.",
                    r.get("motivo", "sin respuesta")[:100],
                )
        except Exception as e:
            log.debug("memoria boot: %s", e)

    threading.Thread(target=_memoria_bg, name="memory-boot", daemon=True).start()
