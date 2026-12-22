"""Herramientas de sistema operativo Windows (sección 5 de la especificación).

Prioridad: 1) abrir apps/archivos (búsqueda en todo el disco) 2) navegador
predeterminado 3) ventanas/escritorio 4) multimedia (Spotify y volumen).

Cada herramienta lleva su nivel de riesgo; las sensibles pasan por el doble
canal del Risk Engine.
"""

import asyncio
import ctypes
import glob
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

from errores import silenciado
from path_security import resolve_user_path, resolve_within

log = logging.getLogger("tools.system")

# ctypes.windll SOLO existe en Windows. En Linux (Docker, NAS) este import
# reventaba con AttributeError al cargar el modulo, y como ToolManager registra
# estas herramientas al arrancar, el contenedor entero se caia con codigo 3.
#
# user32 y kernel32 quedan a None fuera de Windows. Lo que los use, ya preguntar
# por _ES_WINDOWS antes: en un NAS no hay ventanas que manejar, y las
# herramientas se announced igual, solo que devuelven que no pueden.
_ES_WINDOWS = os.name == "nt"
_ES_MAC = os.name == "posix" and sys.platform == "darwin"
_ES_LINUX = os.name == "posix" and sys.platform.startswith("linux")

if _ES_WINDOWS:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
else:
    user32 = None
    kernel32 = None
APPCMDS = {"shell:appsFolder"}


# ----------------------------------------------------------------------------- #
# Índice de aplicaciones
#
# Antes, resolver "abre spotify" recorría, en cada petición: dos where.exe, dos
# walks completos del menú Inicio y una búsqueda por todo el disco. Tardaba
# segundos y encima se repetía idéntico para siempre. Ahora se indexa TODO una
# sola vez (menú Inicio, escritorio y PATH), se guarda en disco y se resuelve
# con una consulta de diccionario: inmediata y sin subprocesos.
#
# El índice se construye en un hilo aparte para que nada de esto retrase el
# arranque, y la versión guardada en disco se carga al instante.
# ----------------------------------------------------------------------------- #
_APP_INDEX: dict[str, str] = {}  # clave normalizada -> ruta completa
_RESOLVED: dict[str, str] = {}  # lo ya resuelto en memoria (atajo total)
_INDEX_LOCK = threading.Lock()
_INDEX_TS = 0.0
_INDEX_BUILT = False
_INDEX_BUILDING = False
_INDEX_THREAD = None

# Nombres que nunca deben ganarle a un atajo del menú Inicio.
_APP_ALIASES = {
    # Como se dicen en castellano. En el menú de Windows los programas
    # aparecen en inglés o con el nombre de la empresa, y el señor los pide
    # en español: "abre calculadora" no encontraba nada.
    "calculadora": ["calculator", "calc", "applicationframehost"],
    "calculadora basica": ["calculator", "calc"],
    "bloc de notas": ["notepad", "notepad++"],
    "notepad mas": ["notepad++", "notepad"],
    "paint": ["paint", "mspaint"],
    "examinador de archivos": ["explorer", "fileresource"],
    "explorador de archivos": ["explorer", "fileresource"],
    "administrador de tareas": ["taskmgr", "taskmanager"],
    "configuracion": ["control", "controlpanel", "msconfig"],
    "ajustes": ["control", "controlpanel", "msconfig"],
    "registro": ["regedit"],
    "editor de texto": ["notepad"],
    "linea de ordenes": ["cmd", "windowsterminal", "wt"],
    "consola": ["cmd", "windowsterminal", "wt"],
    "prompt": ["cmd"],
    "word": ["winword", "word"],
    "hoja de calculo": ["excel"],
    "presentacion": ["powerpoint"],
    "correo": ["outlook", "thunderbird"],
    "correo electronico": ["outlook", "thunderbird"],
    "musica": ["spotify"],
    "navegador": ["firefox", "googlechrome", "brave"],
    "firefox": ["firefox"],
    "brave": ["brave"],
    "captura de pantalla": ["snippingtool", "screencl sketch"],
    "virtualbox": ["virtualbox", "oraclevmvirtualbox", "vbox"],
    "vbox": ["virtualbox", "oraclevmvirtualbox", "vbox"],
    "spotify": ["spotify"],
    "google": ["googlechrome", "chrome"],
    "chrome": ["googlechrome", "chrome"],
    "gmail": ["gmail", "googlechrome"],
    # "word" y "paint" ya estaban definidos arriba en este mismo diccionario.
    # Repetidos aquí no sumaban nada: en un dict la segunda definición pisa a
    # la primera sin avisar, así que solo seUqía leer un sitio distinto al
    # que de verdad se usa.
    "excel": ["excel"],
    "powerpoint": ["powerpoint"],
    "notepad": ["notepad"],
    "calc": ["calc"],
    "calculator": ["calculator", "calc"],
    "explorer": ["explorer"],
    "terminal": ["windowsterminal", "wt", "cmd", "powershell"],
    "powershell": ["powershell", "windowsterminal", "cmd"],
    "cmd": ["cmd"],
    "vscode": ["code", "visualstudiocode"],
    "code": ["code", "visualstudiocode"],
    # "edge" estaba escrito dos veces: la de arriba ponía ["msedge", "edge"] y
    # la de abajo ["msedge", "microsoftedge"]. En un diccionario la segunda
    # pisa a la primera sin avisar, así que el alias "edge" se perdía en
    # silencio. Ahora hay una sola, con los dos nombres dentro.
    "edge": ["msedge", "edge", "microsoftedge"],
    "discord": ["discord"],
    "telegram": ["telegram"],
    "steam": ["steam"],
    "obs": ["obs64", "obsstudio"],
    "obsstudio": ["obs64", "obsstudio"],
    "putty": ["putty"],
    "winscp": ["winscp"],
    "filezilla": ["filezilla"],
    "vlc": ["vlc"],
    "photos": ["microsoft.windows.photos", "photos"],
    "photoshop": ["photoshop"],
    "gimp": ["gimp-2.10", "gimp"],
    "notion": ["notion"],
    "postman": ["postman"],
    "docker": ["dockerdesktop", "docker"],
    "androidstudio": ["studio64", "androidstudio"],
    "idea": ["idea64", "intellij"],
    "pycharm": ["pycharm64", "pycharm"],
    "narrator": ["narrator", "narrator.exe"],
    "voiceaccess": ["voiceaccess", "voiceaccess.exe"],
}


def _app_key(name: str) -> str:
    text = unicodedata.normalize("NFKD", (name or "").casefold())
    return "".join(char for char in text if char.isalnum())


# Los apodos se_NORMALIZAN_: se escriben como los dice el señor ("bloc de
# notas") pero se buscan sin espacios ni mayusculas ("blocdenotas"). Con las
# claves en crudo, ningún apodo en castellano llegaba a funcionar nunca.
_ALIASES_NORMAL: dict = {}
for _alias, _destinos in _APP_ALIASES.items():
    _ALIASES_NORMAL.setdefault(_app_key(_alias), []).extend(_destinos)


def _index_file() -> Path:
    try:
        from config import DATA_DIR

        return Path(DATA_DIR) / "app-index.json"
    except Exception:
        return Path(os.environ.get("APPDATA", ".")) / "JARVIS" / "app-index.json"


def _load_index() -> None:
    global _INDEX_TS
    try:
        raw = _index_file().read_text(encoding="utf-8")
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("apps"), dict):
            _APP_INDEX.update({str(k): str(v) for k, v in data["apps"].items()})
            _INDEX_TS = float(data.get("ts") or 0)
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/system_tools.py.modulo")


def _save_index() -> None:
    try:
        _index_file().write_text(
            json.dumps({"ts": time.time(), "apps": _APP_INDEX}, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as e:
        log.debug("app-index save: %s", e)


_NO_ES_PROGRAMA = re.compile(
    r"\b(pdf|manual|readme|ayuda|help|guia|document|licen[cs]e|licencia|"
    r"release\s?notes|notes|changelog|uninstall|release|notes|web)\b",
    re.IGNORECASE,
)


def _add_app(path: str) -> None:
    """Indexa un .lnk/.exe por TODOS los nombres con los que se le suele pedir."""
    stem = Path(path).stem
    # Un acceso directo a un manual o a un PDF no es un programa: si se indexa,
    # "abre userver26" acababa abriendo el manual en PDF de VirtualBox.
    if _NO_ES_PROGRAMA.search(stem):
        return
    keys = {_app_key(stem)}
    # "Google Chrome" -> googlechrome, chrome ; "Spotify" -> spotify
    parts = [p for p in re.split(r"[\s_\-]+", stem) if p]
    if len(parts) > 1:
        keys.add(_app_key("".join(parts)))
        keys.add(_app_key(parts[-1]))
        keys.add(_app_key(parts[0]))
    for k in keys:
        if k and k not in _APP_INDEX:
            _APP_INDEX[k] = path


def _build_index() -> None:
    global _INDEX_TS, _INDEX_BUILT, _INDEX_BUILDING
    added = 0
    # 1) Menú Inicio, escritorio y descargas
    bases = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("PROGRAMDATA", ""))
        / "Microsoft/Windows/Start Menu/Programs",
        Path.home() / "Desktop",
        Path.home() / "Downloads",
    ]
    for base in bases:
        if not base.is_dir():
            continue
        try:
            for p in base.rglob("*"):
                if p.suffix.lower() in (".lnk", ".exe", ".bat", ".cmd"):
                    n = len(_APP_INDEX)
                    _add_app(str(p))
                    added += len(_APP_INDEX) - n
        except Exception as e:
            log.debug("app-index %s: %s", base, e)
    # 2) Carpetas de programas: apps que instalan fuera del menú Inicio.
    #    Solo dos niveles: es lo justo para "<App>\<App>.exe" sin slowear.
    prog = [
        Path(os.environ.get("ProgramFiles", "") or "C:/Program Files"),
        Path(os.environ.get("ProgramFiles(x86)", "") or "C:/Program Files (x86)"),
        Path(os.environ.get("LOCALAPPDATA", "")),
        Path(os.environ.get("APPDATA", "")),
    ]
    for root in prog:
        if not root.is_dir():
            continue
        try:
            kids = list(root.iterdir())
        except Exception as _exc:
            silenciado(_exc, "tools/system_tools.py._build_index")
            continue
        for kid in kids:
            n = len(_APP_INDEX)
            if kid.is_file() and kid.suffix.lower() in (".exe", ".lnk", ".bat", ".cmd"):
                _add_app(str(kid))
            elif kid.is_dir():
                try:
                    for p in kid.iterdir():
                        if p.suffix.lower() in (".exe", ".lnk", ".bat", ".cmd"):
                            _add_app(str(p))
                except Exception as _exc:
                    from errores import silenciado

                    silenciado(_exc, "tools/system_tools.py.modulo")
            added += len(_APP_INDEX) - n
    # 3) PATH: sin lanzar where.exe, se recorre el propio PATH
    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = d.strip().strip('"')
        if not d or not Path(d).is_dir():
            continue
        try:
            for p in Path(d).iterdir():
                if p.suffix.lower() in (".exe", ".bat", ".cmd"):
                    n = len(_APP_INDEX)
                    _add_app(str(p))
                    added += len(_APP_INDEX) - n
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "tools/system_tools.py.modulo")
    # 4) Alias conocidos, para que "virtualbox" gane al atajo equivocado
    for alias, targets in _APP_ALIASES.items():
        for t in targets:
            if t in _APP_INDEX:
                _APP_INDEX[alias] = _APP_INDEX[t]
                break
    with _INDEX_LOCK:
        _INDEX_TS = time.time()
        _INDEX_BUILT = True
        _INDEX_BUILDING = False
    _save_index()
    log.info("app-index: %d nombres desde %d accesos", len(_APP_INDEX), added)


def _ensure_index() -> None:
    """Construye el índice en segundo plano si aún no está. No bloquea nunca."""
    global _INDEX_BUILDING, _INDEX_THREAD
    if _INDEX_BUILT or _INDEX_BUILDING:
        return
    with _INDEX_LOCK:
        if _INDEX_BUILT or _INDEX_BUILDING:
            return
        _INDEX_BUILDING = True
    _INDEX_THREAD = threading.Thread(target=_build_index, name="app-index", daemon=True)
    _INDEX_THREAD.start()


def index_ready() -> bool:
    return _INDEX_BUILT and bool(_APP_INDEX)


def refresh_index() -> None:
    """Reindexa a mano (después de instalar una app nueva)."""
    global _INDEX_BUILDING, _INDEX_THREAD
    with _INDEX_LOCK:
        _INDEX_BUILDING = True
    _INDEX_THREAD = threading.Thread(target=_build_index, name="app-index", daemon=True)
    _INDEX_THREAD.start()


# Programas de Windows que no aparecen en el menú de inicio, así que el
# índice no los ve. Sin esto, "abre el explorador de archivos" no encontraba
# nada, porque explorer.exe vive en System32 y no en ningún acceso directo.
_WINDOWS_APPS = {
    "notepad": "notepad.exe",
    "taskmgr": "taskmgr.exe",
    "taskmanager": "taskmgr.exe",
    "explorer": "explorer.exe",
    "explorerfiles": "explorer.exe",
    "control": "control.exe",
    "controlpanel": "control.exe",
    "msconfig": "msconfig.exe",
    "regedit": "regedit.exe",
    "cmd": "cmd.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "mspaint": "mspaint.exe",
    "paint": "mspaint.exe",
    "charmap": "charmap.exe",
    "wf.msc": "wf.msc",
    "services": "services.msc",
    "eventvwr": "eventvwr.msc",
    "diskmgmt": "diskmgmt.msc",
    "devmgmt": "devmgmt.msc",
    "compmgmt": "compmgmt.msc",
    "cleanmgr": "cleanmgr.exe",
    "snippingtool": "SnippingTool.exe",
    "msinfo32": "msinfo32.exe",
    "dxdiag": "dxdiag.exe",
    "systempropertiescomputername": "sysdm.cpl",
    "shutdown": "shutdown.exe",
    "powershell": "powershell.exe",
}


def _ruta_windows(clave: str) -> str:
    exe = _WINDOWS_APPS.get(clave)
    if not exe:
        return ""
    for carpeta in (
        os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32"),
        os.path.join(os.environ.get("WINDIR", r"C:\Windows"), ""),
    ):
        ruta = os.path.join(carpeta, exe)
        if os.path.exists(ruta):
            return ruta
    return ""


def _index_lookup(name: str, *, exact_only: bool = False) -> str | None:
    """Busca en el índice: alias exactos, alias configurados y prefijo único."""
    key = _app_key(name)
    if not key:
        return None
    hit = _APP_INDEX.get(key)
    if hit:
        return hit
    for target in _ALIASES_NORMAL.get(key, ()):
        hit = _APP_INDEX.get(_app_key(target))
        if hit:
            return hit
    if exact_only:
        return _ruta_windows(key) or None
    # Prefijo único: "virtu" -> VirtualBox, sin abrir Neptune a propósito.
    # Con cobertura: si no, "userver26" se tragaba el "user" del manual en PDF
    # de VirtualBox y le abría un documento en vez de encender la máquina.
    if len(key) >= 4:
        cands = []
        for k, v in _APP_INDEX.items():
            if len(k) < 4:
                continue
            corto, largo = (k, key) if len(k) <= len(key) else (key, k)
            # El LARGO tiene que empezar por el corto.
            #
            # OJO: antes estaba al reves (`corto.startswith(key) o
            # key.startswith(k)`), y eso hacia que CUALQUIER clave del
            # indice mas larga que la peticion contara como coincidencia:
            # `corto` era la peticion misma y `corto.startswith(key)` era
            # siempre True. Medido en el contenedor: "gracias" encontraba
            # "instalar-lite.bat" y "perfecto" tambien, y JARVIS abria un
            # instalador en vez de contestarle.
            if not largo.startswith(corto):
                continue
            if min(len(corto), len(largo)) / max(len(corto), len(largo)) < 0.6:
                continue
            cands.append(v)
        if len(set(cands)) == 1:
            return cands[0]
    # Y por ultimo los programas de Windows que no estan en el indice.
    return _ruta_windows(key) or None


def lookup_app(name: str, *, exact_only: bool = False) -> str | None:
    """Ruta de una app por su nombre, o None si no está en el índice.
    Es la vía rápida: NO barre el disco. La usan las rutas rápidas de main.py
    para responder 'abre X' sin pasar por el modelo."""
    if not name:
        return None
    _ensure_index()
    hit = _index_lookup(name, exact_only=exact_only)
    if hit:
        _RESOLVED[name.strip().lower()] = hit
        return hit
    # Si el índice se está montando y esto falla, es que aún no ha llegado: se
    # espera a que termine antes de rendirse, para no caer en la ruta lenta.
    th = _INDEX_THREAD
    if not _INDEX_BUILT and th is not None and th.is_alive():
        th.join(timeout=0.25)
    hit = _index_lookup(name, exact_only=exact_only)
    if hit:
        _RESOLVED[name.strip().lower()] = hit
    return hit


_START_APPS_LOCK = threading.Lock()
_START_APPS: dict[str, set[str]] = {}
_START_APPS_AT = 0.0


def _catalogo_inicio() -> dict[str, set[str]]:
    """Lee el listado de Windows, incluidas aplicaciones de Microsoft Store."""
    global _START_APPS, _START_APPS_AT
    with _START_APPS_LOCK:
        now = time.monotonic()
        if _START_APPS_AT and now - _START_APPS_AT < 300:
            return _START_APPS
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                 "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8-sig",
                timeout=4, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            entries = json.loads(result.stdout or "[]")
        except (OSError, ValueError, subprocess.SubprocessError):
            return _START_APPS
        catalog: dict[str, set[str]] = {}
        for entry in entries if isinstance(entries, list) else [entries]:
            if not isinstance(entry, dict):
                continue
            key = _app_key(entry.get("Name") or "")
            app_id = entry.get("AppID")
            if key and isinstance(app_id, str) and app_id:
                catalog.setdefault(key, set()).add(app_id)
        _START_APPS = catalog
        _START_APPS_AT = time.monotonic()
        return _START_APPS


_DESKTOP_NAMES = {
    "claude": "Claude",
    "claudedesktop": "Claude",
    "claudedeescritorio": "Claude",
    "clod": "Claude",
    "claud": "Claude",
}


def desktop_app_name(name: str) -> str | None:
    return _DESKTOP_NAMES.get(_app_key(name))


def open_known_windows_app(name: str) -> str | None:
    """Activa una app con su registro de Inicio o con el acceso exacto del índice."""
    if not _ES_WINDOWS:
        return None
    canonical = desktop_app_name(name) or name
    catalog = _catalogo_inicio()
    matches = catalog.get(_app_key(name)) or catalog.get(_app_key(canonical), set())
    if len(matches) > 1:
        raise OSError("Hay varios accesos con ese nombre en el menú Inicio.")
    start_error = None
    if matches:
        target = "shell:AppsFolder\\" + next(iter(matches))
        try:
            os.startfile(target)
            return target
        except OSError as exc:
            start_error = exc
    target = lookup_app(canonical, exact_only=True)
    if target and os.path.isfile(target):
        os.startfile(target)
        return target
    if start_error is not None:
        raise start_error
    return None


# Se carga el disco al importar el módulo (instantáneo) y se refresca en segundo
# plano por si desde la última ejecución se instaló algo nuevo.
_load_index()
_ensure_index()
if _ES_WINDOWS:
    threading.Thread(target=_catalogo_inicio, name="start-apps-index", daemon=True).start()


# ----------------------------------------------------------------------------- #
# Helper base: abrir con la app asociada
# ----------------------------------------------------------------------------- #
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _launch_native(target: str) -> subprocess.CompletedProcess:
    """Abre target (app/archivo/URL) SIN abrir consolas y SIN bloquear.
    Solo acepta archivos dentro de ubicaciones confiables, apps indexadas y URLs
    web. No se entrega una ruta sin validar a la shell de Windows."""
    target = str(target or "").strip()
    if not target:
        return subprocess.CompletedProcess(["startfile", ""], 1)
    if _is_url(target):
        if not target.lower().startswith(("http://", "https://")):
            return subprocess.CompletedProcess(["startfile", target], 1)
        import webbrowser
        ok = webbrowser.open(target)
        return subprocess.CompletedProcess(["webbrowser", target], 0 if ok else 1)
    elif target in APPCMDS:
        os.startfile("shell:appsFolder")
        return subprocess.CompletedProcess(["startfile", "shell:appsFolder"], 0)
    else:
        t = _safe_open_path(target)
        if t is None:
            if "/" in target or "\\" in target:
                return subprocess.CompletedProcess(["startfile", target], 1)
            name_only = True
        else:
            name_only = False

    # Preferir ruta absoluta del ejecutable (evita cmd y sus pipes).
    if name_only:
        resolved = _command_path(target)
        if resolved:
            resolved = _safe_open_path(resolved)
            if resolved:
                candidate = os.path.realpath(resolved)
                trusted_roots = [Path.home()]
                for variable in (
                        "ProgramFiles", "ProgramFiles(x86)", "WINDIR",
                        "APPDATA", "PROGRAMDATA", "LOCALAPPDATA"):
                    root = os.environ.get(variable)
                    if root:
                        trusted_roots.append(root)
                dentro = False
                for root in trusted_roots:
                    trusted = os.path.realpath(os.path.expanduser(os.fspath(root)))
                    try:
                        common = os.path.commonpath((trusted, candidate))
                    except (OSError, ValueError):
                        continue
                    if os.path.normcase(common) == os.path.normcase(trusted):
                        dentro = True
                        break
                if not dentro:
                    for indexed in _APP_INDEX.values():
                        try:
                            if (os.path.normcase(os.path.realpath(indexed))
                                    == os.path.normcase(candidate)):
                                dentro = True
                                break
                        except (OSError, TypeError, ValueError):
                            continue
                if not dentro:
                    return subprocess.CompletedProcess(["startfile", resolved], 1)
                resolved = candidate
                try:
                    os.startfile(resolved)
                    return subprocess.CompletedProcess(["startfile", resolved], 0)
                except Exception:
                    return subprocess.CompletedProcess(["startfile", resolved], 1)
        return subprocess.CompletedProcess(["startfile", target], 1)

    candidate = os.path.realpath(t)
    safe_candidate = _safe_open_path(candidate)
    if not safe_candidate:
        return subprocess.CompletedProcess(["startfile", candidate], 1)

    trusted_roots = [Path.home()]
    for variable in (
            "ProgramFiles", "ProgramFiles(x86)", "WINDIR",
            "APPDATA", "PROGRAMDATA", "LOCALAPPDATA"):
        root = os.environ.get(variable)
        if root:
            trusted_roots.append(root)
    dentro = False
    for root in trusted_roots:
        trusted = os.path.realpath(os.path.expanduser(os.fspath(root)))
        try:
            common = os.path.commonpath((trusted, safe_candidate))
        except (OSError, ValueError):
            continue
        if os.path.normcase(common) == os.path.normcase(trusted):
            dentro = True
            break
    if not dentro:
        for indexed in _APP_INDEX.values():
            try:
                if os.path.normcase(os.path.realpath(indexed)) == os.path.normcase(safe_candidate):
                    dentro = True
                    break
            except (OSError, TypeError, ValueError):
                continue
    if not dentro:
        return subprocess.CompletedProcess(["startfile", safe_candidate], 1)

    try:
        os.startfile(safe_candidate)
        return subprocess.CompletedProcess(["startfile", safe_candidate], 0)
    except Exception as e:
        return subprocess.CompletedProcess(["startfile", safe_candidate], 1,
                                           stderr=str(e).encode())


def _is_url(s: str) -> bool:
    return re.match(r"^[a-z][a-z0-9+.-]*://", s.strip(), re.IGNORECASE) is not None


def _command_path(cmd: str) -> str | None:
    """Devuelve la ruta completa del ejecutable vía where.exe, o None."""
    try:
        # where.exe escribe en la página de códigos de la consola, y las rutas que
        # devuelve llevan acentos con facilidad ("C:\Users\...\Program Files" en un
        # Windows en español, perfiles con ñ o tildes...). Sin errors= el hilo
        # lector de subprocess moría con UnicodeDecodeError, stdout llegaba a
        # None y el .strip() de abajo era un AttributeError: open_app dejaba de
        # encontrar cualquier programa instalado en una ruta con tildes.
        r = subprocess.run(
            ["where.exe", cmd],
            capture_output=True,
            text=True,
            timeout=3,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
            check=False,
        )
        if r.returncode == 0 and (r.stdout or "").strip():
            return (r.stdout or "").strip().splitlines()[0]
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/system_tools.py.modulo")
    return None


def _safe_open_path(path: str) -> str | None:
    """Canonicalize a local target and confine it to user/app directories."""
    roots = [Path.home()]
    for variable in (
            "ProgramFiles", "ProgramFiles(x86)", "WINDIR",
            "APPDATA", "PROGRAMDATA", "LOCALAPPDATA"):
        root = os.environ.get(variable)
        if root:
            roots.append(root)
    resolved = resolve_within(path, roots, must_exist=True)
    if resolved:
        return resolved

    candidate = os.path.realpath(os.path.expanduser(path))
    for indexed in _APP_INDEX.values():
        try:
            if os.path.normcase(os.path.realpath(indexed)) == os.path.normcase(candidate):
                return candidate
        except (OSError, TypeError, ValueError):
            continue
    return None


def _os_start(path: str) -> subprocess.CompletedProcess:
    return _launch_native(path)


# ----------------------------------------------------------------------------- #
# 1) Abrir apps y archivos con búsqueda en todo el disco
# ----------------------------------------------------------------------------- #
def _resolve_open_target(name: str) -> str:
    """Resuelve un nombre a la ruta de su ejecutable. Sin pensar: primero el
    índice (que ya está construido), después la ruta literal, y solo como
    último recurso la búsqueda lenta por el disco. El resultado se memoriza,
    así que la segunda vez que pida la misma app es instantáneo."""
    name = name.strip().strip('"').strip("'")
    if not name:
        return name
    low = name.lower()
    memo = _RESOLVED.get(low)
    if memo:
        safe_memo = _safe_open_path(memo)
        if safe_memo:
            return safe_memo
        _RESOLVED.pop(low, None)

    # 1) Ruta existente y permitida: lo más rápido y lo más exacto.
    try:
        literal = _safe_open_path(name)
        if literal:
            return literal
    except Exception:
        pass
    if "/" in name or "\\" in name:
        return ""

    # 2) El índice: una consulta de diccionario, sin subprocesos ni disco.
    _ensure_index()
    hit = _index_lookup(name)
    if hit:
        safe_hit = _safe_open_path(hit)
        if safe_hit:
            _RESOLVED[low] = safe_hit
            return safe_hit

    # 3) Comando directo (npm, calc, etc.) que no esté en el índice.
    if _command_exists(name) or _command_exists(f"{name}.exe"):
        _RESOLVED[low] = name
        return name

    # 4) Búsqueda en el menú Inicio (barata: son pocas carpetas).
    paths = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("PROGRAMDATA", ""))
        / "Microsoft/Windows/Start Menu/Programs",
        Path.home() / "Desktop",
    ]
    for base in paths:
        if not base.exists():
            continue
        pattern = glob.escape(name)
        candidates = (list(base.rglob(f"*{pattern}*.lnk"))
                      + list(base.rglob(f"*{pattern}*.exe")))
        for candidate in candidates:
            safe_candidate = _safe_open_path(str(candidate))
            if safe_candidate:
                _RESOLVED[low] = safe_candidate
                return safe_candidate

    # 5) Barrido del disco: lento, pero solo la primera vez. Se memoriza igual.
    for drive in _fixed_drives():
        hits = _search_disk(drive, name)
        for hit in hits:
            safe_hit = _safe_open_path(hit)
            if safe_hit:
                _RESOLVED[low] = safe_hit
                return safe_hit

    return name


def _command_exists(cmd: str) -> bool:
    try:
        r = subprocess.run(
            ["where.exe", cmd],
            capture_output=True,
            timeout=3,
            creationflags=_NO_WINDOW,
            check=False,
        )
        return r.returncode == 0
    except Exception:
        return False


def _fixed_drives() -> list[str]:
    drives = []
    try:
        bitmask = kernel32.GetLogicalDrives()
        for i in range(26):
            if bitmask >> i & 1:
                letter = chr(65 + i)
                if kernel32.GetDriveTypeW(f"{letter}:\\") != 3:  # DRIVE_FIXED
                    continue
                drives.append(f"{letter}:\\")
    except Exception:
        drives = ["C:\\"]
    return drives


def _search_disk(root: str, name: str) -> list[str]:
    """Búsqueda acotada: examina carpetas de usuarios y programas para no tardar
    una eternidad. Es mejor que la búsqueda de Windows en la mayoría de casos."""
    results: list[str] = []
    start = time.time()
    skip = {
        "$Recycle.Bin",
        "System Volume Information",
        "Windows",
        "node_modules",
        "AppData",
        "ProgramData",
        "$WinREAgent",
        "Recovery",
        "Temp",
    }
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith("$")]
        for f in filenames:
            if name.lower() in f.lower():
                results.append(os.path.join(dirpath, f))
        if results:
            break
        if time.time() - start > 15:  # máx 15s por unidad
            break
    return results[:3]


def open_app_handler(params: dict) -> dict:
    app = params.get("app_name") or params.get("name")
    if not app:
        raise ValueError("Falta el nombre de la app")
    if _ES_WINDOWS:
        target = open_known_windows_app(app)
        if target:
            return {"opened": app, "target": target, "rc": 0}
        if desktop_app_name(app):
            raise FileNotFoundError(f"No encuentro {desktop_app_name(app)} en Windows.")
    target = _resolve_open_target(app)

    if _ES_WINDOWS:
        # Windows: use _launch_native which uses os.startfile or cmd /c start
        r = _launch_native(target)
        return {"opened": app, "target": target, "rc": r.returncode}
    elif _ES_MAC:
        # MAC: use open -a or osascript
        import subprocess

        try:
            # Try using 'open -a' first
            r = subprocess.run(
                ["open", "-a", target] if not _is_url(target) else ["open", target],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"opened": app, "target": target, "rc": r.returncode}
        except Exception:
            # Fallback: use osascript
            try:
                r = subprocess.run(
                    [
                        "osascript",
                        "-e",
                        f'tell application "System Events" to start application "{target}"',
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                return {"opened": app, "target": target, "rc": r.returncode}
            except Exception as e2:
                return {"opened": app, "target": target, "rc": 1, "error": str(e2)}
    elif _ES_LINUX:
        # Linux: use xdg-open
        import subprocess

        try:
            r = subprocess.run(
                ["xdg-open", target],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"opened": app, "target": target, "rc": r.returncode}
        except Exception as e:
            return {"opened": app, "target": target, "rc": 1, "error": str(e)}
    else:
        raise RuntimeError("No soportado en esta plataforma")


def open_file_handler(params: dict) -> dict:
    path = params.get("path") or params.get("file")
    if not path:
        raise ValueError("Falta la ruta del archivo")
    path = resolve_user_path(path, must_exist=True)
    if not path:
        original = params.get("path") or params.get("file") or ""
        hit = _search_disk(str(Path.home()), os.path.basename(original))
        hit = [candidate for candidate in hit
               if resolve_user_path(candidate, must_exist=True)]
        if not hit:
            raise FileNotFoundError("No encuentro el archivo en tu carpeta de usuario")
        path = resolve_user_path(hit[0], must_exist=True)
    if _ES_WINDOWS:
        r = _os_start(path)
        return {"opened": path, "rc": r.returncode}
    elif _ES_MAC:
        import subprocess

        try:
            r = subprocess.run(
                ["open", path], capture_output=True, text=True, timeout=30, check=False
            )
            return {"opened": path, "rc": r.returncode}
        except Exception as e:
            return {"opened": path, "rc": 1, "error": str(e)}
    elif _ES_LINUX:
        import subprocess

        try:
            r = subprocess.run(
                ["xdg-open", path],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"opened": path, "rc": r.returncode}
        except Exception as e:
            return {"opened": path, "rc": 1, "error": str(e)}
    else:
        raise RuntimeError("No soportado en esta plataforma")


# ----------------------------------------------------------------------------- #
# 2) Navegador predeterminado del sistema
# ----------------------------------------------------------------------------- #
def _default_browser() -> str:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice",
        ) as k:
            progid = winreg.QueryValueEx(k, "ProgId")[0]
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, progid + r"\shell\open\command"
        ) as k:
            cmd = winreg.QueryValueEx(k, "")[0]
        m = re.search(r'"(.*?\.exe)"', cmd)
        return m.group(1) if m else cmd.strip('"')
    except Exception as e:
        log.warning("No pude detectar navegador predeterminado: %s", e)
        return "http"


def open_browser_handler(params: dict) -> dict:
    url = params.get("url", "https://www.google.com")
    if not url.startswith("http"):
        url = "https://" + url
    _launch_native(url)
    return {"opened": url}


def web_search_handler(params: dict) -> dict:
    query = params.get("query", "")
    engine = params.get("engine", "google")
    urls = {
        "google": "https://www.google.com/search?q=",
        "bing": "https://www.bing.com/search?q=",
        "duckduckgo": "https://duckduckgo.com/?q=",
    }
    base = urls.get(engine, urls["google"])
    from urllib.parse import quote

    url = base + quote(query)
    _launch_native(url)
    return {"opened": url}


# ----------------------------------------------------------------------------- #
# 3) Gestión de ventanas y escritorio
# ----------------------------------------------------------------------------- #
def _find_window(title_fragment: str):
    """Devuelve handle de la primera ventana visible cuyo título contenga el fragmento."""
    # En Linux (Docker, NAS) user32 es None: no hay gestion de ventanas de
    # Windows. Se dice con un mensaje claro en vez de reventar con
    # "NoneType has no attribute", que es lo que pasaba al llamar a estas
    # herramientas desde un contenedor.
    if not _ES_WINDOWS or user32 is None:
        raise RuntimeError(
            "La gestion de ventanas solo funciona en Windows; aqui no hay ventanas que minimizar ni enfocar."
        )
    enum = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                enum.append((hwnd, buf.value))
        return True

    user32.EnumWindows(_cb, 0)
    frag = title_fragment.lower()
    for hwnd, title in enum:
        if frag in title.lower():
            return hwnd
    if enum:
        return enum[0][0]  # en su defecto la primera
    return None


def _show_window(hwnd, flag: int) -> dict:
    user32.ShowWindow(hwnd, flag)
    user32.ShowWindow(hwnd, 5)  # SW_SHOW
    user32.SetForegroundWindow(hwnd)
    return {"hwnd": hwnd}


def minimize_window_handler(params: dict) -> dict:
    if _ES_WINDOWS:
        hwnd = _find_window(params.get("title", ""))
        if not hwnd:
            raise RuntimeError("No hay ninguna ventana que minimizar")
        return _show_window(hwnd, 6)  # SW_MINIMIZE
    elif _ES_MAC:
        import subprocess

        title = params.get("title", "")
        try:
            # Use osascript to minimize by title
            r = subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'tell application "System Events" to set minimized of every process whose name contains "{title}" to true',
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"minimized": title, "rc": r.returncode}
        except Exception as e:
            return {"minimized": title, "rc": 1, "error": str(e)}
    elif _ES_LINUX:
        import subprocess

        title = params.get("title", "")
        try:
            # Try wmctrl first
            r = subprocess.run(
                ["wmctrl", "-r", title, "-b", "add,maximized_vert,maximized_horz"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            # Minimize using wmctrl
            r2 = subprocess.run(
                ["wmctrl", "-i", "-r", title, "-b", "add,hidden"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"minimized": title, "rc": r2.returncode}
        except Exception as e:
            return {"minimized": title, "rc": 1, "error": str(e)}
    else:
        raise RuntimeError("No soportado en esta plataforma")


def maximize_window_handler(params: dict) -> dict:
    if _ES_WINDOWS:
        hwnd = _find_window(params.get("title", ""))
        if not hwnd:
            raise RuntimeError("No hay ninguna ventana que maximizar")
        return _show_window(hwnd, 3)  # SW_MAXIMIZE
    elif _ES_MAC:
        import subprocess

        title = params.get("title", "")
        try:
            # Use osascript to maximize by title
            r = subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'tell application "System Events" to set normalized of every process whose name contains "{title}" to true',
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"maximized": title, "rc": r.returncode}
        except Exception as e:
            return {"maximized": title, "rc": 1, "error": str(e)}
    elif _ES_LINUX:
        import subprocess

        title = params.get("title", "")
        try:
            # Try wmctrl to maximize
            r = subprocess.run(
                ["wmctrl", "-r", title, "-b", "add,maximized_vert,maximized_horz"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"maximized": title, "rc": r.returncode}
        except Exception as e:
            return {"maximized": title, "rc": 1, "error": str(e)}
    else:
        raise RuntimeError("No soportado en esta plataforma")


def focus_window_handler(params: dict) -> dict:
    hwnd = _find_window(params.get("title", ""))
    if not hwnd:
        raise RuntimeError(f"No encuentro la ventana '{params.get('title', '')}'")
    return _show_window(hwnd, 9)  # SW_RESTORE + enfocar


def switch_window_handler(params: dict) -> dict:
    """Trae a primer plano la ventana indicada (cambio de ventana por voz)."""
    if _ES_WINDOWS:
        title = params.get("title", "")
        if not title:
            raise RuntimeError("Dime a qué ventana cambiar")
        hwnd = _find_window(title)
        if not hwnd:
            raise RuntimeError(f"No encuentro la ventana de {title}")
        return _show_window(hwnd, 5)
    elif _ES_MAC:
        import subprocess

        title = params.get("title", "")
        if not title:
            raise RuntimeError("Dime a qué ventana cambiar")
        try:
            # Use osascript to focus by title
            r = subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'tell application "System Events" to set frontmost of every process whose name contains "{title}" to true',
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"switched": title, "rc": r.returncode}
        except Exception as e:
            return {"switched": title, "rc": 1, "error": str(e)}
    elif _ES_LINUX:
        import subprocess

        title = params.get("title", "")
        if not title:
            raise RuntimeError("Dime a qué ventana cambiar")
        try:
            # Try wmctrl to focus
            r = subprocess.run(
                ["wmctrl", "-a", title],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"switched": title, "rc": r.returncode}
        except Exception as e:
            return {"switched": title, "rc": 1, "error": str(e)}
    else:
        raise RuntimeError("No soportado en esta plataforma")


# ----------------------------------------------------------------------------- #
# 4) Multimedia: Spotify y volumen
# ----------------------------------------------------------------------------- #
def spotify_play_handler(params: dict) -> dict:
    if _spotify_running():
        _send_media_key(0xB3)  # VK_MEDIA_PLAY_PAUSE
    else:
        _launch_native("spotify")
        time.sleep(3)
        _send_media_key(0xB3)
    return {"spotify": "play/pause"}


def spotify_pause_handler(params: dict) -> dict:
    """Pausa la reproducción. Usa la API oficial (spotipy) si está configurada;
    si no, envía la media key (toggle, fiable en la práctica para 'pausa')."""
    try:
        from integrations import spotify

        if spotify.available():
            spotify.pause()
            return {"spotify": "pause", "via": "api"}
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/system_tools.py.modulo")
    if _spotify_running():
        _send_media_key(0xB3)
    return {"spotify": "pause", "via": "media_key"}


def spotify_next_handler(params: dict) -> dict:
    _send_media_key(0xB0)  # VK_MEDIA_NEXT_TRACK
    return {"spotify": "next"}


def spotify_prev_handler(params: dict) -> dict:
    _send_media_key(0xB1)  # VK_MEDIA_PREV_TRACK
    return {"spotify": "prev"}


def spotify_search_handler(params: dict) -> dict:
    """Busca canciones en Spotify (API)."""
    from integrations import spotify

    q = (params.get("query", "") or "").strip()
    if not q:
        raise ValueError("Falta la búsqueda.")
    return {"results": spotify.search_tracks(q)}


def spotify_playlists_handler(params: dict) -> dict:
    """Tus playlists de Spotify (API)."""
    from integrations import spotify

    return {"playlists": spotify.get_playlists()}


def spotify_play_name_handler(params: dict) -> dict:
    """Reproduce una playlist por nombre (API) o una canción (búsqueda+URI)."""
    from integrations import spotify

    name = (params.get("name", "") or "").strip()
    kind = (params.get("kind", "") or "playlist").strip().lower()
    if not name:
        raise ValueError("Falta el nombre.")
    if kind.startswith("play"):
        pls = spotify.get_playlists(limit=20)
        hit = next((p for p in pls if name.lower() in p["name"].lower()), None)
        if not hit:
            raise ValueError(f"No veo la playlist '{name}'.")
        spotify.play_context(hit["id"])
        return {"playing": "playlist", "name": hit["name"]}
    res = spotify.search_tracks(name, limit=1)
    if not res:
        raise ValueError(f"Nada para '{name}'.")
    spotify.play_track(res[0]["uri"])
    return {"playing": "track", "name": res[0].get("title", name)}


def volume_set_handler(params: dict) -> dict:
    level = int(params.get("level", 50))
    _set_volume(max(0, min(100, level)))
    return {"volume": level}


def _spotify_running() -> bool:
    try:
        # encoding+errors no son Aqui: tasklist escribe en la pagina de codigos
        # de la consola (cp850 en un Windows en espanol), no en UTF-8. Sin esto
        # el hilo lector de subprocess moria con UnicodeDecodeError, stdout
        # llegaba a None, y el TypeError de abajo lo comia el except: esta
        # funcion devolvia False SIEMPRE y nadie se enteraba.
        r = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Spotify.exe"],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
            check=False,
        )
        return "Spotify.exe" in (r.stdout or "")
    except Exception:
        return False


def _send_media_key(vk: int) -> None:
    if not _ES_WINDOWS or user32 is None:
        raise RuntimeError("Las teclas multimedia solo funcionan en Windows.")
    ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
    ctypes.windll.user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP


def _set_volume(level: int) -> None:
    # Control de volumen maestro con API de Windows (mixer del endpoint de audio).
    try:
        # CoCreateInstance IAudioEndpointVolume
        from comtypes import GUID

        _IID_IDeviceEnumerator = GUID("{a95664d2-9614-4f35-a746-de8db63617e6}")
        _CLSID_MMDeviceEnumerator = GUID("{bcde0395-e52f-467c-8e3d-c4579291692e}")
        # Usamos pyaudiowpatch si está, sino comtypes genérico.
        try:
            from pycaw.pycaw import AudioUtilities

            sessions = AudioUtilities.GetAllSessions()
            for s in sessions:
                try:
                    vol = s.SimpleAudioVolume
                    vol.SetMasterVolume(level / 100.0, None)
                except Exception as _exc:
                    from errores import silenciado

                    silenciado(_exc, "tools/system_tools.py.modulo")
            return
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "tools/system_tools.py.modulo")
    except Exception as e:
        log.warning("Control de volumen WM falló (%s); uso nircmd si existe", e)
    # Último recurso: atajo de teclado (impreciso) — evitamos, mejor nircmd/soundvolumecommand
    raise RuntimeError("No pude ajustar el volumen del sistema en este equipo.")


def mute_notifications_handler(params: dict) -> dict:
    """Modo no molestar (reuniones): desactiva toasts vía registro y, si no, baja volumen."""
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Notifications"
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE
        ) as k:
            winreg.SetValueEx(
                k, "NOC_GLOBAL_SETTING_TOASTS_ENABLED", 0, winreg.REG_DWORD, 0
            )
        return {"notifications": "off", "method": "registry"}
    except Exception as e:
        log.info("mute_notifications: registry no disponible (%s); bajo volumen", e)
        try:
            _set_volume(20)
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "tools/system_tools.py.modulo")
        return {"notifications": "off", "method": "volume_fallback"}


# ----------------------------------------------------------------------------- #
# 8) Control total por voz: navegador concreto, escribir y teclas (ctypes puro)
# ----------------------------------------------------------------------------- #
def _browser_exe(name: str) -> str | None:
    n = (name or "").strip().lower()
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pfx = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    lad = os.environ.get("LOCALAPPDATA", "")
    cands = {
        "brave": [
            os.path.join(
                pf, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"
            ),
            os.path.join(
                lad, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"
            ),
        ],
        "chrome": [
            os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(pfx, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(lad, "Google", "Chrome", "Application", "chrome.exe"),
        ],
        "edge": [
            os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(pfx, "Microsoft", "Edge", "Application", "msedge.exe"),
        ],
        "firefox": [
            os.path.join(pf, "Mozilla Firefox", "firefox.exe"),
            os.path.join(pfx, "Mozilla Firefox", "firefox.exe"),
        ],
    }.get(n, [])
    for p in cands:
        if p and os.path.exists(p):
            return p
    hit = _command_path(n + ".exe") if n else None
    return hit


def open_url_handler(params: dict) -> dict:
    """Abre una URL en el navegador indicado (o el predeterminado)."""
    url = (params.get("url") or "").strip()
    if not url:
        raise ValueError("Falta la URL")
    if not _is_url(url):
        url = "https://" + url.lstrip("/")
    browser = (params.get("browser") or "default").strip().lower()
    if browser in ("default", "predeterminado", "sistema", ""):
        _launch_native(url)
        return {"opened": url, "browser": "predeterminado"}
    exe = _browser_exe(browser)
    if not exe:
        raise RuntimeError(f"No encuentro el navegador '{browser}' instalado")
    subprocess.Popen(
        [exe, url],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_NO_WINDOW,
        close_fds=True,
    )
    try:
        _show_window(_find_window(os.path.basename(exe).replace(".exe", "")), 9)
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "tools/system_tools.py.modulo")
    return {"opened": url, "browser": browser}


# --- Teclado vía SendInput (sin dependencias) ---
_KEYEVENTF_KEYUP = 0x0002
_VK_MODS = {
    "ctrl": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "control": 0x11,
    "windows": 0x5B,
}
_VK_NAMED = {
    "enter": 0x0D,
    "tab": 0x09,
    "escape": 0x1B,
    "esc": 0x1B,
    "space": 0x20,
    "espacio": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "supr": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "insert": 0x2D,
    "pageup": 0x21,
    "pagedown": 0x22,
}
for _i in range(1, 13):
    _VK_NAMED[f"f{_i}"] = 0x6F + _i


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("ki", _KEYBDINPUT)]


def _key_event(vk: int, up: bool = False) -> None:
    ki = _KEYBDINPUT(
        wVk=vk, wScan=0, dwFlags=_KEYEVENTF_KEYUP if up else 0, time=0, dwExtraInfo=None
    )
    # Puntero nulo válido para dwExtraInfo (ULONG_PTR 0).
    ki.dwExtraInfo = ctypes.POINTER(ctypes.c_ulong)()
    inp = _INPUT(type=1, ki=ki)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def _tap_key(vk: int) -> None:
    _key_event(vk, False)
    time.sleep(0.02)
    _key_event(vk, True)
    time.sleep(0.02)


def translate_keys(spec: str) -> list[tuple[str, int]]:
    """'ctrl+t' → [('down', VK_CONTROL), ('tap', ord T)]. Solo lectura."""
    parts = [p.strip().lower() for p in (spec or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("Teclas vacías")
    *mods, main = parts
    seq = []
    for m in mods:
        if m not in _VK_MODS:
            raise ValueError(f"Modificador desconocido: {m}")
        seq.append(("down", _VK_MODS[m]))
    vk = _VK_NAMED.get(main)
    if vk is None:
        if len(main) == 1 and (main.isascii() and (main.isalnum())):
            vk = ord(main.upper())
        else:
            raise ValueError(f"Tecla desconocida: {main}")
    seq.append(("tap", vk))
    for m in reversed(mods):
        seq.append(("up", _VK_MODS[m]))
    return seq


def press_keys_handler(params: dict) -> dict:
    """Pulsa teclas/atajos: 'enter', 'ctrl+t', 'alt+tab', 'ctrl/l', 'f5'..."""
    if _ES_WINDOWS:
        seq = translate_keys(params.get("keys", ""))
        window = (params.get("window") or "").strip()
        if window:
            hwnd = _find_window(window)
            if not hwnd:
                raise RuntimeError(f"No encuentro la ventana '{window}'")
            _show_window(hwnd, 9)
            time.sleep(0.4)
        for action, vk in seq:
            if action == "down":
                _key_event(vk, False)
            elif action == "up":
                _key_event(vk, True)
            else:
                _tap_key(vk)
        return {"pressed": params.get("keys", ""), "window": window or "activa"}
    elif _ES_MAC:
        import subprocess

        keys = params.get("keys", "")
        window = (params.get("window") or "").strip()
        try:
            # Parse keys for macOS
            # Convert common Windows shortcuts to macOS equivalents
            _key_map = {
                "ctrl": "command",
                "alt": "option",
                "shift": "shift",
                "enter": "return",
                "tab": "tab",
            }
            _appscript = __import__("appscript", fromlist=["app"])
            # Try using osascript
            r = subprocess.run(
                ["osascript", "-e", f'tell application "System Events" to key {keys}'],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"pressed": keys, "window": window or "activa", "rc": r.returncode}
        except Exception as e:
            return {
                "pressed": keys,
                "window": window or "activa",
                "rc": 1,
                "error": str(e),
            }
    elif _ES_LINUX:
        import subprocess

        keys = params.get("keys", "")
        window = (params.get("window") or "").strip()
        try:
            # Try xdotool for Linux
            # Map common keys
            r = subprocess.run(
                ["xdotool", "key", keys],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {"pressed": keys, "window": window or "activa", "rc": r.returncode}
        except Exception as e:
            return {
                "pressed": keys,
                "window": window or "activa",
                "rc": 1,
                "error": str(e),
            }
    else:
        raise RuntimeError("No soportado en esta plataforma")


# --- Portapapeles vía ctypes (pegar Unicode: acentos, código, emojis) ---
_CF_UNICODETEXT = 13

_VOID_P = ctypes.c_void_p

# Todo esto se ejecuta AL IMPORTAR el modulo. Sin el if, en Linux revienta con
#     'NoneType' object has no attribute 'GlobalAlloc'
# porque kernel32 y user32 son None ahi. Y como ToolManager registra las
# herramientas dentro de un unico try, el fallo se lleva por delante TODAS:
# el contenedor arrancaba "bien" pero con cero herramientas, sin decir nada.
# Solo se declara el portapapeles donde de verdad existe: en Windows.
if _ES_WINDOWS and user32 is not None and kernel32 is not None:
    kernel32.GlobalAlloc.restype = _VOID_P
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalLock.restype = _VOID_P
    kernel32.GlobalLock.argtypes = [_VOID_P]
    kernel32.GlobalUnlock.argtypes = [_VOID_P]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalSize.argtypes = [_VOID_P]
    kernel32.GlobalFree.argtypes = [_VOID_P]
    user32.OpenClipboard.argtypes = [_VOID_P]
    user32.GetClipboardData.restype = _VOID_P
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.SetClipboardData.restype = _VOID_P
    user32.SetClipboardData.argtypes = [ctypes.c_uint, _VOID_P]


def _clipboard_get() -> str | None:
    try:
        if not user32.OpenClipboard(None):
            return None
        try:
            h = user32.GetClipboardData(_CF_UNICODETEXT)
            if not h:
                return None
            ptr = kernel32.GlobalLock(h)
            if not ptr:
                return None
            try:
                size = kernel32.GlobalSize(h)
                raw = ctypes.string_at(ptr, size)
                return raw.decode("utf-16-le", errors="ignore").rstrip("\x00")
            finally:
                kernel32.GlobalUnlock(h)
        finally:
            user32.CloseClipboard()
    except Exception:
        return None


def _clipboard_set(text: str) -> None:
    data = (text + "\x00").encode("utf-16-le")
    for _ in range(8):
        try:
            if user32.OpenClipboard(None):
                try:
                    user32.EmptyClipboard()
                    h = kernel32.GlobalAlloc(0x0002, len(data))
                    if not h:
                        raise RuntimeError("Sin memoria para el portapapeles")
                    ptr = kernel32.GlobalLock(h)
                    ctypes.memmove(ptr, data, len(data))
                    kernel32.GlobalUnlock(h)
                    if not user32.SetClipboardData(_CF_UNICODETEXT, h):
                        kernel32.GlobalFree(h)
                        raise RuntimeError("SetClipboardData falló")
                    return
                finally:
                    user32.CloseClipboard()
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "tools/system_tools.py.modulo")
        time.sleep(0.05)
    raise RuntimeError("Portapapeles ocupado")


def type_text_handler(params: dict) -> dict:
    """Escribe texto (pegar Unicode) en la ventana activa o la indicada."""
    if _ES_WINDOWS:
        text = params.get("text", "")
        if not text:
            raise ValueError("Falta el texto")
        text = str(text)[:20000]
        window = (params.get("window") or "").strip()
        if window:
            hwnd = _find_window(window)
            if not hwnd:
                raise RuntimeError(f"No encuentro la ventana '{window}'")
            _show_window(hwnd, 9)
            time.sleep(0.5)
        saved = _clipboard_get()
        try:
            _clipboard_set(text)
            time.sleep(0.15)
            # Ctrl+V manual: down ctrl, tap V, up ctrl
            _key_event(_VK_MODS["ctrl"], False)
            _tap_key(ord("V"))
            _key_event(_VK_MODS["ctrl"], True)
            time.sleep(0.3)
        finally:
            if saved is not None:
                try:
                    _clipboard_set(saved)
                except Exception as _exc:
                    from errores import silenciado

                    silenciado(_exc, "tools/system_tools.py.modulo")
        return {"typed_chars": len(text), "window": window or "activa"}
    elif _ES_MAC:
        text = params.get("text", "")
        if not text:
            raise ValueError("Falta el texto")
        text = str(text)[:20000]
        window = (params.get("window") or "").strip()
        try:
            import subprocess

            # Use osascript to type text on MAC
            # Escape special characters for AppleScript
            escaped = text.replace("\\", "\\\\").replace('"', '\\"')
            r = subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'tell application "System Events" to keystroke "{escaped}"',
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {
                "typed_chars": len(text),
                "window": window or "activa",
                "rc": r.returncode,
            }
        except Exception as e:
            return {
                "typed_chars": len(text),
                "window": window or "activa",
                "rc": 1,
                "error": str(e),
            }
    elif _ES_LINUX:
        text = params.get("text", "")
        if not text:
            raise ValueError("Falta el texto")
        text = str(text)[:20000]
        window = (params.get("window") or "").strip()
        try:
            import subprocess

            # Use xdotool for Linux
            # Escape for xdotool
            r = subprocess.run(
                ["xdotool", "type", "--clearmodifiers", text],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            return {
                "typed_chars": len(text),
                "window": window or "activa",
                "rc": r.returncode,
            }
        except Exception as e:
            return {
                "typed_chars": len(text),
                "window": window or "activa",
                "rc": 1,
                "error": str(e),
            }
    else:
        raise RuntimeError("No soportado en esta plataforma")


# ----------------------------------------------------------------------------- #
# Registro de herramientas
# ----------------------------------------------------------------------------- #
TOOLS = [
    {
        "name": "open_app",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"app_name": "str"},
        "description": "Abre una app o comando de Windows (búsqueda en todo el disco).",
        "label": "Abriendo aplicación",
        "handler": open_app_handler,
    },
    {
        "name": "open_file",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"path": "str"},
        "description": "Abre un archivo con su aplicación asociada (con búsqueda por ruta).",
        "label": "Abriendo archivo",
        "handler": open_file_handler,
    },
    {
        "name": "open_browser",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"url": "str"},
        "description": "Abre una URL en el navegador predeterminado del sistema.",
        "label": "Abriendo navegador",
        "handler": open_browser_handler,
    },
    {
        "name": "web_search",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"query": "str"},
        "description": "Abre el navegador (SOLO visual, no devuelve contenido). Úsalo únicamente si el señor pide abrir o ver una página. Si pide buscar, investigar o resumir, usa web_search_results + web_fetch y NO abras nada.",
        "label": "Buscando en la web",
        "handler": web_search_handler,
    },
    {
        "name": "spotify_play",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Reproduce o pausa Spotify.",
        "label": "Controlando Spotify",
        "handler": spotify_play_handler,
    },
    {
        "name": "spotify_pause",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Pausa la reproducción de Spotify.",
        "label": "Pausando Spotify",
        "handler": spotify_pause_handler,
    },
    {
        "name": "spotify_next",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Siguiente canción en Spotify.",
        "label": "Siguiente canción",
        "handler": spotify_next_handler,
    },
    {
        "name": "spotify_prev",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Canción anterior en Spotify.",
        "label": "Canción anterior",
        "handler": spotify_prev_handler,
    },
    {
        "name": "spotify_search",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"query": "str"},
        "description": "Busca canciones en Spotify (API).",
        "label": "Buscando música",
        "handler": spotify_search_handler,
    },
    {
        "name": "spotify_playlists",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Tus playlists de Spotify (API).",
        "label": "Listando playlists",
        "handler": spotify_playlists_handler,
    },
    {
        "name": "spotify_play_name",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {
            "name": "str",
            "kind": "str: playlist|cancion (defecto playlist)",
        },
        "description": "Reproduce una playlist por nombre o una canción (API).",
        "label": "Poniendo música",
        "handler": spotify_play_name_handler,
    },
]

WINDOW_TOOLS = [
    {
        "name": "minimize_window",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {"title": "str"},
        "description": "Minimiza una ventana por su título.",
        "label": "Minimizando ventana",
        "handler": minimize_window_handler,
    },
    {
        "name": "maximize_window",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {"title": "str"},
        "description": "Maximiza una ventana por su título.",
        "label": "Maximizando ventana",
        "handler": maximize_window_handler,
    },
    {
        "name": "switch_window",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {"title": "str"},
        "description": "Trae a primer plano una ventana (cambio de ventana).",
        "label": "Cambiando de ventana",
        "handler": switch_window_handler,
    },
]

MEDIA_TOOLS = [
    {
        "name": "volume_set",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {"level": "int (0-100)"},
        "description": "Sube o baja el volumen del sistema.",
        "label": "Ajustando volumen",
        "handler": volume_set_handler,
    },
    {
        "name": "mute_notifications",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Activa 'No molestar' para silenciar notificaciones (reuniones).",
        "label": "Silenciando notificaciones",
        "handler": mute_notifications_handler,
    },
]

NAV_TOOLS = [
    {
        "name": "open_url",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {
            "url": "str",
            "browser": "str: default|brave|chrome|edge|firefox",
        },
        "description": "Abre una URL en el navegador indicado (brave, chrome, edge, firefox o default).",
        "label": "Abriendo URL",
        "handler": open_url_handler,
    },
    {
        "name": "type_text",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {"text": "str", "window": "str opcional con parte del título"},
        "description": "Escribe texto (con tildes y código) en la ventana activa o en la indicada.",
        "label": "Escribiendo texto",
        "handler": type_text_handler,
    },
    {
        "name": "press_keys",
        "risk_level": "medium",
        "requires_confirmation": False,
        "parameters": {
            "keys": "str: enter|tab|escape|ctrl+t|alt+tab|ctrl+l|f5…",
            "window": "str opcional",
        },
        "description": "Pulsa teclas o atajos (enter, tab, ctrl+t, ctrl+l, f5…) en la ventana activa o indicada.",
        "label": "Pulsando teclas",
        "handler": press_keys_handler,
    },
]


# Herramientas sensibles: borrar archivos requiere doble confirmación.
def analizar_archivo_handler(params: dict) -> dict:
    """Qué es un archivo, de qué va y qué tiene dentro. Sin preguntar a nadie."""
    ruta = (params.get("path") or params.get("file") or "").strip().strip('"')
    if not ruta:
        return {"error": "Falta la ruta del archivo."}
    import file_analysis as fa

    return fa.analizar(ruta)


SENSITIVE_TOOLS = [
    {
        "name": "delete_file",
        "risk_level": "sensitive",
        "requires_confirmation": True,
        "parameters": {"path": "str"},
        "description": "Borra PERMANENTEMENTE un archivo. Requiere doble confirmación.",
        "label": "Eliminando archivo",
        "confirm_text": "Voy a eliminar '{path}'. ¿Confirma? Esto es irreversible.",
        "handler": lambda params: (_delete_file(params), {"deleted": params["path"]})[
            1
        ],
    },
]

# Leer, escribir y ejecutar: lo que hace falta para manejar el equipo. Las
# carpetas permitidas son las de JARVIS_RAICES (por defecto, datos + usuario).
def _ruta_permitida(path: str) -> str:
    """Ruta real si se puede usar; si no, PermissionError con el motivo."""
    from utilidades_fichero import permitido_leer

    real = os.path.realpath(os.path.expanduser(os.path.expandvars(str(path or ""))))
    ok, motivo = permitido_leer(real)
    if not ok:
        raise PermissionError(f"No puedo usar '{path}': {motivo}.")
    return real


def _read_file(params: dict) -> dict:
    real = _ruta_permitida(params.get("path"))
    desde = max(0, int(params.get("offset") or 0))
    with open(real, encoding="utf-8", errors="replace") as fh:
        texto = fh.read(desde + 3500)[desde:]
    return {"path": real, "content": texto, "sigue": len(texto) == 3500}


def _write_file(params: dict) -> dict:
    real = _ruta_permitida(params.get("path"))
    nuevo = str(params.get("content") or "")
    anadir = str(params.get("append") or "").lower() in ("1", "true", "si", "sí")
    copia = ""
    if os.path.isfile(real) and not anadir:
        import shutil

        copia = real + ".bak"
        shutil.copy2(real, copia)
    os.makedirs(os.path.dirname(real) or ".", exist_ok=True)
    with open(real, "a" if anadir else "w", encoding="utf-8") as fh:
        fh.write(nuevo)
    return {"path": real, "caracteres": len(nuevo), "copia": copia}


def _run_command(params: dict) -> dict:
    orden = str(params.get("command") or "").strip()
    if not orden:
        raise ValueError("Falta el comando.")
    # El comando no hereda claves ni tokens de JARVIS.
    env = {
        k: v
        for k, v in os.environ.items()
        if not any(s in k.upper() for s in ("KEY", "TOKEN", "SECRET", "PASSWORD"))
    }
    if os.name == "nt":
        args = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + orden]
    else:
        args = ["/bin/sh", "-c", orden]
    try:
        r = subprocess.run(
            args, env=env, capture_output=True, encoding="utf-8", errors="replace",
            timeout=60, cwd=os.path.expanduser("~"),
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError("El comando tardó más de 60 segundos.") from None
    return {"codigo": r.returncode, "salida": (r.stdout + r.stderr)[-4000:]}


async def _run_command_en_hilo(params: dict) -> dict:
    # En un hilo: un comando lento no puede congelar el bucle de JARVIS.
    return await asyncio.to_thread(_run_command, params)


# Lectura y análisis de archivos: rápido y sin riesgo.
FILE_TOOLS = [
    {
        "name": "read_file",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"path": "str", "offset": "int opcional"},
        "description": "Lee el texto de un archivo (3500 caracteres desde offset).",
        "label": "Leyendo el archivo",
        "handler": _read_file,
    },
    {
        "name": "write_file",
        "risk_level": "high",
        "requires_confirmation": True,
        "parameters": {"path": "str", "content": "str", "append": "bool opcional"},
        "description": "Crea o sobrescribe un archivo de texto (deja copia .bak).",
        "label": "Escribiendo el archivo",
        "confirm_text": "Voy a escribir en '{path}'. ¿Confirma?",
        "handler": _write_file,
    },
    {
        "name": "run_command",
        "risk_level": "critical",
        "requires_confirmation": True,
        "parameters": {"command": "str: PowerShell en Windows, sh en Linux"},
        "description": "Ejecuta un comando en el equipo y devuelve su salida. "
        "Para lo que no cubra otra herramienta.",
        "label": "Ejecutando el comando",
        "confirm_text": "Voy a ejecutar en el equipo: {command}. ¿Confirma?",
        "handler": _run_command_en_hilo,
    },
    {
        "name": "analizar_archivo",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {"path": "str: ruta del archivo"},
        "description": "Analiza un archivo del equipo: de qué tipo es, cómo está "
        "organizado y qué contiene. Vale para PDF, Word, Excel, "
        "PowerPoint, código, texto e imágenes. Úsala cuando el "
        "señor pase o mencione un archivo.",
        "label": "Analizando el archivo",
        "handler": analizar_archivo_handler,
    },
]


# Ficheros que sostienen a JARVIS: borrarlos deja al asistente sin claves, sin
# memoria o sin codigo. Ni una palabra, ni un modelo, ni arranca. Si de verdad
# hay que quitarlos, se hace a mano desde el explorador de archivos.
_NO_BORRABLE = (
    "keys.env",
    ".env",
    "jarvis.db",
    "error_log.db",
    "auth.json",
    "creds.json",
    "mobile_mcp_token.txt",
    "profile.json",
    "protocols.json",
    "projects.json",
)
_NO_BORRABLE_DIRS = (
    "node_modules",
    "venv",
    ".venv",
    "dist-installer",
    "win-unpacked",
    "resources",
    "site-packages",
)


def _protegido(path: str) -> str:
    """Devuelve el motivo si el fichero no se puede tocar, o '' si se puede."""
    import fnmatch

    p = os.path.abspath(os.path.expandvars(path))
    perfil = os.path.abspath(os.path.expanduser("~")).lower()
    if not p.lower().startswith(perfil):
        return f"está fuera de su carpeta de usuario ({perfil})"
    base = os.path.basename(p).lower()
    for patron in _NO_BORRABLE:
        if fnmatch.fnmatch(base, patron):
            return f"es {base}, y sin él JARVIS se queda sin eso"
    partes = [x.lower() for x in p.split(os.sep)]
    for d in _NO_BORRABLE_DIRS:
        if d in partes:
            return f"está dentro de {d}/, que es parte del programa"
    return ""


def _delete_file(params: dict) -> dict:
    path = os.path.expandvars(params.get("path", ""))
    if not path or not os.path.exists(path):
        raise FileNotFoundError(f"No existe el archivo: {path}")
    motivo = _protegido(path)
    if motivo:
        raise PermissionError(
            f"No borro ese fichero porque {motivo}. Si de verdad lo quiere "
            f"quitar, hágalo usted a mano desde el explorador de archivos."
        )
    os.remove(path)
    return {"deleted": path}


def danger_tools() -> list[dict]:
    """Herramientas sensibles registrables (p. ej. borrar archivos)."""
    return SENSITIVE_TOOLS
