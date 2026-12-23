"""Dónde está el servidor de OpenCode de verdad, y cómo arrancarlo.

OpenCode no es un ejecutable que se llame y devuelva texto: es un servicio.
El cliente (el TUI, `opencode run`) localiza un servidor ya arrancado o lo
levanta él. JARVIS hace lo mismo, en este orden:

  1. OPENCODE_SERVER_URL, si el señor la fija a mano.
  2. El fichero de registro que escribe el servicio compartido
     (XDG_STATE_HOME/opencode/service.json, o ~/.local/state/opencode/...).
     Es la vía normal: si el TUI está abierto, el servicio ya existe.
  3. `opencode service start`, y se espera a que se registre.
  4. Un servidor propio con `opencode serve`, que JARVIS arranca y apaga.

Si nada de eso funciona se dice con todas las letras: no hay servidor de
OpenCode, y por tanto no hay nada que monitorizar. Nunca se simula.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

from .client import OpenCodeClient, OpenCodeError

# El comando del CLI se construye preguntando al propio CLI que flags
# admite: `--dir` y `--attach` son de OpenCode v1 y en v2 no existen.
try:
    from opencode_cli import construir_comando, escribir_politica
except Exception:  # pragma: no cover - si el modulo no esta, se ve abajo
    construir_comando = None
    escribir_politica = None

log = logging.getLogger("brain.opencode.service")

_DEFAULT_PORT = 4096
_lock = threading.RLock()
_propio: dict | None = None  # servidor arrancado por JARVIS


# --------------------------------------------------------------------------- #
# El ejecutable de OpenCode
# --------------------------------------------------------------------------- #
def cli_path() -> str:
    """Ruta del CLI de OpenCode, o "" si no está.

    Primero se reutiliza el detector que ya usa el Tool Manager
    (`tools.opencode_tools`), para no tener dos verdades distintas; y si ese
    módulo no está disponible, se busca en el PATH.
    """
    try:
        from tools.opencode_tools import _cli_disponible  # type: ignore

        ruta = _cli_disponible()
        if ruta:
            return ruta
    except Exception as exc:
        log.debug("no se pudo usar el detector de OpenCode existente: %s", exc)
    try:
        import shutil

        for cand in ("opencode.cmd", "opencode.exe", "opencode"):
            ruta = shutil.which(cand)
            if ruta:
                return ruta
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "orchestrator/service.py.modulo")
    return ""


_VERSION_CACHE: tuple = ("", 0.0)


def version(cli: str = "", max_age: float = 900.0) -> str:
    """Versión real del CLI instalado (o "" si no se puede leer).

    Con memoria: el panel pregunta cada pocos segundos, y lanzar el proceso
    `opencode --version` en cada consulta sería absurdo.
    """
    global _VERSION_CACHE
    ruta = cli or cli_path()
    if not ruta:
        return ""
    cached, cuando = _VERSION_CACHE
    if cached and cuando and time.monotonic() - cuando < max_age:
        return cached
    try:
        r = subprocess.run(
            [ruta, "--version"],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        texto = (r.stdout or r.stderr or "").strip().splitlines()[0][:40]
        _VERSION_CACHE = (texto, time.monotonic())
        return texto
    except Exception as exc:
        log.debug("no se pudo leer la versión de OpenCode: %s", exc)
        return ""


# --------------------------------------------------------------------------- #
# El fichero de registro del servicio compartido
# --------------------------------------------------------------------------- #
def registration_files() -> list[Path]:
    """Rutas donde OpenCode deja apuntar su servicio (en ese orden)."""
    rutas: list[Path] = []
    estado = os.environ.get("XDG_STATE_HOME", "").strip()
    if estado:
        rutas.append(Path(estado) / "opencode" / "service.json")
    try:
        rutas.append(Path.home() / ".local" / "state" / "opencode" / "service.json")
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "orchestrator/service.py.modulo")
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        rutas.append(Path(local) / "opencode" / "service.json")
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        rutas.append(Path(appdata) / "opencode" / "service.json")
    vistas, únicas = set(), []
    for ruta in rutas:
        clave = str(ruta).lower()
        if clave not in vistas:
            vistas.add(clave)
            únicas.append(ruta)
    return únicas


def read_registration() -> dict | None:
    """Contenido del registro del servicio compartido, si lo hay."""
    for ruta in registration_files():
        try:
            if not ruta.is_file():
                continue
            datos = json.loads(ruta.read_text(encoding="utf-8") or "{}")
            if isinstance(datos, dict) and datos.get("url"):
                datos["_file"] = str(ruta)
                return datos
        except Exception as exc:
            log.debug("registro de OpenCode ilegible en %s: %s", ruta, exc)
    return None


def endpoint_from(info: dict) -> dict:
    """Traduce un registro de OpenCode a {url, username, password}."""
    url = str(info.get("url") or "").rstrip("/")
    password = str(info.get("password") or "")
    return {
        "url": url,
        "username": "opencode" if password else "",
        "password": password,
    }


# --------------------------------------------------------------------------- #
# Salud del servidor
# --------------------------------------------------------------------------- #
# Rutas de salud de OpenCode, en el orden en que se prueban.
#
# Antes solo se preguntaba a `/api/info`, y en OpenCode 1.19 ESA RUTA NO
# EXISTE: devuelve el HTML de la interfaz, no JSON. Con eso `health()` decía
# "OpenCode devolvió una respuesta que no es JSON", `ensure()` no encontraba
# el servidor NUNCA, y la tarea se quedaba eternamente en STARTING_OPENCODE.
# En el contenedor, sin OpenCode ya arrancado de antes, eso es siempre.
#
# Comprobado contra `opencode serve` 1.19.0:
#     /global/health -> 200 {"healthy":true,"version":"1.19.0"}
#     /api/health    -> 200 {"healthy":true}
#     /api/info      -> 200 <!doctype html>      (la interfaz, no la API)
RUTAS_SALUD = ("/global/health", "/api/health", "/api/info", "/health")


def health(
    url: str, username: str = "", password: str = "", timeout: float = 4.0
) -> dict:
    """Pregunta al servidor si está vivo. Devuelve {'ok': bool, ...}.

    Se prueban varias rutas porque OpenCode las ha cambiado entre versiones:
    preguntando solo a una, con la versión equivocada el servidor aparece
    caído aunque esté perfectamente levantado. El plazo se comparte entre rutas.
    """
    if not url:
        return {"ok": False, "error": "Sin URL de servidor."}
    cliente = OpenCodeClient(url, username, password, timeout=timeout)
    ultimo = ""
    status = 0
    limite = time.monotonic() + timeout
    for ruta in RUTAS_SALUD:
        restante = limite - time.monotonic()
        if restante <= 0:
            break
        try:
            datos = cliente.get(ruta, timeout=restante)
        except OpenCodeError as exc:
            ultimo = str(exc)
            status = exc.status
            continue
        except Exception as exc:
            ultimo = f"{type(exc).__name__}: {exc}"
            continue
        if not isinstance(datos, dict):
            # Contestó, pero no es la API (es el HTML de la interfaz).
            ultimo = f"{ruta} devolvió algo que no es JSON"
            continue
        info = datos
        # El servidor dice «healthy» o «ok»; cualquiera de los dos vale, y si
        # no dice ninguno pero es JSON de la API, también está vivo.
        vivo = datos.get("healthy")
        if vivo is None:
            vivo = datos.get("ok")
        if vivo is None:
            vivo = True
        if not vivo:
            ultimo = f"{ruta} dijo que no está sano: {datos}"
            status = 200
            continue
        return {
            "ok": True,
            "url": url,
            "info": info,
            "ruta": ruta,
            "version": str(info.get("version") or ""),
            "pid": info.get("pid"),
        }
    return {
        "ok": False,
        "error": ultimo or "el servidor no respondió",
        "status": status,
    }


# --------------------------------------------------------------- #
# Los proveedores que trae OpenCode
# --------------------------------------------------------------- #
#
# OJO con la ruta. Existen dos y no vale la primera:
#
#   GET /api/provider  -> los proveedores ACTIVOS. Pide un parámetro
#                         `location` y, sin él, contesta lista VACÍA.
#   GET /provider      -> el catálogo entero: {"all": [...],
#                         "connected": [...], "default": {...}}
#
# Preguntando solo por la primera se llegaba a la conclusión de «OpenCode no
# tiene ningún proveedor». Es FALSA: medido en el contenedor con 1.19.0, hay
# 232 proveedores en el catálogo y tres YA CONECTADOS de serie
# (google, groq y opencode). El de OpenCode —«opencode», que es su Zen— trae
# diez modelos y todos son gratis.
#
# Con cero proveedores OpenCode acepta el encargo, no tiene con qué ejecutarlo
# y devuelve la sesión vacía sin decir por qué.

# Orden de preferencia al elegir modelo sin que nadie pida ninguno.
#
# Se empieza por el de OpenCode (el Zen, `opencode`) porque es el único que
# este mismo OpenCode está hecho para usar, y trae diez modelos sin coste
# (`space-bunny-free`, `glm-5.3-flash-free`, `deepseek-v4.1-flash-free`…).
_PREFERENCIA = ("opencode", "meta", "anthropic", "google", "openai")

# Proveedores que este OpenCode RECHAZA. Comprobado en su propio log con
# 1.19.0 y una clave de Groq puesta y correcta:
#
#   SessionRunnerModel.UnsupportedApiError: Unsupported API for
#   groq/llama-3.3-70b-versatile: aisdk:@ai-sdk/groq
#
# Es decir: el proveedor existe en el catálogo y aparece como «conectado»
# porque hay clave en el entorno, pero el paquete `@ai-sdk/groq` no viene en
# esta compilación. OpenCode acepta el encargo, se queda mudo y no escribe
# nada. Elegirlo a ciegas es la forma segura de dejar la tarea colgada, así
# que se descartan aunque tengan clave.
_SIN_SOPORTE = frozenset({"groq", "google"})


def _proveedores_no_soportados(version: str = "") -> frozenset:
    """Proveedores que esa versión de OpenCode no puede ejecutar."""
    texto = str(version or "").strip().lower().lstrip("v")
    # En la serie 1.x faltan los adaptadores de Groq y Google. En la serie
    # 2.x el catálogo y los adaptadores cambiaron, así que no se hereda una
    # exclusión medida en otra versión mayor.
    if texto.startswith("2."):
        return frozenset()
    if texto.startswith("1."):
        return set(_SIN_SOPORTE)
    # Sin versión conocida se mantiene el comportamiento conservador de la
    # instalación Docker verificada (1.19.x).
    return set(_SIN_SOPORTE)


# De qué clave habla cada proveedor, para poder decir algo útil cuando no hay
# ninguna puesta. Sacado de `GET /provider`.
_CLAVE_DE = {
    "opencode": "OPENCODE_API_KEY",
    "meta": "META_MODEL_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "groq": "GROQ_API_KEY",
}


def proveedores(
    url: str, username: str = "", password: str = "", timeout: float = 20.0
) -> dict:
    """Qué proveedores ve el servidor. {'ok': bool, 'todos', 'conectados', ...}

    Devuelve `conectados` como lista de identificadores, que es como lo da
    OpenCode.
    """
    if not url:
        return {"ok": False, "error": "Sin URL de servidor."}
    cliente = OpenCodeClient(url, username, password, timeout=timeout)
    try:
        datos = cliente.get("/provider", timeout=timeout)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if not isinstance(datos, dict):
        return {"ok": False, "error": "El catálogo de proveedores vino raro."}

    # `all` llega como LISTA de proveedores, cada uno con su `id`. Antes se
    # trataba como diccionario y reventaba con AttributeError.
    por_id: dict = {}
    bruto = datos.get("all")
    if isinstance(bruto, list):
        for p in bruto:
            if isinstance(p, dict) and p.get("id"):
                por_id[str(p["id"])] = p
    elif isinstance(bruto, dict):
        por_id = {str(k): v for k, v in bruto.items() if isinstance(v, dict)}

    conectados = datos.get("connected")
    if isinstance(conectados, dict):
        lista_conectados = sorted(str(k) for k in conectados)
    elif isinstance(conectados, list):
        lista_conectados = [str(x) for x in conectados]
    else:
        lista_conectados = []

    return {
        "ok": True,
        "todos": por_id,
        "conectados": lista_conectados,
        "default": datos.get("default") or {},
        "total": len(por_id),
    }


def _modelo_gratis(proveedor: dict) -> str:
    """El primer modelo sin coste de un proveedor, si tiene alguno."""
    modelos = proveedor.get("models") or {}
    if not isinstance(modelos, dict):
        return ""
    for nombre in sorted(modelos.keys()):
        coste = (modelos[nombre] or {}).get("cost") or {}
        entrada = coste.get("input")
        salida = coste.get("output")
        if entrada in (0, "0", None) and salida in (0, "0", None):
            return str(nombre)
    return ""


def _elegir_desde_catalogo(por_id: dict, conectados: set, version: str = "") -> dict:
    """Elige un proveedor utilizable dentro de un catálogo ya descargado."""
    no_soportados = _proveedores_no_soportados(version)
    utilizables = [
        pid
        for pid, p in (por_id or {}).items()
        if isinstance(p, dict) and p.get("key") and pid not in no_soportados
    ]
    if not utilizables:
        return {
            "ok": False,
            "error": (
                "Ninguno de los proveedores con clave puesta sirve: "
                + ", ".join(sorted(conectados))
                + ". Pon OPENCODE_API_KEY para usar el Zen de OpenCode, "
                "que trae diez modelos gratis."
            ),
            "pide": ["OPENCODE_API_KEY"],
        }

    orden = [p for p in _PREFERENCIA if p in utilizables]
    orden += [p for p in utilizables if p not in orden]

    for pid in orden:
        proveedor = por_id[pid] or {}
        nombre = _modelo_gratis(proveedor)
        gratis = bool(nombre)
        if not nombre:
            modelos = proveedor.get("models") or {}
            if isinstance(modelos, dict) and modelos:
                nombre = min(modelos.keys())
        if not nombre:
            continue
        return {
            "ok": True,
            "proveedor": pid,
            "modelo": nombre,
            "gratis": gratis,
            "conectado": pid in conectados,
            "ref": {"id": nombre, "providerID": pid},
        }

    return {"ok": False, "error": "OpenCode no tiene ningún proveedor conectado."}


def elegir_modelo(
    url: str,
    username: str = "",
    password: str = "",
    timeout: float = 20.0,
    version: str = "",
) -> dict:
    """Un modelo que OpenCode pueda usar DE VERDAD, sin pedir nada.

    OJO con un detalle que costó trabajo descubrir: que un proveedor esté en la
    lista de «conectados» NO quiere decir que tenga clave. Medido en el
    contenedor con 1.19.0:

        proveedor  claves que pide       ¿conectado?  ¿tiene clave?
        opencode   OPENCODE_API_KEY      sí           NO  -> HTTP 403
        meta       META_MODEL_API_KEY     no           NO
        groq       GROQ_API_KEY           sí           SÍ  (16 modelos)
        google     GEMINI_API_KEY         sí           NO

    Si se eligiera por la lista de conectados, casi siempre caería en
    `opencode`, que es justo el que devuelve 403. Así que se filtra por `key`:
    solo cuentan los que de verdad tienen credencial. De esos se prefiere el de
    OpenCode, y dentro de él el primer modelo gratis.

    Devuelve {"ok", "proveedor", "modelo", "gratis", "ref"} donde `ref` es
    listo para mandarse tal cual en el cuerpo de la sesión.
    """
    cat = proveedores(url, username, password, timeout=timeout)
    if not cat.get("ok"):
        return cat
    return _elegir_desde_catalogo(
        cat.get("todos") or {}, set(cat.get("conectados") or []), version
    )


def _proveedor_para_modelo(por_id: dict, nombre: str, no_soportados: set) -> str:
    """Proveedor utilizable que contiene ese modelo, respetando preferencias."""
    candidatos = [
        pid
        for pid, p in (por_id or {}).items()
        if isinstance(p, dict)
        and p.get("key")
        and pid not in no_soportados
        and isinstance(p.get("models"), dict)
        and nombre in (p.get("models") or {})
    ]
    for pid in _PREFERENCIA:
        if pid in candidatos:
            return pid
    return min(candidatos) if candidatos else ""


def resolver_modelo(
    url: str,
    username: str = "",
    password: str = "",
    solicitado: str = "",
    permitir_automatico: bool = True,
    timeout: float = 20.0,
    version: str = "",
) -> dict:
    """Valida el modelo pedido contra el catálogo real del servidor.

    Un modelo mal puesto no puede llegar a abrir sesión: OpenCode lo acepta
    y deja la tarea colgada. Si `permitir_automatico` es verdad y lo pedido
    no sirve, se elige uno válido; si es falso (el señor lo pidió a mano),
    se falla con el motivo exacto.
    """
    pedido = (solicitado or "").strip()
    cat = proveedores(url, username, password, timeout=timeout)
    if not cat.get("ok"):
        return cat
    por_id = cat.get("todos") or {}
    conectados = set(cat.get("conectados") or [])
    no_soportados = _proveedores_no_soportados(version)
    ref = formatear_modelo(pedido)
    nombre = str((ref or {}).get("id") or "").strip()
    proveedor = str((ref or {}).get("providerID") or "").strip().lower()
    fallo = None
    if ref and nombre:
        if not proveedor:
            proveedor = _proveedor_para_modelo(por_id, nombre, no_soportados)
            if not proveedor:
                fallo = {
                    "ok": False,
                    "error": (
                        f"El modelo '{nombre}' no está en ningún proveedor "
                        "utilizable de este OpenCode."
                    ),
                }
        if fallo is None:
            datos = por_id.get(proveedor)
            if not isinstance(datos, dict):
                fallo = {
                    "ok": False,
                    "error": (
                        f"El proveedor '{proveedor}' no existe en este OpenCode."
                    ),
                }
            elif proveedor in no_soportados:
                fallo = {
                    "ok": False,
                    "error": (
                        f"OPENCODE_MODEL='{pedido}' no sirve en OpenCode "
                        f"{version or 'de este servidor'}: acepta el encargo "
                        "y no lo ejecuta. Pon OPENCODE_MODEL='' para elegir "
                        "uno válido o usa un proveedor soportado con clave."
                    ),
                    "pide": ["OPENCODE_API_KEY"],
                }
            else:
                clave = _CLAVE_DE.get(proveedor, "")
                if not datos.get("key"):
                    fallo = {
                        "ok": False,
                        "error": (
                            f"El proveedor '{proveedor}' no tiene clave en el "
                            "servidor de OpenCode. Pon "
                            f"{clave or 'su clave'} en el servicio agente, no "
                            "solo en el cerebro."
                        ),
                        "pide": [clave] if clave else [],
                    }
                else:
                    modelos = datos.get("models") or {}
                    if not isinstance(modelos, dict) or nombre not in modelos:
                        fallo = {
                            "ok": False,
                            "error": (
                                f"El modelo '{nombre}' no existe en el proveedor "
                                f"'{proveedor}' de este OpenCode."
                            ),
                        }
            if fallo is None:
                final = f"{proveedor}/{nombre}"
                return {
                    "ok": True,
                    "proveedor": proveedor,
                    "modelo": nombre,
                    "gratis": bool(
                        _modelo_gratis(por_id.get(proveedor) or {}) == nombre
                    ),
                    "conectado": proveedor in conectados,
                    "ref": {"id": nombre, "providerID": proveedor},
                    "automatico": False,
                    "solicitado": pedido,
                    "final": final,
                }

    if fallo is not None:
        if pedido and permitir_automatico:
            sustituto = _elegir_desde_catalogo(por_id, conectados, version)
            if sustituto.get("ok"):
                sustituto["automatico"] = True
                sustituto["solicitado"] = pedido
                sustituto["final"] = (
                    f"{sustituto.get('proveedor')}/{sustituto.get('modelo')}"
                )
                return sustituto
        return fallo
    if pedido and permitir_automatico:
        sustituto = _elegir_desde_catalogo(por_id, conectados, version)
        if sustituto.get("ok"):
            sustituto["automatico"] = True
            sustituto["solicitado"] = pedido
            sustituto["final"] = (
                f"{sustituto.get('proveedor')}/{sustituto.get('modelo')}"
            )
            return sustituto
        return sustituto
    if pedido:
        return {
            "ok": False,
            "error": (f"OPENCODE_MODEL='{pedido}' no tiene forma proveedor/modelo."),
        }
    automatico = _elegir_desde_catalogo(por_id, conectados, version)
    if automatico.get("ok"):
        automatico["automatico"] = True
        automatico["solicitado"] = pedido
        automatico["final"] = (
            f"{automatico.get('proveedor')}/{automatico.get('modelo')}"
        )
    return automatico


def formatear_modelo(modelo: str) -> dict:
    """'opencode/space-bunny-free' -> {'providerID': ..., 'id': ...}.

    OpenCode 1.19 define `ModelRef` con required = ["id", "providerID"]. JARVIS
    guarda el modelo como una cadena suelta y lo mandaba tal cual: al no ser
    un objeto, el servidor contestaba `Missing key at ["model"]["id"]` y la
    tarea no arrancaba. Si ya viene en dict, se respeta como esté.
    """
    if isinstance(modelo, dict):
        ref = dict(modelo)
        if ref.get("id") and ref.get("providerID"):
            return ref
        modelo = str(ref.get("id") or ref.get("modelID") or "")
    texto = (modelo or "").strip()
    if not texto:
        return {}
    if "/" in texto:
        proveedor, _, nombre = texto.partition("/")
        if nombre:
            return {"id": nombre, "providerID": proveedor}
    # Sin proveedor explícito: solo el id; OpenCode lo resuelve con el de por
    # defecto del servidor.
    return {"id": texto}


# Modelo de reserva histórico. Programar con el Zen necesita OPENCODE_API_KEY:
# sin clave no se abre sesión a ciegas, porque esa sesión acepta el encargo y
# nunca lo ejecuta. Se conserva la constante por compatibilidad con código que
# la importe, pero `resolver_modelo` ya no la usa como atajo silencioso.
MODELO_DE_RESERVA = "opencode/space-bunny-free"


def ejecutar_cli(
    url: str,
    sesion: str,
    workdir: str,
    prompt: str,
    modelo: str = "",
    agente: str = "build",
    username: str = "",
    password: str = "",
    timeout: float = 3600.0,
    al_proceso=None,
    al_evento=None,
) -> dict:
    """Encarga el trabajo al CLI de OpenCode, que es el camino que funciona.

    POR QUÉ ESTE CAMINO Y NO EL DE LA API
    --------------------------------------
    JARVIS había estado mandando el encargo por la API REST
    (`POST /api/session/{id}/prompt`). Con OpenCode 1.19 ese camino **no
    ejecuta el turno**: se abre la sesión, el encargo se admite (`admittedSeq`,
    evento `session.next.prompted`) y no ocurre nada. Se probaron con y sin
    modelo, con `location` y con `directory`, con y sin agente, y por las rutas
    de verdad y por las de compatibilidad: ninguna arranca el turno.

    Lo decisivo fue esto, medido en el contenedor: **`opencode run --attach`
    contra ese MISMO servidor sí trabaja y escribe ficheros**. El servidor
    estaba bien; lo que no funcionaba era hablarle por HTTP. Con `--session`
    se ata a una sesión que haya creado JARVIS, así que se conservan el
    análisis, el plan y la aprobación, y el trabajo lo hace el CLI.

    Se usa `--format json` para poder contarle al señor lo que va diciendo, y
    se devuelve lo último que escribió para que el resumen no sea inventado.

    `al_proceso` recibe el proceso para que quien llama pueda detenerlo si el
    señor cancela la tarea a mitad.
    """
    cli = cli_path()
    if not cli:
        return {"ok": False, "error": "No se encuentra el CLI de OpenCode."}
    if not (prompt or "").strip():
        return {"ok": False, "error": "El encargo está vacío."}

    # El comando se construye con `opencode_cli`, que pregunta al CLI que
    # flags admite. Antes se hardcodeaba `--attach` y `--auto`:
    #   - `--auto` auto-aprueba los permisos de OpenCode: el sistema de
    #     permisos quedaba como decorado y el panel ofrecia aprobar cosas
    #     que nadie preguntaba.
    #   - `--attach` solo existe en OpenCode v1. En v2 el equivalente es
    #     `--server`, y con `--attach` el comando entero fallaba.
    # La politica de permisos del agente: sin ella, OpenCode va con sus
    # valores por defecto y el agente puede hacer de mas. Se escribe en su
    # carpeta, no en la de la casa.
    if escribir_politica and workdir:
        escribir_politica(workdir)

    if construir_comando is None:
        # Sin el modulo (no deberia pasar) se vuelve al comando de antes,
        # que es el que funciona en OpenCode v1.
        cmd = [cli, "run", "--format", "json", "--dir", workdir]
        if url:
            cmd += ["--attach", url]
        if sesion:
            cmd += ["-s", sesion]
        if modelo:
            cmd += ["-m", modelo]
        if agente:
            cmd += ["--agent", agente]
        cmd.append(prompt)
    else:
        cmd = construir_comando(
            cli,
            prompt,
            workdir=workdir,
            modelo=modelo,
            sesion=sesion,
            server=url or "",
            usuario=username or "",
            password=password or "",
            agente=agente or "",
        )

    env = _oc_env()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
        cwd=workdir if os.path.isdir(workdir) else None,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    textos: list = []
    error = ""
    if al_proceso is not None:
        # Se le pasa el proceso a quien llama para que pueda pararlo si el
        # señor cancela la tarea a mitad.
        try:
            al_proceso(proc)
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "orchestrator/service.py.modulo")

    fin = time.monotonic() + max(60.0, float(timeout or 3600.0))
    linea = ""
    try:
        while time.monotonic() < fin:
            linea = (proc.stdout.readline() if proc.stdout else "") or ""
            if not linea:
                if proc.poll() is not None:
                    break
                continue
            if not linea.startswith("{"):
                continue
            try:
                evento = json.loads(linea)
            except ValueError:
                continue
            if al_evento is not None:
                al_evento(evento)
            if evento.get("type") == "text":
                txt = ((evento.get("part") or {}).get("text") or "").strip()
                if txt:
                    textos.append(txt)
            elif evento.get("type") == "error":
                detalle = evento.get("error") or evento.get("part") or {}
                if isinstance(detalle, dict):
                    datos = detalle.get("data")
                    detalle = (
                        (datos.get("message") if isinstance(datos, dict) else "")
                        or detalle.get("message")
                        or detalle.get("name")
                    )
                error = str(detalle or "OpenCode notificó un error.")[:300]
    except Exception as exc:
        log.debug("leyendo el CLI de OpenCode: %s", exc)
    finally:
        if proc.poll() is None:
            _matar(proc)

    resumen = " ".join(textos).strip() if textos else ""
    return {
        "ok": proc.returncode == 0 and not error,
        "error": error,
        "reply": resumen[-4000:],
        "texto": textos,
        "codigo": proc.returncode,
    }


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _oc_env() -> dict:
    """El entorno de OpenCode: el MINIMO, y sin las claves de la casa.

    ANTES: era `dict(os.environ)`, o sea que el agente recibia TODAS las
    claves (Groq, Gemini, Spotify, el password del NAS, el token de Home
    Assistant). Con una llamada a `env` las leia, y de ahi a un README o a una
    peticion HTTP.

    AHORA: solo lo justo. Las claves de otros proveedores se pasan SOLO si el
    senor las pone a proposito (OPENCODE_KEYS=1 o el fichero opencode.env).
    El servidor de OpenCode necesita sus propias claves en su entorno: la
    clave del Zen no se hereda del cerebro por arte de magia.
    """
    try:
        from entorno_opencode import entorno_minimo

        env = entorno_minimo()
    except Exception:
        env = dict(os.environ)
    # Base de datos propia: la que crea otra versión de OpenCode instalada por
    # el usuario hace fallar a la de JARVIS. Con sesión iniciada no se separa,
    # porque las credenciales viven en esa misma carpeta.
    comun = Path.home() / ".local" / "share" / "opencode" / "auth.json"
    if not env.get("XDG_DATA_HOME") and not comun.exists():
        from config import DATA_DIR

        env["XDG_DATA_HOME"] = str(Path(DATA_DIR) / "opencode-datos")
    return env


def _esperar_registro(segundos: float = 20.0) -> dict | None:
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        datos = read_registration()
        if datos:
            return datos
        time.sleep(0.4)
    return None


def _arrancar_servicio_compartido(presupuesto: float = 20.0) -> dict | None:
    """`opencode service start` y espera a que se registre.

    El presupuesto se lo pasa `ensure()`: antes este reloj era fijo (45 s) y se
    tragaba medio plazo entero antes de que el siguiente intento tuviera sitio.
    """
    cli = cli_path()
    if not cli:
        return None
    fin = time.monotonic() + max(4.0, float(presupuesto or 20.0))
    try:
        r = subprocess.run(
            [cli, "service", "start"],
            capture_output=True,
            text=True,
            timeout=max(4.0, fin - time.monotonic()),
            env=_oc_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except Exception as exc:
        log.warning("no se pudo arrancar el servicio de OpenCode: %s", exc)
        return None

    # Si el comando ha FALLADO no hay registro que llegue: se pierde el
    # tiempo esperándolo y se come el plazo del intento que sí funciona.
    #
    # Medido en el contenedor con opencode 1.19.0: `opencode service start`
    # devuelve código 1 en medio segundo (ese subcomando ya no existe), y antes
    # se seguían esperando 12 s a un fichero que noappears nunca. Con eso, de
    # los 25 s de `ensure()`, al servidor propio —el que sí funciona— le
    # llegaban menos de uno.
    if getattr(r, "returncode", 0) != 0:
        detalle = ((r.stderr or r.stdout or "").strip().splitlines() or [""])[-1]
        log.info(
            "`opencode service start` no funcionó (código %s): %s",
            r.returncode,
            detalle[:120],
        )
        return None

    restante = fin - time.monotonic()
    if restante <= 1.0:
        return None
    return _esperar_registro(min(20.0, restante))


def _arrancar_propio(deadline: float | None = None) -> dict | None:
    """Servidor privado con `opencode serve`, que luego apaga JARVIS.

    OJO con cómo se comprueba que arrancó. Antes se leía la línea que
    imprime el servidor («opencode server listening on http://…») con
    `proc.stdout.readline()`, esperando hasta 30 s. Eso funciona si OpenCode
    escribe cada línea al momento, pero **cuando stdout no es una terminal sino
    una tubería —que es justo lo que pasa en Docker— el proceso BUFFERIZA y
    no suelta nada hasta llenar el búfer**. La `readline()` se quedaba
    bloqueada esperando, y `ensure()` se comía más de minuto y medio sin
    devolver nada: en el contenedor la tarea se quedaba eternamente en
    STARTING_OPENCODE.

    Ahora se sondea el puerto que le hemos pedido, que es lo que de verdad
    dice si el servidor está escuchando, y la salida se lee en un hilo aparte
    solo para dejar rastro en el log. Y se respeta `deadline`.
    """
    global _propio
    cli = cli_path()
    if not cli:
        return None
    if deadline is None:
        deadline = time.monotonic() + 40.0
    puerto = _free_port()
    cmd = [cli, "serve", "--port", str(puerto), "--hostname", "127.0.0.1"]
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_oc_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        log.warning("no se pudo lanzar `opencode serve`: %s", exc)
        return None

    def _escuchar() -> None:
        """Lee la salida del servidor para el log, sin bloquear nada."""
        try:
            for linea in iter(proc.stdout.readline, ""):
                if linea.strip():
                    log.debug("opencode serve: %s", linea.strip()[:160])
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "orchestrator/service.py.modulo")

    threading.Thread(target=_escuchar, daemon=True, name="oc-serve-log").start()

    url = f"http://127.0.0.1:{puerto}"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        estado = health(url, timeout=2.0)
        if estado.get("ok"):
            _propio = {"proc": proc, "url": url}
            return {
                "url": url,
                "_file": "",
                "pid": proc.pid,
                "propio": True,
                "version": estado.get("version", ""),
            }
        time.sleep(0.5)
    _matar(proc)
    return None


def _matar(proc) -> None:
    try:
        proc.kill()
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "orchestrator/service.py.modulo")


def ensure(timeout: float = 25.0) -> dict:
    """Devuelve el servidor de OpenCode disponible, o un error concreto.

    {"ok": True, "url", "username", "password", "source", "pid", "version"}
    {"ok": False, "error": "..."}
    """
    # El plazo se calcula ANTES de coger el candado: es lo que manda en los
    # dos arranques de abajo.
    limite = max(8.0, float(timeout or 25.0))
    deadline = time.monotonic() + limite
    with _lock:
        manual = os.environ.get("OPENCODE_SERVER_URL", "").strip()
        if manual:
            url = manual.rstrip("/")
            estado = health(url, timeout=4.0)
            if estado.get("ok"):
                return {
                    "ok": True,
                    "url": url,
                    "username": "",
                    "password": "",
                    "source": "OPENCODE_SERVER_URL",
                    "pid": estado.get("pid"),
                    "version": estado.get("version", ""),
                }
            return {
                "ok": False,
                "error": "OPENCODE_SERVER_URL no responde: "
                + str(estado.get("error") or "sin detalle"),
            }

        info = read_registration()
        if info:
            endpoint = endpoint_from(info)
            estado = health(
                endpoint["url"], endpoint["username"], endpoint["password"], timeout=4.0
            )
            if estado.get("ok"):
                return {
                    "ok": True,
                    **endpoint,
                    "source": "servicio compartido",
                    "pid": info.get("pid") or estado.get("pid"),
                    "version": estado.get("version", ""),
                }

        # Un plazo único para los dos arranques. Antes cada uno tenía su
        # reloj (45 s y 30 s) y se encadenaban: `ensure(timeout=15)` tardaba
        # más de minuto y medio, y en el contenedor eso dejaba la tarea
        # eternamente en STARTING_OPENCODE.
        #
        # `opencode service` no existe en algunas versiones, y en un contenedor
        # sin gestor de servicios no puede funcionar.
        #
        # Se le da como mucho la mitad del plazo, y siempre dejando al menos
        # esa misma mitad para el servidor PROPIO: ese es el que funciona en
        # Docker, y si el primero se lleva el plazo entero no queda tiempo de
        # nada. Antes, entre esperar un registro que nunca llegaba y el reloj
        # fijo, al propio le tocaban menos de un segundo de 25.
        propio_minimo = max(8.0, limite * 0.5)
        info = None
        if time.monotonic() + propio_minimo < deadline:
            info = _arrancar_servicio_compartido(
                min(20.0, (deadline - time.monotonic()) - propio_minimo)
            )
        if info:
            endpoint = endpoint_from(info)
            estado = health(
                endpoint["url"], endpoint["username"], endpoint["password"], timeout=6.0
            )
            if estado.get("ok"):
                return {
                    "ok": True,
                    **endpoint,
                    "source": "servicio compartido (nuevo)",
                    "pid": info.get("pid") or estado.get("pid"),
                    "version": estado.get("version", ""),
                }

        info = _arrancar_propio(deadline)
        if info:
            return {
                "ok": True,
                "url": info["url"],
                "username": "",
                "password": "",
                "source": "servidor propio de JARVIS",
                "pid": info.get("pid"),
                "version": info.get("version", ""),
            }

        return {
            "ok": False,
            "error": "No hay servidor de OpenCode disponible "
            "(no está instalado, no arranca, o "
            + (
                f"no se encontró {registration_files()[0]}"
                if registration_files()
                else "no se encontró su registro"
            )
            + ").",
        }


def stop_owned() -> None:
    """Apaga solo el servidor que arrancó JARVIS. El compartido no se toca."""
    global _propio
    with _lock:
        if _propio and _propio.get("proc"):
            _matar(_propio["proc"])
        _propio = None


_DESCRIBE_PROBE_LOCK = threading.Lock()
_describe_probe = None


def _health_for_describe(url: str, username: str = "", password: str = "") -> dict:
    global _describe_probe
    key = (url, username, password)
    with _DESCRIBE_PROBE_LOCK:
        if _describe_probe is not None:
            previous, expires, result = _describe_probe
            if previous == key and time.monotonic() < expires:
                return result
        result = health(url, username, password)
        _describe_probe = (key, time.monotonic() + 6, result)
        return result


def describe(arrancar: bool = False) -> dict:
    """Estado del servidor para el panel. Sin inventar nada: si no está, se dice.

    Por defecto NO arranca nada: el panel consulta cada pocos segundos y no
    puede ponerse a levantar servidores de OpenCode por el camino. Solo
    `ensure()` (que usa el adaptador al abrir una tarea) arranca uno.
    """
    cli = cli_path()
    info = read_registration()
    estado = {
        "cli": cli,
        "cli_version": version(cli) if cli else "",
        "registration": info.get("_file", "") if info else "",
        "registered_url": info.get("url", "") if info else "",
    }
    # URL fijada a mano (Docker: el servidor vive en el contenedor `agente`
    # y no hay registro compartido). Solo se pregunta si responde: esto no
    # arranca nada, así que vale para el panel.
    probe = health if arrancar else _health_for_describe
    manual = os.environ.get("OPENCODE_SERVER_URL", "").strip().rstrip("/")
    if manual:
        salud_manual = probe(manual)
        estado.update(
            {
                "ok": bool(salud_manual.get("ok")),
                "url": manual,
                "source": "OPENCODE_SERVER_URL",
                "version": salud_manual.get("version", "") or estado["cli_version"],
                "pid": salud_manual.get("pid"),
            }
        )
        if not salud_manual.get("ok"):
            estado["error"] = "OPENCODE_SERVER_URL no responde: " + str(
                salud_manual.get("error") or "sin detalle"
            )
        return estado
    if not cli and not info:
        estado.update(
            {"ok": False, "error": "OpenCode no está instalado en este equipo."}
        )
        return estado
    endpoint = endpoint_from(info) if info else {}
    salud = (
        probe(
            endpoint.get("url", ""),
            endpoint.get("username", ""),
            endpoint.get("password", ""),
        )
        if endpoint
        else {"ok": False}
    )
    if salud.get("ok"):
        estado.update(
            {
                "ok": True,
                "url": endpoint.get("url", ""),
                "source": "servicio compartido",
                "version": salud.get("version") or estado["cli_version"],
                "pid": info.get("pid") or salud.get("pid"),
            }
        )
        return estado
    if not arrancar:
        estado.update(
            {
                "ok": False,
                "error": "OpenCode está instalado pero su servidor no está en marcha.",
            }
        )
        return estado
    resultado = ensure(timeout=15.0)
    estado.update(
        {
            "ok": bool(resultado.get("ok")),
            "url": resultado.get("url", ""),
            "source": resultado.get("source", ""),
            "version": resultado.get("version", "") or estado["cli_version"],
            "pid": resultado.get("pid"),
        }
    )
    if not resultado.get("ok"):
        estado["error"] = resultado.get("error", "")
    return estado
