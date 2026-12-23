"""Chat del notch con cada agente. Sin red: los motores se sustituyen."""

import os
import sys
import tempfile
import time

os.environ["JARVIS_DATA_DIR"] = tempfile.mkdtemp(prefix="jarvis-agentes-")

import agentes_chat as ac

fallos = 0


def comprobar(ok, que):
    global fallos
    fallos += not ok
    print(("  · OK  " if ok else "  · FALLA  ") + que)


def espera(agente):
    fin = time.time() + 10
    while ac.conversacion(agente)["ocupado"] and time.time() < fin:
        time.sleep(0.02)


vistos = []


def falso(agente, prompt, archivo, previos, sesion):
    vistos.append((agente, prompt, archivo, len(previos), sesion))
    if prompt == "lento":
        time.sleep(0.5)
    if prompt == "rompe":
        raise RuntimeError("se cayó")
    return {"ok": True, "reply": f"{agente}: {prompt}"}


ac._ejecutar = falso
ac.motivo_no_disponible = lambda a: "no está" if a == "freebuff" else ""
C, O = "integration_claude", "agent_opencode"

ac.enviar(C, "hola")
espera(C)
ac.enviar(O, "buenas")
espera(O)
comprobar([m["content"] for m in ac.conversacion(C)["mensajes"]] == ["hola", f"{C}: hola"], "Claude contesta en su chat")
comprobar(len(ac.conversacion(O)["mensajes"]) == 2, "y OpenCode en el suyo, sin mezclarse")
ac.enviar(C, "sigue", __file__)
espera(C)
comprobar(vistos[-1][3] == 2 and vistos[-1][4] == vistos[0][4], "el segundo mensaje sigue la misma sesión")
comprobar(vistos[-1][2] == __file__ and "📎" in ac.conversacion(C)["mensajes"][2]["content"], "el archivo llega al agente")
comprobar(not ac.enviar(C, "x", "Z:/no/existe.txt")["ok"], "un archivo que no existe se rechaza")
comprobar(not ac.enviar("freebuff", "hola")["ok"], "sin agente instalado lo dice y no lo intenta")
ac.enviar(C, "lento")
comprobar(not ac.enviar(C, "otro")["ok"] and ac.enviar(O, "a la vez")["ok"], "uno ocupado no bloquea a los demás")
ac.parar(C)
espera(C)
comprobar(ac.conversacion(C)["mensajes"][-1]["content"] == "Parado.", "se puede parar")
ac.enviar(C, "rompe")
espera(C)
comprobar("se cayó" in ac.conversacion(C)["mensajes"][-1]["content"], "un fallo se cuenta y lo deja libre")
espera(O)
ac._datos = None
comprobar(len(ac.conversacion(C)["mensajes"]) == 8, "la conversación sobrevive a un reinicio")
ac.nueva(C)
comprobar(ac.conversacion(C)["mensajes"] == [], "«Nueva» la vacía")

pasos = ac.leer_transcripcion([
    'cortada"}',
    '{"type":"user","message":{"content":"texto"}}',
    '{"type":"assistant","message":{"content":[{"type":"tool_use","id":"1","name":"Edit","input":{"file_path":"C:/a/b.py"}}]}}',
])
comprobar(pasos == [{"id": "1", "tool": "Edit", "detalle": "b.py"}], "lee qué está haciendo Claude Code")

print("AGENTES DEL NOTCH VERIFICADOS." if not fallos else f"{fallos} FALLOS")
sys.exit(1 if fallos else 0)
