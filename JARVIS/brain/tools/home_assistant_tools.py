"""Herramientas de Home Assistant para el LLM (sección 13).

Estas herramientas se registran en el Tool Manager y el modelo puede
invocarlas para controlar dispositivos domóticos.
"""

from __future__ import annotations

import logging

from integrations import home_assistant as ha

log = logging.getLogger("tools.home_assistant")

# La lista se CONSTRUYE al final del fichero (ver _construir_herramientas):
# los dicts referencian los handlers y esos se definen debajo. Si la lista
# viviera aqui arriba, importar el modulo reventaria con NameError.
HA_TOOLS: list = []


def _construir_herramientas() -> list:
    return [
        {
            "name": "ha_listar_entidades",
            "risk_level": "low",
            "requires_confirmation": False,
            "parameters": {
                "filtro": {
                    "type": "string",
                    "description": "Texto para filtrar entidades por nombre o ID (opcional)",
                },
            },
            "description": "Lista todas las entidades de Home Assistant con su estado actual. Útil para saber qué dispositivos hay y su estado.",
            "handler": _listar_entidades_handler,
        },
        {
            "name": "ha_obtener_estado",
            "risk_level": "low",
            "requires_confirmation": False,
            "parameters": {
                "entity_id": {
                    "type": "string",
                    "description": "ID de la entidad de Home Assistant (ej. luz.salon, sensor.temperatura)",
                },
            },
            "description": "Devuelve el estado actual de una entidad concreta de Home Assistant.",
            "handler": _obtener_estado_handler,
        },
        {
            "name": "ha_encender",
            "risk_level": "medium",
            "requires_confirmation": True,
            "parameters": {
                "entity_id": {
                    "type": "string",
                    "description": "ID de la entidad a encender (ej. luz.salon, switch.tv)",
                },
            },
            "description": "Enciende una luz o dispositivo en Home Assistant.",
            "handler": _encender_handler,
        },
        {
            "name": "ha_apagar",
            "risk_level": "medium",
            "requires_confirmation": True,
            "parameters": {
                "entity_id": {
                    "type": "string",
                    "description": "ID de la entidad a apagar (ej. luz.salon, switch.tv)",
                },
            },
            "description": "Apaga una luz o dispositivo en Home Assistant.",
            "handler": _apagar_handler,
        },
        {
            "name": "ha_alternar",
            "risk_level": "medium",
            "requires_confirmation": True,
            "parameters": {
                "entity_id": {
                    "type": "string",
                    "description": "ID de la entidad a alternar (encender si está apagada, apagar si está encendida)",
                },
            },
            "description": "Alternar el estado de una entidad de Home Assistant.",
            "handler": _alternar_handler,
        },
        {
            "name": "ha_activar_escena",
            "risk_level": "medium",
            "requires_confirmation": True,
            "parameters": {
                "entity_id": {
                    "type": "string",
                    "description": "ID de la escena (ej. scene.noche, scene.cine)",
                },
            },
            "description": "Activa una escena de Home Assistant (pone varios dispositivos de una vez).",
            "handler": _activar_escena_handler,
        },
        {
            "name": "ha_fijar_temperatura",
            "risk_level": "medium",
            "requires_confirmation": True,
            "parameters": {
                "entity_id": {
                    "type": "string",
                    "description": "ID del termostato (ej. climate.salon)",
                },
                "temperatura": {
                    "type": "number",
                    "description": "Temperatura objetivo en grados",
                },
            },
            "description": "Fija la temperatura objetivo de un termostato de Home Assistant.",
            "handler": _fijar_temperatura_handler,
        },
    ]


def _listar_entidades_handler(params: dict) -> dict:
    filtro = params.get("filtro", "") or ""
    entidades = ha.buscar_entidades(filtro)
    if not entidades:
        return {"entidades": [], "mensaje": "No se encontraron entidades."}
    lineas = [
        f"• {e['nombre']} ({e['entity_id']}): {e['estado']}" for e in entidades[:20]
    ]
    return {
        "entidades": entidades,
        "resumen": "\n".join(lineas),
        "total": len(entidades),
    }


def _obtener_estado_handler(params: dict) -> dict:
    entity_id = params.get("entity_id", "").strip()
    if not entity_id:
        return {"error": "Falta entity_id."}
    res = ha.obtener_estado(entity_id)
    if not res.get("ok"):
        return {"error": res.get("error", "Error al obtener estado.")}
    datos = res["datos"]
    return {
        "entity_id": entity_id,
        "estado": datos.get("state"),
        "nombre": datos.get("attributes", {}).get("friendly_name", entity_id),
        "atributos": datos.get("attributes", {}),
    }


def _encender_handler(params: dict) -> dict:
    entity_id = params.get("entity_id", "").strip()
    if not entity_id:
        return {"error": "Falta entity_id."}
    res = ha.encender_luz(entity_id)
    if not res.get("ok"):
        return {"error": res.get("error", "Error al encender.")}
    return {"accion": "encendido", "entity_id": entity_id, "ok": True}


def _apagar_handler(params: dict) -> dict:
    entity_id = params.get("entity_id", "").strip()
    if not entity_id:
        return {"error": "Falta entity_id."}
    res = ha.apagar_luz(entity_id)
    if not res.get("ok"):
        return {"error": res.get("error", "Error al apagar.")}
    return {"accion": "apagado", "entity_id": entity_id, "ok": True}


def _alternar_handler(params: dict) -> dict:
    entity_id = params.get("entity_id", "").strip()
    if not entity_id:
        return {"error": "Falta entity_id."}
    res = ha.alternar(entity_id)
    if not res.get("ok"):
        return {"error": res.get("error", "Error al alternar.")}
    return {"accion": "alternado", "entity_id": entity_id, "ok": True}


def _activar_escena_handler(params: dict) -> dict:
    entity_id = (params.get("entity_id", "") or "").strip()
    if not entity_id:
        return {"error": "Falta entity_id."}
    res = ha.llamar_servicio("scene", "turn_on", {"entity_id": entity_id})
    if not res.get("ok"):
        return {"error": res.get("error", "Error al activar la escena.")}
    return {"accion": "escena_activada", "entity_id": entity_id, "ok": True}


def _fijar_temperatura_handler(params: dict) -> dict:
    entity_id = (params.get("entity_id", "") or "").strip()
    try:
        temp = float(params.get("temperatura"))
    except (TypeError, ValueError):
        return {"error": "Falta una temperatura válida."}
    if not entity_id:
        return {"error": "Falta entity_id."}
    if not 5.0 <= temp <= 35.0:
        return {"error": f"{temp} fuera de rango (5-35)."}
    res = ha.llamar_servicio(
        "climate", "set_temperature", {"entity_id": entity_id, "temperature": temp}
    )
    if not res.get("ok"):
        return {"error": res.get("error", "Error al fijar la temperatura.")}
    return {
        "accion": "temperatura_fijada",
        "entity_id": entity_id,
        "temperatura": temp,
        "ok": True,
    }


# Aqui ya existen todos los handlers: se rellena la lista publica.
HA_TOOLS.extend(_construir_herramientas())


def registrar(tool_manager) -> None:
    """Registra las herramientas de Home Assistant en el Tool Manager."""
    for t in HA_TOOLS:
        tool_manager.register(t)
    log.info("Home Assistant: %d herramientas registradas", len(HA_TOOLS))
