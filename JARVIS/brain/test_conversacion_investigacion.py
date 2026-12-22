"""Prueba conversaciones de investigacion de verdad, sin red y sin modelo.

No simula que el codigo este bien: llama a `_handle` de verdad y lo que
importa es que salte una excepcion o que la conversacion se rompa. Las
llamadas a internet y al modelo se sustituyen por dobles que DEVUELVEN algo
(falla si un doble devuelve algo que el codigo no espera) o LANZAN un error
como lo haria la red.

    python test_conversacion_investigacion.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
import types
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-conv-"))

_fallos: list = []
_caso_num = [0]


def comprobar(condicion, texto):
    print(f"    · {'OK' if condicion else 'FALLA'}  {texto}")
    if not condicion:
        _fallos.append(texto)
    return bool(condicion)


# --------------------------------------------------------------------------- #
# Dobles
# --------------------------------------------------------------------------- #
class _Respuesta:
    """Lo que devuelve la web de mentira: una pagina real de 5000 caracteres."""

    def __init__(self, largo=5000):
        self.largo = largo

    def get(self, k, default=None):
        return {"content": ("Detalle del tema. " * (self.largo // 20))}.get(k, default)


def _instalar_dobles(fallo_web=False):
    """Sustituye web_tools y el router por dobles sin red."""
    import tools.web_tools as wt

    llamadas = {"search": 0, "fetch": 0, "wiki": 0, "router": 0}

    def search(params):
        llamadas["search"] += 1
        if fallo_web:
            raise RuntimeError("red caida (simulado)")
        return {
            "results": [
                {
                    "url": "https://a.example/1",
                    "title": "Fuente A",
                    "snippet": "sobre el tema",
                },
                {
                    "url": "https://b.example/2",
                    "title": "Fuente B",
                    "snippet": "mas del tema",
                },
                {"url": "https://c.example/3", "title": "Fuente C", "snippet": "y mas"},
            ]
        }

    def fetch(params):
        llamadas["fetch"] += 1
        if fallo_web:
            raise RuntimeError("no se pudo leer (simulado)")
        return _Respuesta()

    def quick(params):
        llamadas["search"] += 1
        if fallo_web:
            raise RuntimeError("plazo agotado (simulado)")
        return {
            "results": [
                {"url": "https://q.example/1", "title": "R", "snippet": "rapido"}
            ]
        }

    def wiki(topic):
        llamadas["wiki"] += 1
        return [{"url": "https://es.wikipedia.org/x", "title": "Wiki"}]

    wt.web_search_results_handler = search
    wt.web_fetch_handler = fetch
    wt.quick_web_search_handler = quick
    wt._search_wiki = wiki

    class _Router:
        # Deliberadamente permisivo: si el doble exigiera una firma concreta,
        # un fallo del DOBLE parecería un fallo de JARVIS.
        def respond(self, *a, **kw):
            llamadas["router"] += 1
            mensajes = a[0] if a else kw.get("messages") or []
            if isinstance(mensajes, list):
                for m in mensajes:
                    if not isinstance(m, dict):
                        # un fallo del doble debe leerse como fallo del test.
                        raise AssertionError(  # noqa: TRY004 (doble de test: debe leerse como fallo del test)
                            f"mensaje que NO es un diccionario: {type(m).__name__}"
                        )
                    if "content" in m and not isinstance(m.get("content"), str):
                        raise AssertionError(
                            f"content que no es texto: {type(m['content']).__name__}"
                        )
            return {"reply": "Resumen de prueba, señor."}

    return llamadas, _Router


# --------------------------------------------------------------------------- #
# Conversaciones completas
# --------------------------------------------------------------------------- #
def _conversa(nombre, pasos, fallo_web=False):
    """Aplica una lista de mensajes en orden, como una conversación."""
    import main

    llamadas, router = _instalar_dobles(fallo_web=fallo_web)
    main.brain.router = router
    main.brain._pending_deep = None
    main.brain._pending_scan = None
    outs = []
    errores = []
    for paso in pasos:
        _caso_num[0] += 1
        try:
            r = main._handle(paso, "text")
            outs.append(r if isinstance(r, str) else f"<{type(r).__name__}>")
        except Exception:
            errores.append((paso, traceback.format_exc()))
    print(f"  [{nombre}]")
    for paso, err in errores:
        print(f"      ENTRADA: {paso!r}")
        # Solo las últimas líneas del traceback: el archivo y la línea dicen
        # dónde está el fallo de verdad.
        utiles = [x.strip() for x in err.strip().splitlines() if x.strip()]
        for linea in utiles[-4:]:
            print(f"      {linea}")
    return outs, errores, llamadas


def probar_investigar_y_profundizar():
    outs, errs, _ = _conversa(
        "investigar -> si -> profundizar",
        [
            "investiga la energia nuclear",
            "si",
        ],
    )
    comprobar(not errs, "investigar y decir «si» no revienta")
    comprobar(
        bool(outs) and all(isinstance(o, str) and o.strip() for o in outs),
        "y devuelve texto en los dos turnos",
    )
    if len(outs) >= 2:
        comprobar(
            "?" in outs[0] or "quiere" in outs[0].lower(),
            f"el primer turno ofrece profundizar: {outs[0][:70]!r}",
        )


def probar_leer_fuentes():
    outs, errs, _ = _conversa(
        "investigar -> lee las fuentes",
        [
            "investiga la energia nuclear",
            "lee las fuentes",
        ],
    )
    comprobar(not errs, "pedir las fuentes enteras no revienta")
    if len(outs) >= 2:
        comprobar("http" in outs[1], f"el segundo turno trae enlaces: {outs[1][:70]!r}")


def probar_no():
    outs, errs, _ = _conversa(
        "investigar -> no",
        [
            "investiga la energia nuclear",
            "no",
        ],
    )
    comprobar(not errs, "decir «no» no revienta")
    if len(outs) >= 2:
        comprobar(
            "servido" in outs[1].lower() or "otra" in outs[1].lower(),
            f"contesta cerrando el tema: {outs[1][:70]!r}",
        )


def probar_sin_red():
    _outs, errs, _ = _conversa(
        "sin red: investigar y profundizar",
        [
            "investiga la energia nuclear",
            "si",
        ],
        fallo_web=True,
    )
    comprobar(not errs, "sin red, no revienta (solo debe decirlo)")


def probar_variantes():
    """Las formas que de verdad escribe la gente al contestar."""
    for sufijo in [
        "sí",
        "si",
        "claro",
        "adelante",
        "dale",
        "vale",
        "más",
        "sí por favor",
        "lee las fuentes",
        "lee los enlaces",
        "cuéntame más",
        "sí, las fuentes enteras",
        "ok",
        "no",
        "basta",
        "suficiente",
        "gracias",
        "con eso me vale",
    ]:
        _conversa(f"contestar: {sufijo!r}", ["investiga la energia nuclear", sufijo])


def probar_sale_en_espanol():
    """La respuesta se la lee el señor: si se le cuela una palabra en otro
    idioma, lo ve. Antes el primer turno de una investigación empezaba por
    'He investigated', en inglés, dentro de una frase en español."""
    outs, errs, _ = _conversa(
        "investigar: el idioma de la respuesta",
        [
            "investiga la energia nuclear",
        ],
    )
    comprobar(not errs, "la investigación responde sin reventar")
    if outs:
        r = outs[0]
        for mala in ("He investigated", "I've", "I have", "Here is", "Sorry"):
            comprobar(mala not in r, f"no dice {mala!r} en inglés: {r[:60]!r}")
        comprobar(
            "Sí," in r or "Sí ," not in r,
            f"y no pierde el espacio tras «Sí,»: {r[:60]!r}",
        )


def probar_contestar_con_numero():
    """Contestar con un número a una pregunta pendiente.

    La expresión se llamaba `_numero` pero se había declarado `_lock_numero`.
    Respondiendo "2" salía un NameError que el llamante se comía en silencio:
    el permiso se quedaba pendiente para siempre y JARVIS no contestaba nada.
    """
    from orchestrator import inbox

    pregunta = {
        "question": "¿Sigo?",
        "options": [
            {"label": "Sí", "value": "si"},
            {"label": "No", "value": "no"},
            {"label": "Cancelar", "value": "cancelar"},
        ],
    }
    for texto, esperado in (
        ("2", "no"),
        ("1", "si"),
        ("3", "cancelar"),
        ("2)", "no"),
        (" 2 ", "no"),
    ):
        try:
            ok, valor = inbox._coincide(texto, pregunta)
        except Exception as exc:
            comprobar(
                False, f"contestar {texto!r} no revienta ({type(exc).__name__}: {exc})"
            )
            continue
        comprobar(
            ok is True and valor == esperado,
            f"contestar {texto!r} elige {esperado!r} (dio {valor!r})",
        )


def probar_sin_investigacion_previa():
    """Contestar «si» sin que haya investigación previa: no debe romper."""
    _outs, errs, _ = _conversa("si sin nada pendiente", ["si", "claro", "no"])
    comprobar(not errs, "un «si» suelto, sin investigación pendiente, no revienta")


def probar_balon_de_oro_no_es_memoria():
    """«quién ganó el Balón de Oro ayer» se BUSCA, no se contesta de memoria.

    El doble de router contesta como contestaba el modelo: de memoria y sin
    pedir herramientas. Si la respuesta final fuese ese texto, JARVIS habría
    soltado el ganador de un año cualquiera. Lo que importa es que se haya
    buscado (el doble de búsqueda cuenta llamadas) y que la respuesta venga
    de las fuentes, no del modelo.
    """
    outs, errs, llamadas = _conversa(
        "balón de oro ayer",
        [
            "quién ganó el balón de oro ayer",
        ],
    )
    comprobar(not errs, "la pregunta factual no revienta")
    comprobar(
        llamadas["search"] >= 1, f"se buscó en la web ({llamadas['search']} búsquedas)"
    )
    if outs:
        comprobar(
            "Resumen de prueba" not in outs[0],
            f"no se contestó con el texto de memoria del modelo: {outs[0][:70]!r}",
        )
        comprobar(
            "Según" in outs[0] or "señor" in outs[0].lower(),
            f"la respuesta viene con fuente: {outs[0][:70]!r}",
        )


def probar_balon_sin_palabra_pregunta():
    """«el balon de oro ayer», sin «quién», también se investiga solo."""
    _outs, errs, llamadas = _conversa(
        "balón de oro sin pregunta",
        [
            "el balon de oro ayer",
        ],
    )
    comprobar(not errs, "el evento sin palabra de pregunta no revienta")
    comprobar(
        llamadas["search"] >= 1, f"también se buscó ({llamadas['search']} búsquedas)"
    )


def probar_red_de_seguridad_actualidad():
    """Si el modelo contesta actualidad SIN pedir herramientas, se fuerza la
    búsqueda igualmente (red de seguridad de chat.py). Se llama al respondedor
    directo con un router que contesta de memoria y un tool loop que graba el
    plan que le llega: el plan tiene que ser una búsqueda web con el año.
    """
    import datetime as _dt

    import chat as _chat
    import main as _main

    visto = {}

    class _RouterMemoria:
        def respond(self, *a, **kw):
            visto["light"] = kw.get("light")
            return {"reply": "Fue Vinicius el año pasado, señor."}

    def _loop_graba(messages, plan, **kw):
        visto["plan"] = plan
        visto["max_rounds"] = kw.get("max_rounds")
        return "FINAL CON DATOS"

    _mr = sys.modules.get("model_router")
    _fake = False
    _orig_has = None
    try:
        if _mr is not None and hasattr(_mr, "_has_internet"):
            _orig_has = _mr._has_internet
            _mr._has_internet = lambda: True
        else:
            _mod = types.ModuleType("model_router")
            _mod._has_internet = lambda: True
            sys.modules["model_router"] = _mod
            _fake = True
        _orig_loop = _main._run_tool_loop
        _orig_dev = _main._intencion_desarrollo
        _main._run_tool_loop = _loop_graba
        _main._intencion_desarrollo = lambda texto: ""
        try:
            cerebro = types.SimpleNamespace(
                router=_RouterMemoria(), tools=None, loop=None
            )
            r = _chat._llm_responder(
                "quién ganó el balón de oro ayer", "text", cerebro, lambda ev: None
            )
        finally:
            _main._run_tool_loop = _orig_loop
            _main._intencion_desarrollo = _orig_dev
    finally:
        if _orig_has is not None:
            _mr._has_internet = _orig_has
        elif _fake:
            sys.modules.pop("model_router", None)
    plan = visto.get("plan")
    comprobar(
        isinstance(plan, dict) and plan.get("tool") == "web_search_results",
        f"la memoria del modelo se sustituye por búsqueda web: {plan!r}"[:100],
    )
    if isinstance(plan, dict):
        _q = str((plan.get("parameters") or {}).get("query", ""))
        comprobar(
            str(_dt.datetime.now().year) in _q,
            f"y la consulta lleva el año actual: {_q!r}",
        )
    comprobar(
        visto.get("light") is False,
        "y la pregunta factual no va al modelo ligero (que es el que inventa)",
    )
    comprobar(r == "FINAL CON DATOS", "y se devuelve lo razonado sobre datos")
    comprobar(
        visto.get("max_rounds") == 6, "con rondas de sobra para buscar y contrastar"
    )


def probar_red_de_seguridad_taller():
    """Un encargo de desarrollo va al taller sin depender del modelo, y si el
    taller no puede, se dice en vez de perderse en silencio."""
    import chat as _chat
    import main as _main

    pedidos = []
    _orig_dev = _main._intencion_desarrollo
    _orig_enc = _main._encargar_al_taller
    _main._intencion_desarrollo = lambda texto: "proyecto"
    _main._encargar_al_taller = lambda idea, proy: pedidos.append(idea) or "ENCARGADO"
    try:
        r = _chat._handle("créame una página web para la panadería", "text")
        comprobar(
            r == "ENCARGADO" and len(pedidos) == 1,
            f"el encargo va directo al taller: {r[:80]!r}",
        )
        _main._encargar_al_taller = lambda idea, proy: None
        r = _chat._handle("créame una página web para la panadería", "text")
        comprobar("JARVIS Live" in r, "si el taller falla, se dice")
    finally:
        _main._intencion_desarrollo = _orig_dev
        _main._encargar_al_taller = _orig_enc


def probar_fallo_de_busqueda_honesto():
    """Si la búsqueda revienta por dentro, se DICE: nunca se deja caer al
    modelo para que conteste de memoria."""
    import main as _main

    _orig = _main._research

    def _boom(tema, **kw):
        raise RuntimeError("boom simulado")

    _main._research = _boom
    try:
        outs, errs, _ = _conversa(
            "investigación que revienta",
            [
                "investiga la energía nuclear",
            ],
        )
    finally:
        _main._research = _orig
    comprobar(not errs, "una búsqueda que revienta no rompe la conversación")
    if outs:
        comprobar(
            "falló" in outs[0].lower() or "reintento" in outs[0].lower(),
            f"y se dice que falló en vez de inventar: {outs[0][:70]!r}",
        )
        comprobar(
            "Resumen de prueba" not in outs[0],
            "sin caer al texto de memoria del modelo",
        )


def main_() -> int:
    print("CONVERSACION DE INVESTIGACION · sin red y sin modelo")
    probar_investigar_y_profundizar()
    probar_leer_fuentes()
    probar_no()
    probar_sin_red()
    probar_sale_en_espanol()
    probar_contestar_con_numero()
    probar_sin_investigacion_previa()
    probar_variantes()
    probar_balon_de_oro_no_es_memoria()
    probar_balon_sin_palabra_pregunta()
    probar_red_de_seguridad_actualidad()
    probar_red_de_seguridad_taller()
    probar_fallo_de_busqueda_honesto()

    print()
    if _fallos:
        print(f"{len(_fallos)} COMPROBACIONES FALLIDAS:")
        for f in _fallos:
            print(f"  · {f}")
        return 1
    print("CONVERSACIONES DE INVESTIGACION ESTABLES.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
