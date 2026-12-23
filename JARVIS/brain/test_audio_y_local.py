"""Enchufar un altavoz sin reiniciar, y que el modelo local llegue a contestar.

python test_audio_y_local.py
"""

from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


class _Motor:
    has_input = False
    has_output = False
    reaperturas = 0

    def start(self):
        return False

    def stop_playback(self, emit=True):
        pass

    def reabrir(self):
        self.reaperturas += 1
        self.has_output = True
        return True


def altavoz_en_caliente() -> None:
    from voice import audio
    from voice.manager import VoiceManager

    motor = _Motor()
    vm = VoiceManager(engine=motor, on_text=lambda t: None, emit=lambda e: None)
    vm._loop = lambda: None
    vistas = [(0, 1), (0, 1), (1, 1)]
    real = audio.dispositivos_windows
    audio.dispositivos_windows = lambda: vistas.pop(0) if len(vistas) > 1 else vistas[0]
    try:
        hilo = threading.Thread(target=vm._vigilar_audio, args=(0.01,), daemon=True)
        hilo.start()
        time.sleep(0.3)
        vm._active = False
        hilo.join(2)
    finally:
        audio.dispositivos_windows = real
    assert motor.reaperturas == 1, f"reabre una vez, no {motor.reaperturas}"
    assert vm._thread is not None, "con altavoz arranca el bucle de voz"


def modelo_local() -> None:
    import model_router
    from ai_gateway import gateway
    from config import Config

    recibido = {}

    class Ollama(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def _json(self, datos):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(datos).encode())

        def do_GET(self):
            self._json({"models": [{"name": Config.FALLBACK_MODEL}]})

        def do_POST(self):
            largo = int(self.headers["Content-Length"])
            recibido.update(json.loads(self.rfile.read(largo)))
            self._json({"message": {"content": "contesta el local"}})

    srv = HTTPServer(("127.0.0.1", 0), Ollama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Config.OLLAMA_HOST = f"http://localhost:{srv.server_port}"
    router = model_router.ModelRouter()
    model_router._ollama_cache.update(t=0.0, v=False)
    assert router.ollama_available(), "ve el modelo local"

    def gemini_colgado(_mensajes, _vision=None):
        time.sleep(model_router._queda())

    router._chat_gemini = gemini_colgado
    g = gateway.AIGateway(router)
    g._cadena = lambda *_a: [("gemini", "x"), ("ollama", Config.FALLBACK_MODEL)]
    Config.LLM_MAX_RETRIES = 0
    mensajes = [{"role": "system", "content": "x" * 30000}]
    mensajes += [{"role": "user", "content": f"hola {i}"} for i in range(9)]
    r = g.chat(mensajes, "general", segundos=4)
    srv.shutdown()
    assert r.get("reply") == "contesta el local", r
    assert len(recibido["messages"]) == 5, "aviso corto y cuatro turnos"
    assert len(json.dumps(recibido)) < 3000, "el prompt largo no viaja al local"


if __name__ == "__main__":
    altavoz_en_caliente()
    modelo_local()
    print("AUDIO EN CALIENTE Y MODELO LOCAL: BIEN")
