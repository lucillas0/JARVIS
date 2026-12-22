"""Configuración (/config, /estado) y sus APIs.

POR QUE ESTE MODULO
-------------------
Estaba en `main.py`: los valores por defecto, guardar y cargar ajustes,
importar y exportar claves, la lista de herramientas, los protocolos y las
páginas /config y /estado. Más de 500 líneas mezcladas con el WebSocket y
el chat. Como la pizarra, la memoria, WhatsApp o la cámara antes que él, se
monta con su propio router: si falla, JARVIS sigue sin página de ajustes
pero con todo lo demás.

COMPATIBILIDAD
--------------
`ai_gateway/routes.py` hace `from main import _keys_env_path`: main.py lo
re-exporta desde aquí, así que sigue funcionando.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from config import ENV_FILE, KEYS_ENV_PATH, Config, _FERNET, _descifrar_si_es_necesario
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from paginas import config_page as html_config
from paginas import estado_page as html_estado
from prompt import invalidar_humor

log = logging.getLogger("brain.config")
router = APIRouter()


def register(app) -> None:
    app.include_router(router)


_CONFIG_DEFAULTS = {
    "theme": {
        "accent": "#2f6fed",
        "bg": "#0b1020",
        "ink": "#e8ecf8",
        "orb1": "#38e1ff",
        "orb2": "#7a5cff",
    },
    "messages": {
        "user_bg": "#2f6fed",
        "jarvis_bg": "#1a2340",
        "sys_color": "#8b93ad",
        "radius": 12,
        "font": 15,
    },
    "orb": {"enabled": True, "size": 1.0, "speed": 1.0},
    "anims": {
        "enabled": True,
        "intensity": 70,
        "msg_anim": "fade",
        "orb_anim": "pulse",
    },
    "perf": {
        "context_window": 15,
        "recall": True,
        "screen_mode": "continuous",
        "screen_interval": 5,
    },
    "humor": 65,
    "speech": {"style": "mayordomo"},
    "voice": {"tts_speed": Config.TTS_SPEED, "read_aloud": True, "clap_enabled": False},
    # Panel nuevo (/config): identidad, orbe por estados e interfaz.
    # Sin esto, guardar desde el panel perdia estos valores al recargar:
    # _cfg_save solo guardaba las secciones de arriba y load() volvia a
    # los DEF. Se persisten igual que el resto (SQLite jarvis_config).
    "persona": {
        "name": "J.A.R.V.I.S",
        "title": "señor",
        "greeting": "Sistemas en línea, señor.",
        "wake": "jarvis",
    },
    "orbx": {
        "particles": 5200,
        "psize": 1.0,
        "amp": 1.0,
        "freq": 1.0,
        "glow": 1.0,
        "halo": 1.0,
        "core": True,
        "rings": 3,
        "ringop": 1.0,
        "ringspd": 1.0,
        "voice": 1.0,
        "sway": True,
        "col_idle": "#2ec8ff",
        "col_listening": "#34f5b0",
        "col_thinking": "#ffb23e",
        "col_speaking": "#5b9bff",
    },
    "ui": {
        "accent": "#5fd4ff",
        "density": "comfortable",
        "fontsize": 14,
        "grid": True,
        "scan": True,
        "blur": True,
        "brackets": True,
        "lift": True,
        "calm": False,
        "boot": True,
        "bootspeed": "normal",
        "bootonce": True,
    },
}

_CFG_SECTIONS = (
    "theme",
    "messages",
    "orb",
    "anims",
    "perf",
    "speech",
    "voice",
    "persona",
    "orbx",
    "ui",
)

_API_KEYS = [
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "WEATHER_API_KEY",
    "DISCORD_BOT_TOKEN",
    "DISCORD_OWNER_ID",
    "SPOTIFY_CLIENT_ID",
    "SPOTIFY_CLIENT_SECRET",
    "VIRUSTOTAL_API_KEY",
    "VBOX_GUEST_USER",
    "VBOX_GUEST_PASSWORD",
    "CAMPUS_USER",
    "CAMPUS_PASSWORD",
    "NTIFY_TOPIC",
    "WORDPRESS_APP_PASSWORD",
    "NEXTCLOUD_URL",
    "NEXTCLOUD_USER",
    "NEXTCLOUD_PASSWORD",
    "GOOGLE_CALENDAR_CREDENTIALS_PATH",
    "JARVIS_RAICES",
]


def _cfg_get_all() -> dict:
    from memory import sqlite_store as _db
    from voice.clap import default_enabled as clap_default

    out = {
        "theme": dict(_CONFIG_DEFAULTS["theme"]),
        "messages": dict(_CONFIG_DEFAULTS["messages"]),
        "orb": dict(_CONFIG_DEFAULTS["orb"]),
        "anims": dict(_CONFIG_DEFAULTS["anims"]),
        "perf": dict(_CONFIG_DEFAULTS["perf"]),
        "humor": _CONFIG_DEFAULTS["humor"],
        "speech": dict(_CONFIG_DEFAULTS["speech"]),
        "voice": {**_CONFIG_DEFAULTS["voice"], "clap_enabled": clap_default()},
        "persona": dict(_CONFIG_DEFAULTS["persona"]),
        "orbx": dict(_CONFIG_DEFAULTS["orbx"]),
        "ui": dict(_CONFIG_DEFAULTS["ui"]),
        "apis": {},
    }
    try:
        import json as _js

        raw = _db.get_setting("jarvis_config", "")
        if raw:
            saved = _js.loads(raw)
            if isinstance(saved, dict):
                for k in _CFG_SECTIONS:
                    if isinstance(saved.get(k), dict):
                        out[k].update(saved[k])
                if isinstance(saved.get("humor"), int):
                    out["humor"] = max(0, min(100, saved["humor"]))
    except Exception as e:
        log.debug("cfg load: %s", e)
    try:
        import os as _os

        for k in _API_KEYS:
            v = (_os.environ.get(k, "") or "").strip()
            out["apis"][k] = {"set": bool(v), "len": len(v)}
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main.py.modulo")
    return out


def _apply_perf(saved: dict) -> None:
    """Aplica ajustes de rendimiento en caliente (sin reinicio)."""
    try:
        p = saved.get("perf", {}) or {}
        if "context_window" in p:
            Config.CONTEXT_WINDOW_MESSAGES = max(3, min(40, int(p["context_window"])))
        if "recall" in p:
            Config.RECALL_ENABLED = bool(p["recall"])
    except Exception as e:
        log.debug("perf apply: %s", e)
    # Pantalla en caliente: el modo y el intervalo se aplican al momento,
    # sin reiniciar. Si el vigilante no existe y el modo lo pide, se crea;
    # si el señor elige "Nunca", se para. Con doble start() habría dos
    # hilos capturando, así que solo se arranca si no hay uno vivo.
    try:
        p = saved.get("perf", {}) or {}
        if "screen_mode" in p and str(p["screen_mode"]) in (
            "continuous",
            "on_demand",
            "off",
        ):
            Config.SCREEN_ANALYSIS_MODE = str(p["screen_mode"])
        if "screen_interval" in p:
            Config.SCREEN_CAPTURE_INTERVAL_SECONDS = max(
                2, min(120, int(p["screen_interval"]))
            )
        from main import brain as _br  # perezoso: evita ciclo (main monta este router)

        if _br is not None and ("screen_mode" in p or "screen_interval" in p):
            _w = getattr(_br, "screen_watcher", None)
            if Config.SCREEN_ANALYSIS_MODE == "off":
                try:
                    if _w is not None:
                        _w.stop()
                except Exception as _exc:
                    from errores import silenciado

                    silenciado(_exc, "main.screen.stop")
            else:
                try:
                    if _w is not None:
                        _w.set_interval(Config.SCREEN_CAPTURE_INTERVAL_SECONDS)
                        _th = getattr(_w, "_thread", None)
                        if _th is None or not _th.is_alive():
                            _w.start()
                    else:
                        from vision.capture import ScreenWatcher as _SW

                        _br.screen_watcher = _SW(
                            interval=Config.SCREEN_CAPTURE_INTERVAL_SECONDS,
                            on_capture=_br.mark_screen,
                        )
                        _br.screen_watcher.start()
                except Exception as e:
                    log.debug("screen watcher apply: %s", e)
    except Exception as e:
        log.debug("screen apply: %s", e)


def _cfg_save(payload: dict) -> dict:
    import json as _js
    from memory import sqlite_store as _db

    if payload.keys() == {'apis'}:
        return _guardar_claves(payload['apis'])

    saved = {}
    try:
        raw = _db.get_setting("jarvis_config", "")
        if raw:
            saved = _js.loads(raw) or {}
    except Exception:
        saved = {}
    for k in _CFG_SECTIONS:
        if isinstance(payload.get(k), dict):
            saved.setdefault(k, {}).update(payload[k])
    if isinstance(payload.get("humor"), int):
        saved["humor"] = max(0, min(100, payload["humor"]))
        # El caché del humor vive en prompt.py; tocarlo desde aquí era un
        # nombre indefinido (main._humor_cache ya no existe). Se pide a quien
        # lo guarda que lo invalide.
        try:
            invalidar_humor()
        except Exception as _e:
            log.debug("no pude invalidar el humor: %s", _e)
    _apply_perf(saved)
    try:
        _ts = float((payload.get("voice") or {}).get("tts_speed") or 0)
        if 0.7 <= _ts <= 1.5:
            Config.TTS_SPEED = _ts
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "main.py.modulo")
    # Palabra de activación: se aplica en caliente. El detector se recarga
    # para que el siguiente micro use el modelo que toque; si la palabra
    # no tiene modelo propio, wake_word avisa y sigue con hey_jarvis.
    try:
        _per = payload.get("persona")
        _wake = (
            str((_per or {}).get("wake") or "").strip().lower()
            if isinstance(_per, dict)
            else ""
        )
        if _wake:
            Config.WAKE_WORD = _wake
            try:
                from voice import wake_word as _ww

                _ww.recargar()
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "main.wake.recargar")
            log.info("Palabra de activación: '%s'.", _wake)
    except Exception as e:
        log.debug("wake apply: %s", e)
    # Interruptor de palmadas: se aplica en caliente para que el dashboard
    # sirva al momento, sin reiniciar. Solo toca el detector, nada mas.
    # Si falla se avisa en warning, no en debug: un ajuste que el señor acaba
    # de tocar y no se aplica no puede fallar en silencio. Asi se encontro un
    # NameError que habria quedado escondido una semana.
    try:
        _v = payload.get("voice") or {}
        if isinstance(_v, dict) and "clap_enabled" in _v:
            from voice import clap as _clap

            _on = bool(_v.get("clap_enabled"))
            _clap.aplicar_preferencia(_on)
            log.info(
                "Activacion por palmadas %s.", "activada" if _on else "desactivada"
            )
    except Exception as e:
        log.warning(
            "No se pudo aplicar la opcion de palmadas: %s: %s", type(e).__name__, e
        )
    try:
        _db.set_setting("jarvis_config", _js.dumps(saved, ensure_ascii=False))
    except Exception as e:
        return {"ok": False, "reason": f"prefs: {e}"}
    if payload.get("apis"):
        return _guardar_claves(payload["apis"])
    return {"ok": True}


_CLAVES_LOCK = Lock()


def _contenido_env(raw: bytes, claves: dict[str, str]) -> bytes:
    decrypted = _descifrar_si_es_necesario(raw)
    if raw.startswith(b"gAAAA") and decrypted == raw:
        raise ValueError("El archivo de claves cifrado no se pudo leer")
    lines = decrypted.decode("utf-8-sig").splitlines()
    pendientes = claves.copy()
    resultado = []
    for line in lines:
        name = line.partition("=")[0].strip().removeprefix("export ").strip()
        if name in claves and "=" in line:
            if name in pendientes:
                resultado.append(f"{name}={pendientes.pop(name)}")
        else:
            resultado.append(line)
    resultado.extend(f"{name}={value}" for name, value in pendientes.items())
    data = ("\n".join(resultado) + "\n").encode("utf-8")
    if decrypted != raw:
        data = _FERNET.encrypt(data)
    return data


def _escribir_env(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporal = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporal = Path(stream.name)
            stream.write(data)
        temporal.replace(path)
    finally:
        if temporal is not None:
            temporal.unlink(missing_ok=True)


def _guardar_claves(apis: dict) -> dict:
    if not isinstance(apis, dict):
        return {"ok": False, "reason": "Se esperaba un conjunto de claves"}
    claves = {}
    for name, value in apis.items():
        if name not in _API_KEYS:
            continue
        if not isinstance(value, str) or "\0" in value or (value and value.splitlines() != [value]):
            return {"ok": False, "reason": "Cada clave debe ser texto de una sola línea"}
        if value.strip():
            claves[name] = value.strip()
    if not claves:
        return {"ok": False, "reason": "Pega al menos una clave para guardar"}
    if "NEXTCLOUD_URL" in claves:
        try:
            url = urlsplit(claves["NEXTCLOUD_URL"])
            if (url.scheme not in ("http", "https") or not url.hostname
                or url.username is not None or url.query or url.fragment):
                raise ValueError
        except ValueError:
            return {"ok": False, "reason": "Introduce la dirección base de Nextcloud, sin credenciales ni parámetros en la URL."}
    if "JARVIS_RAICES" in claves:
        raw = claves["JARVIS_RAICES"]
        separator = os.pathsep if os.pathsep in raw else ","
        roots = [part.strip() for part in raw.split(separator) if part.strip()]
        if not roots or any(not Path(root).is_absolute() or not Path(root).is_dir() for root in roots):
            return {"ok": False, "reason": "Cada carpeta debe ser una ruta absoluta existente en el equipo que ejecuta JARVIS."}
        claves["JARVIS_RAICES"] = os.pathsep.join(roots)
    if "GOOGLE_CALENDAR_CREDENTIALS_PATH" in claves:
        file = Path(claves["GOOGLE_CALENDAR_CREDENTIALS_PATH"])
        if not file.is_absolute() or file.suffix.lower() != ".json" or not file.is_file():
            return {"ok": False, "reason": "Indica la ruta absoluta del JSON OAuth de Google en el equipo que ejecuta JARVIS."}
    with _CLAVES_LOCK:
        escritos = []
        try:
            destinos = dict.fromkeys(p for p in (ENV_FILE, KEYS_ENV_PATH) if p is not None)
            cambios = []
            for path in destinos:
                anterior = path.read_bytes() if path.exists() else None
                cambios.append((path, anterior, _contenido_env(anterior or b"", claves)))
            for path, anterior, contenido in cambios:
                _escribir_env(path, contenido)
                escritos.append((path, anterior))
        except (OSError, ValueError) as exc:
            for path, anterior in reversed(escritos):
                try:
                    if anterior is None:
                        path.unlink(missing_ok=True)
                    else:
                        _escribir_env(path, anterior)
                except OSError as restore_error:
                    log.error("No se pudo restaurar un archivo de claves (%s)", type(restore_error).__name__)
            log.warning("No se pudieron guardar las claves (%s)", type(exc).__name__)
            return {"ok": False, "reason": "El archivo de claves no se pudo actualizar. Comprueba los permisos del directorio de datos."}
        cambiadas = {name for name, value in claves.items() if getattr(Config, name, None) != value}
        for name, value in claves.items():
            os.environ[name] = value
            setattr(Config, name, value)
        if cambiadas:
            from main import brain

            router_modelos = getattr(brain, "router", None)
            if router_modelos is not None:
                router_modelos.invalidar_credenciales(cambiadas)
    return {"ok": True, "guardadas": len(claves)}


def _keys_env_path() -> str:
    return str(KEYS_ENV_PATH)


@router.get("/api/config")
async def api_config_get():
    return {"ok": True, "config": _cfg_get_all()}


@router.post("/api/config")
async def api_config_post(payload: dict):
    if not isinstance(payload, dict):
        return {"ok": False, "reason": "JSON requerido"}
    return _cfg_save(payload)


def _parsear_env(texto: str) -> dict:
    """Lee un keys.env: lineas CLAVE=valor, ignorando comentarios y vacías.
    Se parte solo por la primera '=' porque los valores pueden llevarla dentro
    (una contraseña, un token con padding)."""
    salida = {}
    for ln in str(texto or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        k, _, v = ln.partition("=")
        k = k.strip()
        v = v.strip()
        # Las comillas sonenvuelven el valor, no son parte de él.
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        if k and v:
            salida[k] = v
    return salida


@router.post("/api/config/importar-claves")
async def api_config_importar(payload: dict):
    """Trae un keys.env de otro equipo. Se ignoran las claves que JARVIS no
    conoce, para no escribir basura en el fichero."""
    texto = (payload or {}).get("texto", "")
    if not texto:
        return {"ok": False, "reason": "No llegó el contenido del fichero"}
    par = _parsear_env(texto)
    conocidas = {k: v for k, v in par.items() if k in _API_KEYS}
    desconocidas = sorted(set(par) - set(conocidas))
    if not conocidas:
        return {
            "ok": False,
            "reason": "El fichero no contenía ninguna clave de JARVIS",
            "desconocidas": desconocidas,
        }
    r = _cfg_save({"apis": conocidas})
    if not r.get("ok"):
        return r
    log.info("claves importadas: %s", ", ".join(sorted(conocidas)))
    return {
        "ok": True,
        "importadas": sorted(conocidas),
        "ignoradas": desconocidas,
        "total": len(conocidas),
    }


@router.post("/api/config/exportar-claves")
async def api_config_exportar(request: Request):
    """Devuelve las claves en formato keys.env para llevarlas a otro equipo.

    A POST y no a GET a propósito: así no se puede '--' filtrar por un enlace
    ni por una precarga, y solo se pide de forma explicita.

    Y ahora con el token, que antes no lo llevaba. Esta ruta devolvia TODAS las
    claves de API en claro a cualquiera que llegara al puerto 8000: bastaba un
    POST. El token lo manda la pagina de configuracion, que es la unica que
    deberia llamarla.
    """
    from main import _exige_token  # perezoso: evita ciclo

    if not _exige_token(request):
        return JSONResponse(
            content={
                "ok": False,
                "reason": "Falta el token. Recarga la pagina de configuracion.",
            },
            status_code=401,
        )
    import os as _os

    lineas = []
    for k in _API_KEYS:
        v = (_os.environ.get(k, "") or "").strip()
        if v:
            lineas.append(f"{k}={v}")
    if not lineas:
        return {"ok": False, "reason": "No hay ninguna clave puesta todavia"}
    return {"ok": True, "texto": "\n".join(lineas) + "\n", "total": len(lineas)}


@router.get("/api/tools")
async def api_tools():
    """Todas las herramientas, incluidas las que no pueden funcionar aqui.

    Se listan todas para que la forma de la respuesta sea la misma en el
    escritorio y en un NAS, pero cada una lleva "disponible" y, si no lo es,
    el motivo. Asi se puede comprobar de un vistazo que funciona el 95% y que
    lo que falta es por plataforma, no por instalacion.
    """
    from main import brain  # perezoso: evita ciclo (main monta este router)

    try:
        motivos = {}
        try:
            for t in brain.tools.no_disponibles():
                motivos[t["name"]] = t.get("motivo", "")
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "main.py.modulo")
        names = []
        for t in (brain.tools._registry or {}).values():
            n = t.get("name")
            fila = {
                "name": n,
                "description": t.get("description", ""),
                "parameters": t.get("parameters", {}),
                "disponible": n not in motivos,
            }
            if n in motivos:
                fila["motivo"] = motivos[n]
            names.append(fila)
        names.sort(key=lambda x: x["name"] or "")
        return {
            "ok": True,
            "tools": names,
            "total": len(names),
            "disponibles": sum(1 for x in names if x["disponible"]),
            "no_disponibles": sorted(motivos.keys()),
        }
    except Exception as e:
        return {"ok": False, "reason": str(e)[:200]}


@router.get("/api/protocols")
async def api_protocols():
    try:
        from memory import protocols as _prot

        return {"ok": True, "protocols": _prot.list_all()}
    except Exception as e:
        return {"ok": False, "reason": str(e)[:200]}


@router.post("/api/protocols")
async def api_protocols_add(payload: dict):
    try:
        from memory import protocols as _prot

        return {
            "ok": True,
            "protocol": _prot.add(
                payload.get("name", ""),
                payload.get("triggers", []),
                payload.get("actions", []),
                payload.get("say", ""),
            ),
        }
    except Exception as e:
        return {"ok": False, "reason": str(e)[:200]}


@router.delete("/api/protocols")
async def api_protocols_del(name: str = ""):
    try:
        from memory import protocols as _prot

        ok = _prot.remove(name)
        return {"ok": ok}
    except Exception as e:
        return {"ok": False, "reason": str(e)[:200]}


@router.get("/estado")
async def estado_page():
    from fastapi.responses import HTMLResponse

    # Estado del sistema: solo la pagina; los datos los pide ella misma
    # a /health (publico) al abrir, y trae una foto incrustada por si acaso.
    return HTMLResponse(html_estado())


@router.get("/config")
async def config_page():
    from fastapi.responses import HTMLResponse

    # Esta pagina guarda ajustes, importa y exporta claves: sin token, al
    # proteger /api/* se quedaba sin poder hacer nada. El token se inyecta
    # (junto con el envoltorio de fetch) antes de devolverla.
    from main import _inyecta_token  # perezoso: evita ciclo (lo envuelve main)

    return HTMLResponse(_inyecta_token(html_config()))
