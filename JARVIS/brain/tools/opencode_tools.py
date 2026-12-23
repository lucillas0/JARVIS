"""Puente con OpenCode CLI: delega reparaciones con verificación.

opencode_fix(task): snapshot de .py -> ejecuta `opencode run` con modelo
barato -> detecta cambios -> py_compile -> rollback si rompe.
NUNCA toca keys.env, *.db ni credenciales. Solo código del brain.
"""

import logging
import os
import subprocess
from pathlib import Path

log = logging.getLogger("tools.opencode")

# --- Progreso hacia los paneles (sin import circular) -----------------------
# main.py cablea brain.emit aqui al arrancar, igual que hace con
# status.set_emit. Las tools nunca importan main.
_progress_emit = None


def set_progress_emit(fn) -> None:
    """Lo llama main.py una vez: a partir de ahi los jobs emiten pasos."""
    global _progress_emit
    _progress_emit = fn


def _step(task: str, label: str, done: bool = False, error: str = "") -> None:
    fn = _progress_emit
    if fn is None:
        return
    try:
        fn(
            {
                "type": "task_step",
                "task": task[:120],
                "label": label[:240],
                "done": bool(done),
                "error": (error or "")[:240],
            }
        )
    except Exception as e:
        log.debug("progress emit: %s", e)


# Donde esta el CLI de OpenCode. Antes era una ruta de Windows FIJA
# (C:\Users\Lucas\...), asi que en Linux y en Docker `opencode_ask` NUNCA
# encontraba el ejecutable y devolvia "" sin decir nada. Ahora se busca en el
# PATH y, si no, en los sitios de instalacion de cada sistema.
def _buscar_oc_cmd() -> str:
    import shutil

    encontrado = shutil.which("opencode")
    candidatos = [encontrado] if encontrado else []
    if os.name == "nt":
        recursos = Path(__file__).resolve().parents[2]
        candidatos.append(str(recursos / "opencode" / "opencode.exe"))
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidatos.append(os.path.join(appdata, "npm", "opencode.cmd"))
    candidatos += [
        "/usr/local/bin/opencode",
        "/usr/bin/opencode",
        "/opt/homebrew/bin/opencode",
    ]
    for candidato in candidatos:
        if not os.path.isfile(candidato):
            continue
        if os.name == "nt" and candidato.lower().endswith(".cmd"):
            base = os.path.dirname(candidato)
            # npm local usa node_modules/.bin; npm global usa el prefijo.
            modulos = (
                os.path.dirname(base)
                if os.path.basename(base) == ".bin"
                else os.path.join(base, "node_modules")
            )
            nativo = os.path.join(modulos, "opencode-ai", "bin", "opencode.exe")
            if os.path.isfile(nativo):
                return nativo
        return candidato
    return ""


OC_CMD = _buscar_oc_cmd()


# --------------------------------------------------------------------------- #
# El comando y la politica de permisos
# --------------------------------------------------------------------------- #
def _comando(
    cli: str = "",
    prompt: str = "",
    workdir: str = "",
    modelo: str = "",
    sesion: str = "",
    server: str = "",
    agente: str = "",
    auto: bool = False,
) -> list:
    """El comando del CLI de OpenCode, valido para la version instalada.

    Antes se construia a mano con `--dir` y `--auto`:
      - `--dir` solo existe en OpenCode v1. En v2 el flag desaparecio (el
        directorio es la carpeta de trabajo del proceso) y el comando entero
        fallaba con el help y codigo 1.
      - `--auto` auto-aprueba los permisos: deja el sistema de permisos de
        OpenCode como decorado.

    Ahora se pregunta al propio CLI que flags admite y se construye con esos.
    """
    from opencode_cli import construir_comando

    return construir_comando(
        cli or OC_CMD,
        prompt,
        workdir=workdir,
        modelo=modelo,
        sesion=sesion,
        server=server,
        agente=agente,
        auto=auto,
    )


def _politica(carpeta: str, solo_lectura: bool = False) -> str:
    """Escribe la politica de permisos del agente en su carpeta.

    Sin esto, el agente trabaja con los permisos por defecto de OpenCode:
    puede ejecutar comandos, borrar y descargar. La politica le deja hacer
    su trabajo DENTRO de su carpeta y le veta lo que destruye una maquina.

    Con `solo_lectura` (para `opencode_ask`, que es solo una consulta) el
    agente puede leer pero no escribir ni ejecutar nada.
    """
    if not carpeta:
        return ""
    try:
        from opencode_cli import escribir_politica

        return escribir_politica(carpeta, solo_lectura=solo_lectura)
    except Exception:
        return ""


# El modelo se puede cambiar sin tocar codigo con OPENCODE_MODEL.
#
# ANTES estaba fijado a "opencode/muse-spark-1.3-contributor-free". Ese modelo
# YA NO EXISTE en el catálogo de OpenCode 1.19, y el resultado era un error
# seco en cada desarrollo:
#
#     Error: {"name":"UnknownError","data":{"message":"Unexpected server
#              error. Check server logs for details."}}
#
# Los diez modelos gratuitos que quedan en el proveedor `opencode` (el Zen)
# son, medidos en el contenedor:
#   beam-free, big-pickle, deepseek-v4.1-flash-free, glm-5.3-flash-free,
#   longcat-2.5-preview-free, mimo-v2.6-flash-free, nemotron-3-ultra-free,
#   nemotron-3.5-lightning-free, nemotron-3.5-super-vl-free, space-bunny-free
#
# En vez de apuntar a ciegas a un nombre que puede volver a desaparecer, se
# pregunta al propio OpenCode cuál hay. Ver `_modelo_opencode()`.
_OC_MODEL_FALLBACK = "opencode/space-bunny-free"
OC_MODEL = os.environ.get("OPENCODE_MODEL", "").strip() or _OC_MODEL_FALLBACK
# Caché del modelo elegido: no hace falta preguntar a OpenCode cada vez.
_MODELO_CACHE = ""
# Los candidatos, en orden. Se recalcula cada vez que se necesita, porque el
# catalogo de OpenCode cambia (modelos que aparecen y desaparecen).
_CANDIDATOS_CACHE: list = []
OC_TIMEOUT = 480
PROTECT = (
    "keys.env",
    ".env",
    ".db",
    ".db-wal",
    ".db-shm",
    "auth.json",
    "creds.json",
    "opencode_tools.py",
)
# Directorios que OpenCode no pisa jamás (dependencias, venvs, instaladores).
SKIP_DIRS = (
    "node_modules",
    "venv",
    ".venv",
    "dist-installer",
    "win-unpacked",
    "__pycache__",
    ".git",
    "qdrant",
    "wa-session",
)
# Lockfiles: al cerrar el job se cuentan aparte para no ensuciar la lista.
_LOCKFILES = (
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "Cargo.lock",
    "Gemfile.lock",
    "composer.lock",
)


def ensure_opencode(timeout: int = 180) -> bool:
    """Garantiza OpenCode CLI: si falta, intenta instalarlo con npm."""
    if _cli_disponible():
        return True
    # OJO: el paquete npm se llama opencode-ai (el binario, opencode). Con
    # "opencode" a secas el registro devuelve 404 y la autoinstalacion no
    # funciono nunca.
    try:
        import subprocess as _sp

        _sp.run(
            ["npm", "install", "-g", "opencode-ai"],
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except Exception as e:
        log.warning("auto-install opencode: %s", e)
    return bool(_cli_disponible())


def _cli_disponible() -> str:
    """Ruta del CLI si esta, sin instalar nada: comprobar es instantaneo.

    Se usa en el camino caliente (opencode_build). La autoinstalacion con npm
    tarda minutos y bloquea al servidor: solo la intenta opencode_fix, que ya
    era sincrono de por si.
    """
    if os.path.isfile(OC_CMD):
        return OC_CMD
    try:
        import shutil as _sh

        for cand in ("opencode.cmd", "opencode.exe", "opencode"):
            ruta = _sh.which(cand)
            if ruta:
                return ruta
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/opencode_tools.py.modulo")
    return ""


def _prompt_proyecto(objetivo: str, workdir: str) -> str:
    # .replace y no .format: el objetivo lo escribe el señor y puede traer
    # llaves, que con .format revientan con KeyError.
    return BUILD_PROMPT.replace("{workdir}", workdir).replace("{objetivo}", objetivo)


REPAIR_PROMPT = """Eres el reparador del asistente JARVIS (repo Python en {workdir}).
Intento número {attempt}: NO te rindas, los intentos anteriores fallaron.

ERROR:
- origen: {source}
- mensaje: {error}
- contexto:
{context}

REGLAS DURAS:
1. Solo puedes editar ficheros .py/.js/.html/.css del CÓDIGO FUENTE (brain/,
   app/ui/, app/splash/, app/setup-wizard/). PROHIBIDO tocar keys.env,
   .env, *.db, credenciales, tokens, opencode_tools.py, o borrar nada.
2. PROHIBIDO entrar en node_modules, venv, dist-installer, win-unpacked,
   __pycache__, .git, qdrant o wa-session (ni leer ni escribir).
3. Cambios mínimos que eliminen la causa raíz (no parches cosméticos).
4. No añadas dependencias nuevas. No cambies firmas públicas.
5. Si falta una capacidad (el error dice "no tengo herramienta" o similar),
   crea la herramienta en brain/tools/custom_tools.py como entrada CUSTOM_TOOLS
   con handler + risk_level + description, y avisa que hay que recargar.
6. Al terminar, resume en 3 líneas: causa, ficheros tocados, verificación.
7. Si no puedes repararlo con seguridad, di "NO-FIX: <motivo>" y no toques nada.
"""

BUILD_TOOL_PROMPT = """Eres el ingeniero del asistente JARVIS (repo Python en {workdir}).

FALTA UNA CAPACIDAD:
- origen: {source}
- petición/error: {error}
- contexto:
{context}

TAREA: crea la herramienta que falta en brain/tools/custom_tools.py.
Añade un handler `def <nombre>_handler(params: dict) -> dict:` que haga el trabajo
de verdad (sin inventar datos: si necesita un dato real, obténlo del sistema) y
una entrada en CUSTOM_TOOLS con este formato exacto:
{{"name": "<nombre>", "risk_level": "low|medium|sensitive",
  "requires_confirmation": False, "parameters": {{}},
  "description": "...", "label": "...", "handler": <nombre>_handler}}
Usa risk_level sensitive + requires_confirmation True si borra, apaga o toca red.
PROHIBIDO tocar keys.env, .env, *.db o credenciales. Sin dependencias nuevas.
Al terminar resume: nombre de la tool, ficheros tocados, verificación.
Si es imposible con seguridad, di "NO-FIX: <motivo>".
"""


def _keys_env() -> dict:
    env = dict(os.environ)
    try:
        base = env.get("APPDATA", "")
        p = os.path.join(base, "JARVIS", "keys.env") if base else ""
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if line and "=" in line and not line.startswith("#"):
                        k, _, v = line.partition("=")
                        if k.strip() and v.strip():
                            env[k.strip()] = v.strip()
    except Exception as e:
        log.debug("opencode keys: %s", e)
    return env


def _snapshot(root: str) -> dict:
    """Una foto de la carpeta, de TODO lo que hay dentro.

    ANTES: solo se fotografiaban ocho extensiones (.py, .js, .ts, .json,
    .html, .css, .md, .txt, .cjs). Eso significaba que `keys.env`, `.env` y
    `*.db` NO entraban en la instantanea: si el agente los tocaba, ni se
    detectaba ni se podia restaurar.

    AHORA: se photographia todo, sin filtro de extensiones. Es la unica
    manera de que el veto de verdad funcione.
    """
    import hashlib

    snap: dict = {}
    try:
        base = Path(root)
        if not base.is_dir():
            return snap
        for ruta in base.rglob("*"):
            try:
                if not ruta.is_file():
                    continue
                # Los .ocbak son copias nuestras: no se fotografian.
                if ruta.name.endswith(".ocbak"):
                    continue
                datos = ruta.read_bytes()
                snap[str(ruta)] = hashlib.sha256(datos).hexdigest()
            except OSError:
                continue
    except Exception:
        return snap
    return snap


def _restore(snapshot: dict) -> None:
    """Rollback: devuelve los ficheros a su estado previo."""
    for p, h in snapshot.items():
        try:
            with open(p, "rb") as f:
                import hashlib

                if hashlib.sha256(f.read()).hexdigest() == h:
                    continue
            bak = p + ".ocbak"
            if os.path.isfile(bak):
                import shutil

                shutil.copy2(bak, p)
                log.warning("opencode rollback: %s", p)
        except Exception as e:
            log.debug("rollback %s: %s", p, e)


def _ficheros_sensibles() -> list:
    """Los ficheros de credenciales que hay AHORA en este equipo.

    Se listan de verdad (no una lista de nombres inventada) para poder
    fotografiarlos y restaurarlos si el agente los toca.
    """
    rutas = []
    carpetas = []
    # La variable de entorno PRIME: `Config` guarda los valores en el momento
    # de importarse, asi que si alguien cambia JARVIS_DATA_DIR despues, ahi
    # sigue el valor viejo. Y lo que vale es lo de ahora.
    for variable in ("JARVIS_DATA_DIR", "BRAIN_DIR"):
        valor = (os.environ.get(variable) or "").strip()
        if valor and valor not in carpetas:
            carpetas.append(valor)
    try:
        from config import Config

        for atributo in ("DATA_DIR", "BRAIN_DIR"):
            valor = getattr(Config, atributo, "") or ""
            if valor and str(valor) not in carpetas:
                carpetas.append(str(valor))
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/opencode_tools.py.modulo")
    if not carpetas:
        carpetas.append(os.getcwd())
    for carpeta in carpetas:
        for nombre in (
            "keys.env",
            ".env",
            ".env.bak",
            "jarvis.db",
            "jarvis.db-wal",
            "jarvis.db-shm",
            "jarvis.token",
            "auth.json",
            "creds.json",
        ):
            ruta = os.path.join(carpeta, nombre)
            if os.path.isfile(ruta):
                rutas.append(ruta)
    try:
        home = os.path.expanduser("~")
        for trozo in (
            (".local", "share", "opencode", "auth.json"),
            (".config", "opencode", "auth.json"),
        ):
            ruta = os.path.join(home, *trozo)
            if os.path.isfile(ruta):
                rutas.append(ruta)
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/opencode_tools.py.modulo")
    return rutas


# El arbol de JARVIS: lo que NO se puede tocar.
#
# Hay tres capas protegiendo al agente (la politica de permisos de
# OpenCode, el guardian del shell y la carpeta de proyectos fuera del
# repo), pero las tres son reglas que se comprueban. Esta es la cuarta:
# una COPIA de los ficheros de codigo, para poder volver a ponerlos como
# estaban si el agente los tocara.
#
# Medido: en una prueba, el agente escribio dentro del repositorio
# (el arbol de JARVIS, el data dir) y llegó a cambiar un fichero de
# codigo de unTools de OpenCode que rompia el fichero. Con la politica
# 'external_directory: deny' el write deberia haberlo parado, pero
# depender de que la regla se cumpla NO es una garantia.
#
# Por que se copian solo los ficheros de codigo y no todo: el arbol
# entero son cientos de MB (Qdrant, los modelos de voz, los proyectos).
# Y lo que hay que proteger de verdad es el codigo.
_ARBOL_PROTEGIDO = (
    "*.py",
    "*.js",
    "*.mjs",
    "*.json",
    "*.html",
    "*.css",
    "*.yml",
    "*.yaml",
    "*.sh",
    "*.bat",
    "*.cmd",
)


def _ficheros_a_proteger() -> list:
    """Los ficheros de codigo de JARVIS que hay que poder restaurar."""
    salida = []
    for base in (
        Path(__file__).resolve().parent.parent,  # brain/
        Path(__file__).resolve().parent.parent.parent / "app" / "ui",
    ):
        if not base.is_dir():
            continue
        for patron in _ARBOL_PROTEGIDO:
            try:
                salida.extend(
                    p
                    for p in base.rglob(patron)
                    if "__pycache__" not in str(p)
                    and "node_modules" not in str(p)
                    and "vendor" not in str(p)
                )
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "opencode_tools.ficheros")
                continue
    return sorted(set(salida))


def _foto_arbol() -> dict:
    """Una copia de los ficheros de codigo, para poder restaurarlos."""
    import hashlib
    import tempfile

    foto = {}
    try:
        temporal = Path(tempfile.mkdtemp(prefix="jarvis-arbol-"))
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "opencode_tools.foto.tmp")
        return {}
    for p in _ficheros_a_proteger():
        try:
            if not p.is_file() or p.stat().st_size > 2_000_000:
                continue
            datos = p.read_bytes()
            destino = temporal / hashlib.sha1(str(p).encode()).hexdigest()
            destino.write_bytes(datos)
            foto[str(p)] = (destino, hashlib.sha1(datos).hexdigest())
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "opencode_tools.foto.fichero")
            continue
    foto["_raiz"] = str(temporal)
    return foto


def _restaura_arbol(foto: dict) -> list:
    """Devuelve los ficheros de codigo que el agente toco, ya puestos como
    estaban. Devuelve la lista de lo que cambio (para decirlo)."""
    import hashlib
    import shutil

    if not foto:
        return []
    raiz = foto.pop("_raiz", "")
    tocados = []
    for ruta, (copia, _) in foto.items():
        try:
            p = Path(ruta)
            origen = Path(copia)
            if not origen.is_file():
                continue
            # Si el agente lo borro, se vuelve a poner.
            if not p.is_file():
                tocados.append(ruta + " (borrado, restaurado)")
                p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origen, p)
                continue
            ahora = hashlib.sha1(p.read_bytes()).hexdigest()
            if ahora == hashlib.sha1(origen.read_bytes()).hexdigest():
                continue
            tocados.append(ruta)
            shutil.copy2(origen, p)
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "opencode_tools.restaura")
            continue
    try:
        if raiz:
            shutil.rmtree(raiz, ignore_errors=True)
    except Exception as exc:
        log.debug("no se pudo limpiar el directorio temporal %s: %s", raiz, exc)
    return tocados


def _foto_sensibles() -> dict:
    """Foto de los ficheros de credenciales: su contenido, para poder
    devolverlos tal cual estaban.

    Antes se guardaba solo el HASH, y con un hash no se puede restaurar: se
    sabe que el fichero cambio, pero no se sabe como estaba. Guardando los
    bytes, la restauracion es exacta.
    """
    import hashlib

    foto = {}
    for ruta in _ficheros_sensibles():
        try:
            with open(ruta, "rb") as f:
                datos = f.read()
        except OSError:
            continue
        foto[ruta] = {"hash": hashlib.sha256(datos).hexdigest(), "datos": datos}
    return foto


def _veto_sensibles(foto: dict) -> list:
    """Restaura los ficheros de credenciales que el agente haya tocado.

    Devuelve la lista de los que se restauraron. Esto es un VETO de verdad,
    no un filtro de informe: antes el cambio se quedaba y ni se reportaba.
    """
    restaurados = []
    if not foto:
        return restaurados
    import hashlib

    for ruta, info in foto.items():
        esperado = info.get("hash") if isinstance(info, dict) else info
        try:
            with open(ruta, "rb") as f:
                actual = hashlib.sha256(f.read()).hexdigest()
            if actual == esperado:
                continue
        except OSError:
            continue
        # Ha cambiado: se devuelve el contenido ORIGINAL, que es lo que se
        # guardo en la foto.
        try:
            with open(ruta, "wb") as f:
                f.write(info["datos"])
            restaurados.append(ruta)
            log.warning("veto: el agente habia tocado %s; restaurado", ruta)
        except (OSError, KeyError) as exc:
            log.error("veto: no se pudo restaurar %s: %s", ruta, exc)
            restaurados.append(f"{ruta} (NO se pudo restaurar)")
    return restaurados


def _brain_dir() -> str:
    try:
        from config import BRAIN_DIR

        return str(BRAIN_DIR)
    except Exception:
        return os.getcwd()


def _claude():
    """El módulo de Claude Code si es el motor de trabajo; si no, None."""
    from orchestrator import claude_code
    from orchestrator.adapter import OpenCodeAdapter

    return claude_code if OpenCodeAdapter._usa_claude() else None


def opencode_fix(task: str, timeout: int = OC_TIMEOUT, workdir: str = "") -> dict:
    """Ejecuta OpenCode con la tarea. Devuelve {ok, output, files, error}."""
    workdir = workdir or _brain_dir()
    claude = _claude()
    if claude is None and not ensure_opencode():
        return {
            "ok": False,
            "error": "OpenCode CLI no instalado (auto-instalación falló).",
        }
    # Jaula: el trabajo siempre ocurre dentro de workdir; fuera de estos
    # directorios OpenCode no escribe aunque lo intente (rollback + veto).
    before = _snapshot(workdir)
    try:
        import shutil as _sh

        for p in before:
            try:
                _sh.copy2(p, p + ".ocbak")
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "tools/opencode_tools.py.modulo")
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/opencode_tools.py.modulo")
    full_task = task  # ya viene con rol+reglas desde selfheal
    # La politica de permisos se escribe ANTES de la foto: sin ella,
    # OpenCode va con sus valores por defecto y el agente puede hacer de mas.
    # Y sin `--auto`, que auto-aprueba todo lo que no este denegado.
    if claude is None:
        _politica(workdir)
    try:
        if claude is not None:
            # Sin terminal: la reparación puede saltar sola (autorreparación).
            res = claude.ejecutar_claude(
                workdir, full_task, timeout=timeout,
                herramientas=["Read", "Edit", "Write", "Glob", "Grep"],
            )
            if not res["ok"]:
                _restore(before)
                return {"ok": False, "error": res["error"]}
        r = subprocess.CompletedProcess([], 0, res["reply"], "") if claude else subprocess.run(
            _comando(
                cli=OC_CMD,
                prompt=full_task,
                workdir=workdir,
                modelo=_modelo_opencode(OC_CMD),
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_keys_env(),
            cwd=workdir,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "OpenCode tardó demasiado."}
    except Exception as e:
        return {"ok": False, "error": f"No pude lanzar OpenCode: {e}"}
    out = (r.stdout or "")[-2000:]
    if "NO-FIX" in out:
        return {"ok": False, "error": "OpenCode declinó: " + out[-300:]}
    after = _snapshot(workdir)
    changed = [p for p in after if after.get(p) != before.get(p)]
    changed = [
        p
        for p in changed
        if not any(x in p.replace("\\", "/") for x in PROTECT)
        and not any(s in p.replace("\\", "/") for s in SKIP_DIRS)
    ]
    # Limpieza de copias de seguridad de runs previos (no son cambios).
    changed = [p for p in changed if not p.endswith(".ocbak")]
    # La politica de permisos la escribe JARVIS, no el agente: no cuenta
    # como trabajo suyo.
    changed = [p for p in changed if Path(p).name != "opencode.json"]
    if not changed:
        _restore(before)
        return {"ok": False, "error": "OpenCode no modificó ningún fichero."}
    # verifica sintaxis de lo tocado (.py y .js)
    import py_compile

    bad = []
    for p in changed:
        try:
            if p.endswith(".py"):
                py_compile.compile(p, doraise=True)
            elif p.endswith(".js"):
                import subprocess as _sp2

                r2 = _sp2.run(
                    ["node", "--check", p],
                    capture_output=True,
                    timeout=60,
                    creationflags=getattr(_sp2, "CREATE_NO_WINDOW", 0),
                    check=False,
                )
                if r2.returncode != 0:
                    bad.append((p, (r2.stderr or "")[:150]))
        except Exception as e:
            bad.append((p, str(e)[:150]))
    if bad:
        _restore(before)
        return {
            "ok": False,
            "error": "Sintaxis rota en: "
            + ", ".join(f"{p}: {e}" for p, e in bad)
            + " (revertido)",
        }
    # Limpia los .ocbak de este run (ya verificados).
    for p in before:
        try:
            if os.path.isfile(p + ".ocbak"):
                os.remove(p + ".ocbak")
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "tools/opencode_tools.py.modulo")
    return {"ok": True, "output": out[-800:], "files": changed}


BUILD_PROMPT = """Eres el programador del asistente JARVIS. Te piden un proyecto nuevo
desde cero en {workdir} (esa carpeta ya existe y esta vacia o con lo justo).

PROYECTO PEDIDO:
{objetivo}

REGLAS DURAS:
1. Trabaja SOLO dentro de {workdir}. PROHIBIDO salir de ahi, tocar keys.env,
   .env, *.db, credenciales, tokens o borrar nada fuera del proyecto.
2. Sin dependencias pesadas ni raras: lo normal es un proyecto pequeno que se
   pueda abrir y usar. Si necesita instalar algo, que sea con el gestor
   habitual (npm install / pip install) y quede anotado en un README.
3. Codigo que funcione a la primera: al terminar, el proyecto debe arrancar
   con UN comando (anotalo en README.md: como instalar y como arrancar).
4. Estructura minima y clara: README.md, el codigo y nada mas que haga falta.
5. Al terminar resume en 5 lineas: que hace, ficheros creados, como arrancar,
   que falta (si falta algo, dilo, no lo inventes).
6. Habla poco mientras trabajas: cada fichero que crees o pruebes deja rastro
   en tu salida para que se vea el avance.
"""


def _dir_proyectos() -> str:
    """Carpeta donde viven los proyectos que JARVIS desarrolla."""
    # La carpeta de proyectos nunca esta dentro del codigo de JARVIS.
    # Ver brain/carpeta_proyectos.py: en el escritorio, DATA_DIR esta
    # dentro del repositorio, y el agente escribia ahi.
    try:
        from carpeta_proyectos import carpeta_de_proyectos

        base = str(carpeta_de_proyectos())
    except Exception:
        try:
            from config import DATA_DIR

            base = os.path.join(str(DATA_DIR), "proyectos")
        except Exception:
            base = os.path.join(os.getcwd(), "proyectos")
    try:
        os.makedirs(base, exist_ok=True)
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/opencode_tools.py.modulo")
    return base


def _modelo_opencode(cli: str = "") -> str:
    """Qué modelo usar, preguntándoselo al propio OpenCode.

    Un nombre de modelo escrito a mano se queda viejo enseguida. El valor de
    por defecto era `opencode/muse-spark-1.3-contributor-free`, que **ya no
    existe** en el catálogo de 1.19, con lo cual cada desarrollo moría con un
    error que no explicaba nada:

        Error: {"name":"UnknownError","data":{"message":"Unexpected server
                 error. Check server logs for details."}}

    Ahora se le pregunta a OpenCode con su propio comando, que lista lo que
    tiene sin necesidad de servidor:

        opencode models opencode
        opencode/beam-free
        opencode/big-pickle
        opencode/deepseek-v4.1-flash-free
        opencode/glm-5.3-flash-free
        ...

    Se coge el primero que sea gratuito. Y como el catálogo cambia (el
    19-10-2026 ya tenía uno más que el día antes), queda demostrado que
    escribir el nombre a mano no vale.

    Este módulo NO puede depender del orquestador: `opencode_build` es el
    camino de reserva, el que va sin pensar la idea, y si dependiera del
    orquestador se juntaría con el camino bueno. Por eso se pregunta al CLI
    directamente y no se arranca ningún servidor.
    """
    if os.environ.get("OPENCODE_MODEL", "").strip():
        return os.environ["OPENCODE_MODEL"].strip()
    global _MODELO_CACHE
    candidatos = _modelos_opencode(cli)
    if not candidatos:
        return _OC_MODEL_FALLBACK
    _MODELO_CACHE = candidatos[0]
    return _MODELO_CACHE


def _modelos_opencode(cli: str = "") -> list:
    """Los modelos gratuitos de OpenCode, en orden de preferencia.

    Se le pregunta al propio OpenCode (`opencode models opencode`), y se
    ordenan: primero los que se han pedido, luego los que suenan a modelo
    serio de verdad, y el resto.

    OJO: que esten en la lista NO quiere decir que funcionen. En 1.19.0, de
    los diez gratuitos, tres fallaban con un error que no decia nada
    ("Unexpected server error"). Por eso la lista es de CANDIDATOS: si uno
    falla al ejecutar, se prueba el siguiente.
    """
    global _CANDIDATOS_CACHE
    if _CANDIDATOS_CACHE:
        return list(_CANDIDATOS_CACHE)
    cli = cli or _cli_disponible()
    if not cli:
        return []
    try:
        r = subprocess.run(
            [cli, "models", "opencode"],
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        lineas = [l.strip() for l in (r.stdout or "").splitlines()]
        gratuitos = [
            l
            for l in lineas
            if "/" in l and l.split("/", 1)[1].lower().endswith("-free")
        ]
        if not gratuitos:
            return []
        # El orden de "preferidos" MANDA, no es solo un filtro: asi el
        # primero es el que se ha pedido, y no el que alphabetically toque.
        #
        # "muse" va el primero porque es el modelo que se ha pedido, y el
        # que el proyecto tenia escrito a mano. Con el puesto aqui, si
        # OpenCode lo da roto, se cae al siguiente.
        #
        # Y una nota: con "muse-spark-1.3-contributor-free" escrito a mano
        # el desarrollo moria con un error que no decia nada, porque ese
        # modelo no existia en la version 1.19.0 de hace unos dias. El
        # catalogo cambia; un nombre a mano es una apuesta.
        orden = (
            "muse",
            "glm",
            "deepseek",
            "qwen",
            "minimax",
            "nemotron",
            "longcat",
            "mimo",
            "step",
            "ling",
        )

        def _clave(m):
            bajo = m.lower()
            for i, clave in enumerate(orden):
                if clave in bajo:
                    return (i, m)
            return (len(orden), m)

        _CANDIDATOS_CACHE = sorted(gratuitos, key=_clave)
        log.info("modelos gratuitos de OpenCode: %s", ", ".join(_CANDIDATOS_CACHE[:6]))
        return list(_CANDIDATOS_CACHE)
    except Exception as e:
        log.debug("no se pudo preguntar a OpenCode su modelo: %s", e)
        return []


def _sanitizar_proyecto(nombre: str) -> str:
    """Nombre seguro para carpeta. Sin rutas, sin puntos, sin sorpresas."""
    n = (nombre or "").strip().lower().replace(" ", "-")
    n = "".join(c for c in n if c.isascii() and (c.isalnum() or c in ("-", "_")))
    return n[:40] or "proyecto"


_JOBS: dict = {}
_JOBS_LOCK = None


def _jobs_lock():
    global _JOBS_LOCK
    if _JOBS_LOCK is None:
        import threading

        _JOBS_LOCK = threading.Lock()
    return _JOBS_LOCK


def _resumen_linea(obj) -> str:
    """Una linea JSON de `opencode run --format json` -> texto corto.

    El esquema exacto de OpenCode puede cambiar entre versiones, asi que no se
    ata a ningun campo: prueba las claves habituales y si no hay nada, pasa.
    """
    if not isinstance(obj, dict):
        return ""
    for k in ("text", "message", "content", "title", "summary"):
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:160]
    t = str(obj.get("type", "") or "")
    nombre = str(obj.get("name", "") or obj.get("tool", "") or "")
    if t and "step" in t:
        return f"Paso: {nombre or t}"[:160]
    if nombre and any(w in t for w in ("tool", "call", "exec", "write", "edit")):
        return f"{nombre}"[:160]
    return ""


def _es_paso_importante(texto: str) -> bool:
    t = (texto or "").lower()
    return any(
        w in t
        for w in (
            "crea",
            "creado",
            "creando",
            "modifica",
            "modificado",
            "escrib",
            "instala",
            "instalado",
            "instalando",
            "ejecuta",
            "probando",
            "prueba",
            "error",
            "fallo",
            "completado",
            "terminado",
            "readme",
            "fichero",
            "archivo",
            "carpeta",
            "create",
            "write",
            "edit",
            "install",
            "test",
            "error",
            "done",
            "complete",
        )
    )


def _matar_arbol(proc) -> None:
    """Mata el proceso y sus hijos (opencode lanza npm/node por debajo).

    Sin esto, matar al padre deja huerfanos compilando en segundo plano y el
    panel dice "detenido" mientras la CPU sigue ardiendo.
    """
    try:
        import psutil as _ps

        try:
            root = _ps.Process(proc.pid)
            for hijo in root.children(recursive=True):
                try:
                    hijo.kill()
                except Exception as _exc:
                    from errores import silenciado

                    silenciado(_exc, "tools/opencode_tools.py.modulo")
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "tools/opencode_tools.py.modulo")
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/opencode_tools.py.modulo")
    try:
        proc.kill()
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/opencode_tools.py.modulo")


def _comando_opencode(cli: str, modelo: str, workdir: str, prompt: str) -> list:
    """El comando del CLI para un modelo concreto."""
    _politica(workdir)
    return _comando(cli=cli, prompt=prompt, workdir=workdir, modelo=modelo)


def _ejecutar_job(job: dict, cmd, env: dict, timeout: int) -> None:
    """Corre el agente en un hilo: emite pasos y cierra la tarea al final.

    El timeout se mide con el RELOJ, no con las vueltas del bucle: antes se
    restaba uno por linea leida, asi que un agente hablador moria a los pocos
    segundos y uno callado colgaba el hilo para siempre (readline bloquea).
    Ahora un lector aparte encola las lineas y este bucle solo vigila el
    reloj y si el proceso sigue vivo.

    `cmd` puede ser un comando o una lista de comandos (uno por modelo
    candidato): si el primero falla sin dejar nada escrito, se prueba el
    siguiente.
    """
    import time as _t

    task = job["task"]
    workdir = job["workdir"]
    job["estado"] = "ejecutando"
    job["inicio"] = _t.time()
    # Un comando o varios: si el primero falla sin dejar nada escrito, se
    # prueba el siguiente (que sera otro modelo).
    comandos = cmd if (cmd and isinstance(cmd[0], list)) else [cmd]
    for intento, comando in enumerate(comandos):
        _intento_un_modelo(job, comando, env, timeout, intento, len(comandos))
        # Si ha salido bien (o ha_avanzado), no hay que probar otro.
        # OJO: el estado que pone el intento es "completado" (la palabra que
        # usa el resto del proyecto). Antes solo se comparaba con "hecho", que
        # no existe: el bucle no salia nunca y probaba los 11 modelos
        # gratuitos en cascada sobre el mismo proyecto.
        if job.get("estado") in ("hecho", "completado", "fallido", "cancelado"):
            if job.get("estado") in ("hecho", "completado"):
                return
            # Fallo: si no ha escrito nada y queda otro modelo, se prueba.
            if not _ha_escrito_algo(workdir) and intento + 1 < len(comandos):
                log.info(
                    "el modelo %s no ha servido; se prueba el siguiente",
                    _modelo_del_comando(comando),
                )
                _step(task, "Ese modelo no ha funcionado; se prueba otro.")
                job["estado"] = "ejecutando"
                continue
            return
    return


def _modelo_del_comando(comando: list) -> str:
    for i, a in enumerate(comando):
        if a == "-m" and i + 1 < len(comando):
            return comando[i + 1]
    return "?"


def _ha_escrito_algo(workdir: str) -> bool:
    """¿El agente ha dejado algo escrito? Si no, el modelo no sirvio."""
    try:
        import pathlib

        base = pathlib.Path(workdir)
        for _ in base.rglob("*"):
            if _.is_file() and _.name != "README.md":
                return True
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/opencode_tools.py.modulo")
    return False


def _intento_un_modelo(
    job: dict, cmd, env: dict, timeout: int, intento: int, total: int
) -> None:
    """Un intento con un modelo. El cuerpo es el que tenia _ejecutar_job."""
    import queue as _q
    import threading as _th
    import time as _t

    task = job["task"]
    workdir = job["workdir"]
    _step(task, "Agente OpenCode en marcha", done=False)
    job["estado"] = "ejecutando"
    job["inicio"] = _t.time()
    ultimo_emit = 0.0
    salida: list = []
    try:
        p = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=workdir,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        job["pid"] = p.pid
        job["proc"] = p
        cola: _q.Queue = _q.Queue()

        def _lector():
            try:
                while True:
                    linea = p.stdout.readline()
                    if not linea:
                        break
                    cola.put(linea)
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "tools/opencode_tools.py.modulo")

        _th.Thread(target=_lector, daemon=True, name=f"oc-lector-{job['id']}").start()
        limite = _t.monotonic() + max(1, timeout)
        while True:
            while True:
                try:
                    linea = cola.get_nowait()
                except Exception:
                    break
                salida.append(linea)
                if len(salida) > 400:
                    salida = salida[-400:]
                texto = ""
                s = linea.strip()
                if s.startswith("{"):
                    try:
                        import json as _js

                        texto = _resumen_linea(_js.loads(s))
                    except Exception:
                        texto = ""
                if not texto and len(s) > 4 and not s.startswith("{"):
                    texto = s[:160]
                ahora = _t.time()
                if texto and (_es_paso_importante(texto) or (ahora - ultimo_emit) > 20):
                    ultimo_emit = ahora
                    _step(task, texto)
            if job.get("cancelado"):
                _matar_arbol(p)
                job["estado"] = "cancelado"

                # Si el agente toco el codigo de JARVIS, se devuelve a su sitio.
                # Esto no es una regla que se compruebe: es la garantia.
                try:
                    _tocados = _restaura_arbol(job.get("arbol") or {})
                    if _tocados:
                        log.warning(
                            "el agente toco %d ficheros de codigo de JARVIS; "
                            "se han restaurado",
                            len(_tocados),
                        )
                except Exception as exc:
                    log.debug("no pude restaurar el arbol: %s", exc)
                job["error"] = "Detenido por el usuario."
                _step(task, "Proyecto detenido por el usuario.", done=True)
                _cerrar_job(job, False, "Proyecto detenido por el usuario.")
                return
            if p.poll() is not None:
                break
            if _t.monotonic() >= limite:
                _matar_arbol(p)
                job["estado"] = "fallido"

                # Si el agente toco el codigo de JARVIS, se devuelve a su sitio.
                # Esto no es una regla que se compruebe: es la garantia.
                try:
                    _tocados = _restaura_arbol(job.get("arbol") or {})
                    if _tocados:
                        log.warning(
                            "el agente toco %d ficheros de codigo de JARVIS; "
                            "se han restaurado",
                            len(_tocados),
                        )
                except Exception as exc:
                    log.debug("no pude restaurar el arbol: %s", exc)
                job["error"] = "Tardo demasiado y se detuvo."
                _step(task, "Se detuvo por tiempo.", done=True, error=job["error"])
                _cerrar_job(job, False)
                return
            _t.sleep(0.5)
        resto_out = "".join(salida)[-2000:]
        if p.returncode not in (0, None):
            job["estado"] = "fallido"

            # Si el agente toco el codigo de JARVIS, se devuelve a su sitio.
            # Esto no es una regla que se compruebe: es la garantia.
            try:
                _tocados = _restaura_arbol(job.get("arbol") or {})
                if _tocados:
                    log.warning(
                        "el agente toco %d ficheros de codigo de JARVIS; "
                        "se han restaurado",
                        len(_tocados),
                    )
            except Exception as exc:
                log.debug("no pude restaurar el arbol: %s", exc)
            job["error"] = f"OpenCode termino con codigo {p.returncode}."
            _step(task, "OpenCode termino con error.", done=True, error=job["error"])
            _cerrar_job(job, False)
            return
        # Ficheros nuevos o tocados dentro del proyecto. Los lockfiles se
        # cuentan aparte: son ruido del gestor de paquetes, no trabajo.
        after = _snapshot(workdir)
        todos = sorted(p for p in after if after.get(p) != job["before"].get(p))
        lock = [p for p in todos if os.path.basename(p) in _LOCKFILES]
        changed = [p for p in todos if p not in lock]
        # Verifica sintaxis de lo tocado (mismo criterio que opencode_fix).
        import py_compile

        bad = []
        avisos = []
        for f in changed:
            try:
                if f.endswith(".py"):
                    py_compile.compile(f, doraise=True)
            except Exception as e:
                bad.append(f"{os.path.basename(f)}: {str(e)[:100]}")
        _hay_node = False
        try:
            import shutil as _sh

            _hay_node = bool(_sh.which("node"))
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "tools/opencode_tools.py.modulo")
        for f in changed:
            if f.endswith(".js") and _hay_node:
                try:
                    import subprocess as _sp2

                    r2 = _sp2.run(
                        ["node", "--check", f],
                        capture_output=True,
                        timeout=60,
                        creationflags=getattr(_sp2, "CREATE_NO_WINDOW", 0),
                        check=False,
                    )
                    if r2.returncode != 0:
                        bad.append(f"{os.path.basename(f)}: sintaxis JS")
                except Exception as e:
                    avisos.append(f"{os.path.basename(f)}: no comprobado ({e})")
        if any(f.endswith(".js") for f in changed) and not _hay_node:
            avisos.append("JS sin comprobar: no hay node en este equipo")
        job["ficheros"] = [os.path.relpath(p, workdir) for p in changed]
        if avisos:
            job["resumen"] = "Avisos: " + "; ".join(avisos[:4])
        if bad:
            job["estado"] = "fallido"

            # Si el agente toco el codigo de JARVIS, se devuelve a su sitio.
            # Esto no es una regla que se compruebe: es la garantia.
            try:
                _tocados = _restaura_arbol(job.get("arbol") or {})
                if _tocados:
                    log.warning(
                        "el agente toco %d ficheros de codigo de JARVIS; "
                        "se han restaurado",
                        len(_tocados),
                    )
            except Exception as exc:
                log.debug("no pude restaurar el arbol: %s", exc)
            job["error"] = "Sintaxis rota en: " + "; ".join(bad[:4])
            _step(
                task,
                "El codigo salio con errores de sintaxis.",
                done=True,
                error=job["error"],
            )
            _cerrar_job(job, False)
            return
        # EL VETO. Antes de decir que esta todo bien, se comprueba que el
        # agente no haya tocado ninguna credencial, y si las ha tocado se
        # restauran. Antes esto no existia: PROTECT solo filtraba el
        # informe, y un cambio en keys.env se quedaba y ni se decia.
        restaurados = _veto_sensibles(job.get("sensibles") or {})
        if restaurados:
            job["estado"] = "fallido"

            # Si el agente toco el codigo de JARVIS, se devuelve a su sitio.
            # Esto no es una regla que se compruebe: es la garantia.
            try:
                _tocados = _restaura_arbol(job.get("arbol") or {})
                if _tocados:
                    log.warning(
                        "el agente toco %d ficheros de codigo de JARVIS; "
                        "se han restaurado",
                        len(_tocados),
                    )
            except Exception as exc:
                log.debug("no pude restaurar el arbol: %s", exc)
            job["error"] = (
                "El agente toco ficheros de credenciales y se "
                "han restaurado: " + ", ".join(restaurados[:3])
            )
            _step(
                task,
                "Se detecto un cambio en ficheros de credenciales y se han restaurado.",
                done=True,
                error=job["error"],
            )
            _cerrar_job(job, False)
            return
        # Si no ha escrito nada, no se dice que ha hecho el trabajo. El
        # orquestador si lo comprueba (su validacion marca fallo); aqui
        # faltaba, y el panel decia «Proyecto listo: 0 ficheros».
        if not changed:
            job["estado"] = "fallido"

            # Si el agente toco el codigo de JARVIS, se devuelve a su sitio.
            # Esto no es una regla que se compruebe: es la garantia.
            try:
                _tocados = _restaura_arbol(job.get("arbol") or {})
                if _tocados:
                    log.warning(
                        "el agente toco %d ficheros de codigo de JARVIS; "
                        "se han restaurado",
                        len(_tocados),
                    )
            except Exception as exc:
                log.debug("no pude restaurar el arbol: %s", exc)
            job["error"] = (
                "El agente no ha escrito ningun fichero. "
                "Puede que el modelo no funcione, o que el "
                "trabajo se quedara a medias."
            )
            _step(task, "El agente no escribio nada.", done=True, error=job["error"])
            _cerrar_job(job, False)
            return
        job["estado"] = "completado"

        # Si el agente toco el codigo de JARVIS, se devuelve a su sitio.
        # Esto no es una regla que se compruebe: es la garantia.
        try:
            _tocados = _restaura_arbol(job.get("arbol") or {})
            if _tocados:
                log.warning(
                    "el agente toco %d ficheros de codigo de JARVIS; se han restaurado",
                    len(_tocados),
                )
        except Exception as exc:
            log.debug("no pude restaurar el arbol: %s", exc)
        job["resumen"] = resto_out[-500:]
        if lock:
            job["resumen"] += f" (+{len(lock)} lockfiles omitidos)"
        if avisos:
            job["resumen"] += " Avisos: " + "; ".join(avisos[:4])
        _step(task, f"Proyecto listo: {len(changed)} ficheros.", done=True)
        _cerrar_job(job, True)
    except Exception as e:
        job["estado"] = "fallido"

        # Si el agente toco el codigo de JARVIS, se devuelve a su sitio.
        # Esto no es una regla que se compruebe: es la garantia.
        try:
            _tocados = _restaura_arbol(job.get("arbol") or {})
            if _tocados:
                log.warning(
                    "el agente toco %d ficheros de codigo de JARVIS; se han restaurado",
                    len(_tocados),
                )
        except Exception as exc:
            log.debug("no pude restaurar el arbol: %s", exc)
        job["error"] = str(e)[:200]
        _step(task, "El agente fallo al arrancar.", done=True, error=job["error"])
        _cerrar_job(job, False)


def _cerrar_job(job: dict, ok: bool, titulo: str = "") -> None:
    fn = _progress_emit
    if fn is None:
        return
    try:
        if not titulo:
            if ok:
                fich = job.get("ficheros") or []
                extra = (
                    f" ({len(fich)} ficheros: {', '.join(fich[:6])})" if fich else ""
                )
                titulo = f"Proyecto listo{extra}"
            else:
                titulo = "El proyecto no salio."
        fn(
            {
                "type": "live_task_end",
                "task_id": job["id"],
                "title": titulo[:160],
                "failed": not ok,
            }
        )
    except Exception as e:
        log.debug("live_task_end: %s", e)


def opencode_build(objetivo: str, proyecto: str = "", timeout: int = 1500) -> dict:
    """Lanza a OpenCode a desarrollar un proyecto en segundo plano."""
    objetivo = (objetivo or "").strip()
    if not objetivo:
        return {"ok": False, "error": "Falta decir que proyecto quieres."}
    nombre = _sanitizar_proyecto(proyecto or objetivo.split("\n")[0][:30])
    if not _cli_disponible():
        # Comprobacion instantanea, sin intentar instalar: instalar tarda
        # minutos y bloquearia al servidor en cada lanzamiento.
        return {"ok": False, "error": "OpenCode CLI no esta disponible en este equipo."}
    base = _dir_proyectos()
    workdir = os.path.join(base, nombre)
    try:
        os.makedirs(workdir, exist_ok=True)
    except Exception as e:
        return {"ok": False, "error": f"No pude crear la carpeta: {e}"}
    # CUARTA CAPA DE PROTECCION
    #
    # Hay tres protegiendo al agente: la politica de permisos de OpenCode
    # (external_directory: deny), el guardian del shell (que veta escribir
    # fuera de su carpeta) y que su carpeta este FUERA del repositorio.
    # Las tres son REGLAS que se comprueban.
    #
    # Esta es la garantia: una copia de los ficheros de codigo de JARVIS,
    # para devolverlos a su sitio si el agente los tocara. Medido: en una
    # prueba el agente escribio dentro del repositorio y llegó a cambiar
    # un fichero de codigo (rompiendolo). Con la politica deberia haberse
    # parado, pero depender de que la regla se cumpla no es una garantia.
    #
    # OJO: esto NO se aplica a `opencode_fix`, que trabaja EN el brain a
    # proposito: para eso es, para arreglar el codigo de JARVIS.
    foto_arbol = _foto_arbol()
    import uuid as _uu

    job_id = "build-" + _uu.uuid4().hex[:10]
    tarea = f"Proyecto {nombre}: {objetivo[:80]}"
    job = {
        "id": job_id,
        "task": tarea,
        "proyecto": nombre,
        "workdir": workdir,
        "estado": "lanzado",
        "inicio": 0.0,
        "ficheros": [],
        "error": "",
        "resumen": "",
        "before": _snapshot(workdir),
        "sensibles": _foto_sensibles(),
        "arbol": foto_arbol,
    }
    with _jobs_lock():
        _JOBS[job_id] = job
    prompt = _prompt_proyecto(objetivo, workdir)
    cli = _cli_disponible()
    if not cli:
        return {
            "ok": False,
            "error": "OpenCode CLI no esta disponible en este equipo. "
            "En el servidor Docker no hay node ni opencode; "
            "esto funciona en el JARVIS de escritorio.",
        }
    # Un comando por cada modelo candidato. Si el primero falla sin dejar
    # nada escrito, se prueba el siguiente.
    cmd = [
        _comando_opencode(cli, m, workdir, prompt)
        for m in (_modelos_opencode(cli) or [_OC_MODEL_FALLBACK])
    ]
    # live_task_start: los paneles lo muestran como trabajo activo. Lleva el
    # objetivo para que el trabajo salga en Recientes y se pueda reintentar.
    fn = _progress_emit
    if fn is not None:
        try:
            fn(
                {
                    "type": "live_task_start",
                    "task_id": job_id,
                    "title": tarea[:120],
                    "message": objetivo[:2000],
                    "description": "OpenCode desarrollando el proyecto",
                }
            )
        except Exception as e:
            log.debug("live_task_start: %s", e)
    import threading as _th

    _th.Thread(
        target=_ejecutar_job,
        args=(job, cmd, _keys_env(), max(120, int(timeout or 1500))),
        daemon=True,
        name=f"opencode-{nombre}",
    ).start()
    return {
        "ok": True,
        "job_id": job_id,
        "proyecto": nombre,
        "carpeta": workdir,
        "mensaje": f"OpenCode ya esta trabajando en '{nombre}'. "
        "Mira el avance en los paneles.",
    }


def opencode_jobs() -> dict:
    """Lo que estan haciendo (o hicieron) los agentes de proyectos."""
    with _jobs_lock():
        jobs = [dict(j) for j in _JOBS.values()]
    for j in jobs:
        # Ni el snapshot ni el proceso son serializables ni aportan nada fuera.
        j.pop("before", None)
        j.pop("proc", None)
    return {"ok": True, "jobs": jobs}


def opencode_cancel(job_id: str = "") -> dict:
    """Detiene un proyecto en marcha. Lo ya escrito se queda como esta."""
    job_id = (job_id or "").strip()
    if not job_id:
        return {"ok": False, "error": "Falta el id del trabajo."}
    with _jobs_lock():
        job = _JOBS.get(job_id)
    if job is None:
        return {"ok": False, "error": "Ese trabajo no existe."}
    if job.get("estado") != "ejecutando":
        return {"ok": False, "error": f"Ya no esta en marcha ({job.get('estado')})."}
    job["cancelado"] = True
    proc = job.get("proc")
    if proc is not None:
        _matar_arbol(proc)
    return {
        "ok": True,
        "job_id": job_id,
        "mensaje": "Orden de parada enviada; el panel lo confirmara.",
    }


def opencode_cancel_handler(params: dict) -> dict:
    """Tool: detiene un proyecto en marcha."""
    res = opencode_cancel(params.get("job_id") or params.get("id") or "")
    if not res.get("ok"):
        raise RuntimeError(res.get("error", "No se pudo detener."))
    return res


def opencode_build_handler(params: dict) -> dict:
    """Tool: JARVIS encarga un proyecto y se sigue en los paneles."""
    if _claude() is not None:
        import main

        idea = str(params.get("objetivo") or params.get("task") or "").strip()
        if not idea:
            raise RuntimeError("Falta decir qué proyecto quiere.")
        encargo = main._encargar_al_taller(
            idea, params.get("proyecto") or params.get("name") or "proyecto"
        )
        if encargo is None:
            raise RuntimeError("No pude preparar el plan en JARVIS Live.")
        return {"ok": True, "mensaje": encargo}
    res = opencode_build(
        objetivo=params.get("objetivo") or params.get("task") or "",
        proyecto=params.get("proyecto") or params.get("name") or "",
        timeout=params.get("timeout", 1500),
    )
    if not res.get("ok"):
        raise RuntimeError(res.get("error", "No se pudo lanzar."))
    return res


def opencode_jobs_handler(params: dict) -> dict:
    """Tool: estado de los proyectos en marcha."""
    return opencode_jobs()


def opencode_ask(question: str, timeout: int = 180) -> str:
    """Pregunta rápida al agente (sin editar nada): devuelve texto."""
    claude = _claude()
    if claude is not None:
        res = claude.ejecutar_claude(
            _brain_dir(), question, timeout=timeout,
            herramientas=["Read", "Glob", "Grep"],
        )
        return (res["reply"] if res["ok"] else res["error"])[-1500:]
    if not os.path.isfile(OC_CMD):
        return ""
    # Solo una consulta: el agente puede LEER (el codigo, para responder)
    # pero no escribir ni ejecutar nada. La politica se lo impide.
    _politica(_brain_dir(), solo_lectura=True)
    try:
        r = subprocess.run(
            _comando(
                cli=OC_CMD,
                prompt=question,
                workdir=_brain_dir(),
                modelo=_modelo_opencode(OC_CMD),
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_keys_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        return (r.stdout or "")[-1500:]
    except Exception as e:
        log.debug("opencode ask: %s", e)
        return ""


def opencode_fix_handler(params: dict) -> dict:
    """Tool: delega una reparación a OpenCode (con confirmación)."""
    task = (params.get("task", "") or "").strip()
    if not task:
        raise ValueError("Falta la tarea de reparación.")
    res = opencode_fix(
        task, timeout=int(params.get("timeout", OC_TIMEOUT) or OC_TIMEOUT)
    )
    if not res.get("ok"):
        raise RuntimeError(res.get("error", "OpenCode no pudo."))
    return res


def opencode_ask_handler(params: dict) -> dict:
    """Tool: pregunta rápida a OpenCode (solo lectura)."""
    q = (params.get("question", "") or "").strip()
    if not q:
        raise ValueError("Falta la pregunta.")
    return {"answer": opencode_ask(q)}


OCODE_TOOLS = [
    {
        "name": "opencode_fix",
        "risk_level": "medium",
        "requires_confirmation": True,
        "confirm_text": "¿Delego la reparación a Claude Code?",
        "parameters": {"task": "str", "timeout": "int opcional"},
        "description": "Delega una reparación de código a Claude Code (verifica sintaxis).",
        "label": "Reparando con Claude Code",
        "handler": opencode_fix_handler,
    },
    {
        "name": "opencode_ask",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"question": "str"},
        "description": "Pregunta de programación a Claude Code sobre el código (solo lectura).",
        "label": "Consultando a Claude Code",
        "handler": opencode_ask_handler,
    },
    {
        "name": "opencode_build",
        "risk_level": "medium",
        "requires_confirmation": True,
        "confirm_text": "¿Encargo a Claude Code desarrollar el proyecto '{objetivo}' en su carpeta?",
        "parameters": {
            "objetivo": "str, qué programa o proyecto desarrollar",
            "proyecto": "str opcional, nombre corto para la carpeta",
            "timeout": "int opcional, segundos máximos",
        },
        "description": "Encarga a Claude Code desarrollar un proyecto o programa nuevo desde cero (una app, una web, un script, lo que pida el señor). Trabaja en segundo plano en su propia carpeta y el avance se ve en directo en los paneles.",
        "label": "Desarrollando proyecto con Claude Code",
        "handler": opencode_build_handler,
    },
    {
        "name": "opencode_jobs",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Cómo van los proyectos que se están desarrollando: estado, ficheros creados y errores.",
        "label": "Viendo proyectos en marcha",
        "handler": opencode_jobs_handler,
    },
    {
        "name": "opencode_cancel",
        "risk_level": "medium",
        "requires_confirmation": True,
        "confirm_text": "¿Detener el proyecto en marcha? Lo ya escrito se queda.",
        "parameters": {"job_id": "str, el id del trabajo (build-...)"},
        "description": "Detiene un proyecto que se está desarrollando ahora mismo. Lo ya escrito no se borra.",
        "label": "Deteniendo proyecto",
        "handler": opencode_cancel_handler,
    },
]
