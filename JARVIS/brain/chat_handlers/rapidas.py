"""Respuestas al instante, sin modelo: hora, fecha, cuentas y fútbol.

Preguntas sencillas como «qué hora es» o «cómo quedó el Real Madrid» iban al
modelo (hasta 20 s, o un error si no hay cuota). Aquí se contestan con datos
reales y en menos de un segundo. Solo casan frases completas y claras; todo lo
demás devuelve None y sigue su camino.
"""

from __future__ import annotations

import ast
import datetime as _dt
import json
import logging
import operator
import os
import re
import shutil
import unicodedata
import urllib.parse
import urllib.request
from functools import lru_cache

log = logging.getLogger("brain.chat_handlers.rapidas")

_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
          "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
# Clave pública de pruebas de TheSportsDB (la antigua «3» está desactivada).
_SPORTS = "https://www.thesportsdb.com/api/v1/json/123/"


def _norm(texto: str) -> str:
    t = unicodedata.normalize("NFKD", (texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    # La coma entre dígitos es decimal («2,5 por 3»): se conserva.
    t = re.sub(r"[¿?¡!;:]|(?<!\d)[.,]|[.,](?!\d)", " ", t)
    t = re.sub(r"\b(?:jarvis|por favor|porfa|oye|venga|dime|ahora mismo)\b", " ", t)
    return " ".join(t.split())


# ------------------------------------------------------------------ hora y fecha
_HORA = re.compile(r"(?:que )?hora (?:es|tienes|son)(?: ahora)?|la hora|hora actual")
_FECHA = re.compile(
    r"(?:que )?(?:dia|fecha) (?:es|es hoy|estamos|es el dia de hoy)(?: hoy)?|"
    r"a (?:que )?(?:dia|fecha) estamos|(?:que )?dia (?:de la semana )?es hoy|la fecha(?: de hoy)?"
)


def _hora_fecha(t: str) -> str | None:
    ahora = _dt.datetime.now()
    if _HORA.fullmatch(t):
        return f"Son las {ahora:%H:%M}, señor."
    if _FECHA.fullmatch(t):
        return (f"Hoy es {_DIAS[ahora.weekday()]}, {ahora.day} de "
                f"{_MESES[ahora.month - 1]} de {ahora.year}.")
    return None


# ------------------------------------------------------------------ cuentas
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod}
_PREFIJO = re.compile(r"^(?:cuanto (?:es|son|seria|da)|calcula|cuanto va a ser|resuelve)\s+(.+)$")


def _eval(nodo):
    if isinstance(nodo, ast.Constant) and isinstance(nodo.value, (int, float)):
        return nodo.value
    if isinstance(nodo, ast.BinOp) and type(nodo.op) in _OPS:
        a, b = _eval(nodo.left), _eval(nodo.right)
        if isinstance(nodo.op, ast.Pow) and abs(b) > 100:
            raise ValueError("exponente enorme")
        return _OPS[type(nodo.op)](a, b)
    if isinstance(nodo, ast.UnaryOp) and isinstance(nodo.op, (ast.USub, ast.UAdd)):
        v = _eval(nodo.operand)
        return -v if isinstance(nodo.op, ast.USub) else v
    raise ValueError("expresión no permitida")


def _cuenta(t: str) -> str | None:
    m = _PREFIJO.match(t)
    expr = m.group(1) if m else t
    expr = re.sub(r"\bdividido (?:por|entre)\b|\bentre\b", "/", expr)
    expr = re.sub(r"\bpor\b|\bx\b", "*", expr)
    expr = re.sub(r"\bmas\b", "+", expr)
    expr = re.sub(r"\bmenos\b", "-", expr)
    expr = re.sub(r"\belevado a\b", "**", expr)
    expr = re.sub(r"(?<=\d),(?=\d)", ".", expr).replace("^", "**")
    if not re.fullmatch(r"[\d\s+\-*/().%]+", expr) or not re.search(r"\d\s*[+\-*/%]+\s*\(?\s*\d", expr):
        return None
    try:
        valor = _eval(ast.parse(expr.strip(), mode="eval").body)
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, TypeError):
        return None
    if isinstance(valor, float):
        valor = int(valor) if valor.is_integer() else round(valor, 6)
    return f"{expr.strip()} = {valor}"


# ------------------------------------------------------------------ este equipo
_DISCO = re.compile(
    r"(?:cuanto )?(?:espacio|sitio)(?: libre)?(?: me)?(?: queda| tengo| hay)?(?: libre)?"
    r"(?: (?:en|de) (?:el )?(?:disco(?: duro)?|unidad)(?: (?P<u>[a-z]))?| (?:en|de) (?:mi |este )?(?:pc|ordenador|equipo))?"
)
_PIEZAS = re.compile(
    r"(?:que|cual es (?:el|la)) (?:procesador|cpu)(?: y cuanta (?:memoria(?: ram)?|ram))?"
    r"(?: (?:tiene|tengo))?(?: (?:este|mi|el) (?:ordenador|pc|equipo))?(?: y cuanta (?:memoria(?: ram)?|ram))?(?: tiene| tengo)?|"
    r"cuanta (?:memoria ram|ram)(?: (?:tiene|tengo|hay))?(?: (?:este|mi|el) (?:ordenador|pc|equipo))?"
)


def _cpu() -> str:
    if os.name == "nt":
        import winreg

        ruta = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, ruta) as k:
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    with open("/proc/cpuinfo", encoding="utf-8") as fh:
        return next(l.split(":", 1)[1].strip() for l in fh if l.startswith("model name"))


def _ram_gb() -> float:
    if os.name != "nt":
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3
    import ctypes

    class _Estado(ctypes.Structure):
        _fields_ = [("largo", ctypes.c_ulong), ("carga", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("total", "libre", "tp", "lp", "tv", "lv", "ext")
        ]

    e = _Estado()
    e.largo = ctypes.sizeof(e)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(e))
    return e.total / 1024**3


def _maquina(t: str) -> str | None:
    d = _DISCO.fullmatch(t)
    if d and ("disco" in t or "espacio" in t):
        if d.group("u") and os.name == "nt":
            raiz = d.group("u").upper() + ":\\"
        else:
            raiz = os.path.abspath(os.sep)
        u = shutil.disk_usage(raiz)
        return (f"Quedan {u.free / 1024**3:.0f} GB libres de {u.total / 1024**3:.0f} GB "
                f"en {raiz}, señor.")
    if _PIEZAS.fullmatch(t):
        partes = []
        if "procesador" in t or "cpu" in t:
            partes.append(f"Procesador: {_cpu()}.")
        if "ram" in t or "memoria" in t:
            partes.append(f"Memoria RAM: {_ram_gb():.1f} GB.")
        return " ".join(partes)
    return None


# ------------------------------------------------------------------ fútbol
_DIA = r"(?: (?:hoy|ayer|anoche|esta noche|este fin de semana|el ultimo partido|ultimo partido|el partido|el finde))*"
_RESULTADO = re.compile(
    r"(?:como|que) (?:quedo|fue|salio)(?: el partido d[eo]l?)? (?P<eq>[a-z0-9 ]{3,30}?)" + _DIA + "|"
    r"(?:cual fue )?(?:el )?(?:ultimo )?resultado (?:d[eo]l?|de la|de los) (?P<eq2>[a-z0-9 ]{3,30}?)" + _DIA + "|"
    r"(?:quien|que equipo) gano(?: el partido d[eo]l?)? (?P<eq3>[a-z0-9 ]{3,30}?)" + _DIA + "|"
    r"(?:que tal|como) (?:le fue|le ha ido) (?:al |a la )(?P<eq4>[a-z0-9 ]{3,30}?)" + _DIA
)
_PROXIMO = re.compile(
    r"(?:cuando|a que hora) (?:juega|juegan|es el partido d[eo]l?) (?P<eq>[a-z0-9 ]{3,30}?)"
    r"(?: (?:hoy|manana|otra vez|proximo partido|el proximo partido))*"
)
_ARTICULO = re.compile(r"^(?:el|la|los|las)\s+")
# Cómo se les llama de palabra a los equipos grandes (la API busca por nombre oficial).
_ALIAS = {"madrid": "real madrid", "real madrid": "real madrid", "barsa": "barcelona",
          "barca": "barcelona", "barcelona": "barcelona", "atleti": "atletico madrid",
          "atletico": "atletico madrid", "atletico de madrid": "atletico madrid",
          "betis": "real betis", "sevilla": "sevilla", "valencia": "valencia",
          "athletic": "athletic club", "real sociedad": "real sociedad",
          "villarreal": "villarreal"}


def _get(ruta: str, **p):
    with urllib.request.urlopen(f"{_SPORTS}{ruta}?{urllib.parse.urlencode(p)}", timeout=6) as r:
        return json.load(r)


@lru_cache(maxsize=64)
def _equipo(nombre: str):
    """(id, nombre oficial) del equipo de fútbol, o None si no es uno claro."""
    palabras = {w for w in nombre.split() if len(w) > 2}
    for e in _get("searchteams.php", t=nombre).get("teams") or []:
        oficial = set(_norm(e.get("strTeam") or "").split())
        if e.get("strSport") == "Soccer" and palabras and palabras <= oficial:
            return e["idTeam"], e["strTeam"]
    return None


def _marcador(ev: dict) -> str:
    f = ev.get("dateEvent", "")
    return (f"{ev.get('strHomeTeam')} {ev.get('intHomeScore')}-{ev.get('intAwayScore')} "
            f"{ev.get('strAwayTeam')} ({ev.get('strLeague')}, {f[8:10]}/{f[5:7]})")


def _futbol(t: str) -> str | None:
    prox = _PROXIMO.fullmatch(t)
    res = _RESULTADO.fullmatch(t)
    m = prox or res
    if not m:
        return None
    nombre = next((v for k, v in m.groupdict().items() if v), "")
    nombre = _ARTICULO.sub("", nombre.strip())
    nombre = _ALIAS.get(nombre, nombre)
    try:
        eq = _equipo(nombre)
    except Exception as exc:  # la API gratuita se cae o limita a menudo
        log.debug("fútbol rápido: %s", exc)
        eq = None
    if not eq:
        # Equipo conocido pero API caída: la búsqueda web rápida. Si no es un
        # equipo (p. ej. «quién ganó el Balón de Oro»), sigue su camino.
        return _web(nombre, t) if nombre in _ALIAS.values() else None
    idt, oficial = eq
    try:
        if prox:
            ev = (_get("eventsnext.php", id=idt).get("events") or [None])[0]
            if not ev:
                return f"No encuentro el próximo partido del {oficial}, señor."
            f = ev.get("dateEvent", "")
            return (f"{ev.get('strHomeTeam')} - {ev.get('strAwayTeam')} el {f[8:10]}/{f[5:7]} "
                    f"a las {(ev.get('strTime') or '')[:5]} UTC ({ev.get('strLeague')}).")
        hoy = _dt.date.today().isoformat()
        sig = (_get("eventsnext.php", id=idt).get("events") or [{}])[0]
        if sig.get("dateEvent") == hoy and re.search(r"\b(hoy|esta noche)\b", t):
            return _web(oficial, t)  # juega hoy: el marcador de la API llega tarde
        jugados = [e for e in (_get("eventslast.php", id=idt).get("results") or [])
                   if e.get("intHomeScore") not in (None, "")]
        if not jugados:
            return _web(oficial, t)
        ev = max(jugados, key=lambda e: e.get("dateEvent", ""))
        if ev.get("dateEvent") < (_dt.date.today() - _dt.timedelta(days=2)).isoformat():
            return _web(oficial, t)  # la API gratuita va con retraso: puede no ser el último
        return _marcador(ev) + "."
    except Exception as exc:
        log.debug("fútbol rápido: %s", exc)
        return _web(oficial, t)


def _web(equipo: str, t: str) -> str | None:
    """Una sola búsqueda web corta del último partido (1-2 s), sin investigar a fondo."""
    cuando = "ayer" if re.search(r"\b(ayer|anoche)\b", t) else "hoy"
    try:
        from main import _research

        return _research(f"{equipo} resultado partido {cuando}", quick=True, dias=2)
    except Exception as exc:
        log.debug("fútbol web: %s", exc)
        return None


def handle(cleaned: str, brain, emit) -> str | None:
    t = _norm(cleaned)
    if not t or len(t) > 90:
        return None
    for fn in (_hora_fecha, _cuenta, _maquina, _futbol):
        try:
            r = fn(t)
        except Exception as exc:
            log.debug("%s: %s", fn.__name__, exc)
            r = None
        if r:
            return r
    return None
