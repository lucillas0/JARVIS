"""Home Assistant — control de domótica local (sección 13).

Integra JARVIS con Home Assistant mediante su API REST.
Requiere HA_URL y HA_TOKEN (Long-Lived Access Token) en .env o keys.env.

Funciones:
  * listar_entidades() — devuelve todas las entidades y sus estados.
  * obtener_estado(entity_id) — estado de una entidad concreta.
  * llamar_servicio(domain, service, **data) — ejecuta un servicio (encender luz, etc.).
  * encender_luz(entity_id) / apagar_luz(entity_id) — atajos comunes.
  * disponible() — True si hay HA_URL y HA_TOKEN configurados.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request

from config import Config

log = logging.getLogger("integrations.home_assistant")

# Cache breve de entidades para no saturar a Home Assistant.
_cache: dict = {"t": 0.0, "datos": None}
_TTL = 10.0


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {Config.HA_TOKEN}",
        "Content-Type": "application/json",
    }


def _request(
    method: str, path: str, data: dict | None = None, timeout: float = 10
) -> dict:
    """Petición HTTP a Home Assistant. Devuelve dict con 'ok' y 'datos' o 'error'."""
    url = f"{Config.HA_URL.rstrip('/')}/api/{path.lstrip('/')}"
    cuerpo = None
    if data is not None:
        cuerpo = json.dumps(data).encode("utf-8")
    req = urllib.request.Request(url, data=cuerpo, method=method, headers=_headers())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            txt = resp.read().decode("utf-8")
            return {"ok": True, "datos": json.loads(txt) if txt else {}}
    except urllib.error.HTTPError as exc:
        txt = exc.read().decode("utf-8", errors="replace")
        log.warning("Home Assistant %s %s -> %s: %s", method, path, exc.code, txt)
        return {"ok": False, "error": f"HTTP {exc.code}: {txt[:200]}"}
    except Exception as exc:
        log.warning("Home Assistant %s %s falló: %s", method, path, exc)
        return {"ok": False, "error": str(exc)[:200]}


def disponible() -> bool:
    """True si Home Assistant está configurado (URL y token)."""
    return bool(Config.HA_URL and Config.HA_TOKEN)


def listar_entidades(forzar: bool = False) -> dict:
    """Devuelve todas las entidades de Home Assistant con su estado."""
    ahora = time.time()
    if not forzar and _cache["datos"] is not None and ahora - _cache["t"] < _TTL:
        return {"ok": True, "datos": _cache["datos"], "desde_cache": True}
    if not disponible():
        return {
            "ok": False,
            "error": "Home Assistant no configurado (HA_URL / HA_TOKEN).",
        }
    res = _request("GET", "states")
    if res.get("ok"):
        _cache["t"] = ahora
        _cache["datos"] = res["datos"]
    return res


def obtener_estado(entity_id: str) -> dict:
    """Devuelve el estado de una entidad concreta."""
    if not disponible():
        return {"ok": False, "error": "Home Assistant no configurado."}
    return _request("GET", f"states/{entity_id}")


def llamar_servicio(domain: str, service: str, data: dict | None = None) -> dict:
    """Ejecuta un servicio de Home Assistant (ej. light.turn_on)."""
    if not disponible():
        return {"ok": False, "error": "Home Assistant no configurado."}
    return _request("POST", f"services/{domain}/{service}", data or {})


def encender_luz(entity_id: str) -> dict:
    """Enciende una luz (o cualquier entidad que soporte turn_on)."""
    return llamar_servicio("homeassistant", "turn_on", {"entity_id": entity_id})


def apagar_luz(entity_id: str) -> dict:
    """Apaga una luz (o cualquier entidad que soporte turn_off)."""
    return llamar_servicio("homeassistant", "turn_off", {"entity_id": entity_id})


def alternar(entity_id: str) -> dict:
    """Alternar el estado de una entidad."""
    return llamar_servicio("homeassistant", "toggle", {"entity_id": entity_id})


def buscar_entidades(filtro: str = "") -> list[dict]:
    """Busca entidades cuyo nombre o entity_id contenga el filtro."""
    res = listar_entidades()
    if not res.get("ok"):
        return []
    entidades = res["datos"]
    f = (filtro or "").lower()
    resultado = []
    for e in entidades:
        eid = e.get("entity_id", "")
        attrs = e.get("attributes", {})
        nombre = attrs.get("friendly_name", eid)
        if f in eid.lower() or f in nombre.lower():
            resultado.append(
                {
                    "entity_id": eid,
                    "nombre": nombre,
                    "estado": e.get("state"),
                    "dominio": eid.split(".", 1)[0] if "." in eid else "",
                }
            )
    return resultado
