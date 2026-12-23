"""La busqueda semantica, comprobada de verdad.

El fallo que se escondia: `_hash_embedding` pide el texto Y la dimension, y
al reescribir `_embed` se llamaba con un solo argumento. El TypeError lo
tragaba el `except` de `search`, y la busqueda devolvia [] SIEMPRE, sin decir
nada. Ahora se comprueba que devuelve algo.

    python test_memoria_semantica.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-sem-"))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def main_() -> int:
    print("MEMORIA SEMANTICA · la busqueda devuelve algo, y se dice como funciona")

    from memory.semantic import semantic_memory

    # --- 1. El vector tiene la dimension que pide la coleccion ---------
    v = semantic_memory._embed("una frase de prueba")
    comprobar(
        isinstance(v, list) and len(v) == semantic_memory._dim,
        f"el vector tiene {semantic_memory._dim} dimensiones "
        f"(tiene {len(v) if isinstance(v, list) else '?'})",
    )
    comprobar(all(isinstance(x, float) for x in v), "y son todos numeros")
    total = sum(x * x for x in v) ** 0.5
    comprobar(abs(total - 1.0) < 0.01, f"y esta normalizado (norma {total:.4f})")

    # --- 2. Y la busqueda no se rompe en silencio -----------------------
    r = semantic_memory.search("prueba")
    comprobar(
        isinstance(r, list),
        f"la busqueda devuelve una lista (no revienta: {type(r).__name__})",
    )

    # --- 3. Y se dice de que modo esta, y con que motor ----------------
    modo = getattr(semantic_memory, "modo", "")
    operativo = semantic_memory.modo_operativo()
    estado = semantic_memory.estado()
    comprobar(modo in ("lexico", "semantico"), f"dice en que modo esta: {modo!r}")
    comprobar(
        operativo == "lexico" or operativo.startswith("semantico:"),
        f"y con que motor: {operativo!r}",
    )
    comprobar(
        estado.get("dimensiones") == semantic_memory._dim
        and estado.get("coleccion") == semantic_memory._collection,
        f"el estado cuadra con la coleccion {estado.get('coleccion')}",
    )
    if modo == "lexico":
        print(
            "       (sin Gemini ni Ollama, la busqueda es LEXICA: "
            "coincidencia de palabras, no de significado)"
        )
    elif semantic_memory.motor == "gemini":
        print(
            "       (con Gemini, la busqueda es semantica de verdad y "
            "funciona en Docker sin Ollama)"
        )
    else:
        print("       (con Ollama, la busqueda es semantica de verdad)")

    # --- 4. Y guardar y recuperar funciona -----------------------------
    semantic_memory.add("user", "el rojo es mi color favorito")
    semantic_memory.add("assistant", "anotado, señor")
    r = semantic_memory.search("color favorito")
    comprobar(
        isinstance(r, list) and len(r) >= 1,
        f"lo que se guarda, se encuentra ({len(r) if isinstance(r, list) else 0})",
    )
    turnos = semantic_memory.recall_context("color favorito")
    comprobar(isinstance(turnos, list), "y se puede usar como contexto del modelo")

    # --- 5. Lo que no viene a cuento no ocupa contexto -----------------
    if modo == "semantico":
        ruido = semantic_memory.search("el clima en Islandia mañana", limit=2)
        comprobar(
            not ruido,
            f"una pregunta que no tiene que ver no saca recuerdos "
            f"(salieron {len(ruido)})",
        )

    # --- 6. Ollama local funciona de verdad (con un doble) -------------
    # Sin Ollama de verdad a mano, se levanta un doble que sirve vectores
    # fijos en /api/embed: demuestra el cableado entero (resolver motor ->
    # HTTP -> vector normalizado), no solo que el codigo no revienta.
    import json as _js
    import threading as _th
    from http.server import BaseHTTPRequestHandler as _H
    from http.server import HTTPServer as _Srv

    class _Doble(_H):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0) or 0)
            self.rfile.read(n)
            cuerpo = _js.dumps({"embeddings": [[0.1] * 768]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)

        def log_message(self, *a):
            pass

    doble = _Srv(("127.0.0.1", 0), _Doble)
    _th.Thread(target=doble.serve_forever, daemon=True).start()
    puerto = doble.server_address[1]
    try:
        from config import Config as _Cfg
        from memory import semantic as _sem_mod
        from memory.semantic import SemanticMemory as _Clase

        viejo_host = getattr(_Cfg, "OLLAMA_HOST", "")
        viejo_back = getattr(_Cfg, "EMBED_BACKEND", "auto")
        viejo_dim = getattr(_Cfg, "OLLAMA_EMBED_DIM", 768)
        _Cfg.OLLAMA_HOST = f"http://127.0.0.1:{puerto}"
        _Cfg.EMBED_BACKEND = "ollama"
        _Cfg.OLLAMA_EMBED_DIM = 768
        _sem_mod._ollama_up["t"] = 0.0
        local = _Clase()
        try:
            vec = local._embed("el balon de oro de ayer")
            comprobar(
                local.motor == "ollama",
                f"con Ollama a la vista, el motor es ollama (es {local.motor})",
            )
            comprobar(
                isinstance(vec, list) and len(vec) == 768,
                "y el vector del doble tiene 768 dimensiones",
            )
            norma = sum(x * x for x in vec) ** 0.5
            comprobar(
                abs(norma - 1.0) < 0.01, f"y viene normalizado (norma {norma:.4f})"
            )
        finally:
            _Cfg.OLLAMA_HOST = viejo_host
            _Cfg.EMBED_BACKEND = viejo_back
            _Cfg.OLLAMA_EMBED_DIM = viejo_dim
            _sem_mod._ollama_up["t"] = 0.0
    finally:
        doble.shutdown()

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LA MEMORIA SEMANTICA FUNCIONA Y DICE COMO FUNCIONA.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
