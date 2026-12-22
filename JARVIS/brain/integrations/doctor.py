"""El doctor: que falta para que JARVIS este entero, y como ponerlo.

    python -m integrations.doctor

POR QUE
-------
Seis de las ocho integraciones estan apagadas porque faltan credenciales.
Eso no es un fallo: es una decision del usuario. PERO es un problema de
producto, porque no hay ningun sitio donde se diga:

  - que falta exactamente,
  - donde se pone,
  - que se gana con ello.

Un despliegue con seis integraciones apagadas y un panel que no lo dice
parece un producto roto. Con el doctor, parece un producto a medio
configurar, que es lo que es.

LO QUE DEVUELVE
----------------
Por cada integracion: si esta puesta, que falta si no, y el sitio exacto
donde se pone. Nada de secrets: solo nombres de variable.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN.parent))


# Cada integracion: las variables que necesita, donde se ponen y que se
# gana con ella.
INTEGRACIONES = [
    {
        "nombre": "Modelos (Groq)",
        "variables": ["GROQ_API_KEY"],
        "donde": "El .env del despliegue, o /setup en el navegador",
        "gana": "que JARVIS conteste. Sin esto no habla.",
        "gratis": "https://console.groq.com/keys",
        "esencial": True,
    },
    {
        "nombre": "Modelos (Gemini, de reserva)",
        "variables": ["GEMINI_API_KEY"],
        "donde": "El .env del despliegue",
        "gana": "un segundo proveedor: si Groq se queda sin cuota, JARVIS "
        "sigue contestando con este.",
        "gratis": "https://aistudio.google.com/apikey",
        "esencial": False,
    },
    {
        "nombre": "Discord",
        "variables": ["DISCORD_BOT_TOKEN", "DISCORD_OWNER_ID"],
        "donde": "El .env del despliegue",
        "gana": "hablar con JARVIS desde Discord, con 9 comandos de texto "
        "y las notificaciones al movil.",
        "gratis": "https://discord.com/developers/applications",
        "esencial": False,
    },
    {
        "nombre": "WhatsApp",
        "variables": ["WA_BRIDGE_URL", "WA_BRIDGE_TOKEN"],
        "donde": "El .env del despliegue",
        "gana": "un puente propio de WhatsApp (wa-bridge). El que trae aqui "
        "es para el self-chat del numero del senor.",
        "gratis": "",
        "esencial": False,
    },
    {
        "nombre": "Home Assistant",
        "variables": ["HA_URL", "HA_TOKEN"],
        "donde": "El .env del despliegue",
        "gana": "la casa: luces, enchufes, termostato y cerraduras (estas "
        "ultas piden confirmacion).",
        "gratis": "Un token de larga duracion, en tu perfil de Home Assistant",
        "esencial": False,
    },
    {
        "nombre": "Campus",
        "variables": ["CAMPUS_USER", "CAMPUS_PASSWORD"],
        "donde": "El .env del despliegue",
        "gana": "los apuntes de la universidad: temario, notas y calendario de exams.",
        "gratis": "",
        "esencial": False,
    },
    {
        "nombre": "Calendario",
        "variables": ["GOOGLE_CALENDAR_CREDENTIALS_PATH"],
        "donde": "El .env del despliegue (y el fichero JSON de credenciales)",
        "gana": "el calendario: eventos, recordatorios y agenda.",
        "gratis": "https://console.cloud.google.com/apis/credentials",
        "esencial": False,
    },
    {
        "nombre": "Spotify",
        "variables": ["SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET"],
        "donde": "El .env del despliegue",
        "gana": "controlar la musica: reproducir, pausar y saltar.",
        "gratis": "https://developer.spotify.com/dashboard",
        "esencial": False,
    },
    {
        "nombre": "Correo (Gmail)",
        "variables": ["GMAIL_CREDENTIALS_PATH"],
        "donde": "El .env del despliegue",
        "gana": "leer el correo y buscar mensajes.",
        "gratis": "",
        "esencial": False,
    },
    {
        "nombre": "Proxmox / maquinas virtuales",
        "variables": ["VBOX_GUEST_USER", "VBOX_GUEST_PASSWORD"],
        "donde": "El .env del despliegue",
        "gana": "encender, apagar y usar las maquinas virtuales.",
        "gratis": "",
        "esencial": False,
    },
    {
        "nombre": "Raspberry / Nextcloud",
        "variables": ["RASPBERRY_USER", "RASPBERRY_PASSWORD"],
        "donde": "El .env del despliegue",
        "gana": "la Raspberry por SSH y el Nextcloud por WebDAV.",
        "gratis": "",
        "esencial": False,
    },
    {
        "nombre": "NAS (Synology)",
        "variables": ["NAS_URL", "NAS_USER", "NAS_PASSWORD"],
        "donde": "El .env del despliegue",
        "gana": "el espacio y la salud del NAS, y sus contenedores.",
        "gratis": "",
        "esencial": False,
    },
]


def _puesta(var: str) -> bool:
    v = (os.environ.get(var) or "").strip()
    if not v:
        return False
    # Una ruta a un fichero que no existe no esta puesta de verdad.
    return not var.endswith("_PATH") or Path(v).exists()


def revisar() -> dict:
    """El estado de cada integracion."""
    resultado = []
    for it in INTEGRACIONES:
        faltan = [v for v in it["variables"] if not _puesta(v)]
        resultado.append(
            {
                "nombre": it["nombre"],
                "puesta": not faltan,
                "faltan": faltan,
                "donde": it["donde"],
                "gana": it["gana"],
                "gratis": it["gratis"],
                "esencial": it.get("esencial", False),
            }
        )
    return {
        "integraciones": resultado,
        "puestas": sum(1 for r in resultado if r["puesta"]),
        "total": len(resultado),
        "esenciales_faltan": [
            r["nombre"] for r in resultado if r["esencial"] and not r["puesta"]
        ],
    }


def texto() -> str:
    """El informe, para leerlo en una terminal."""
    r = revisar()
    lineas = ["ESTADO DE LAS INTEGRACIONES DE JARVIS", "=" * 56, ""]
    for it in r["integraciones"]:
        if it["puesta"]:
            marca = "OK  "
        elif it["esencial"]:
            marca = "FALTA (esencial)"
        else:
            marca = "apagada"
        lineas.append(f"[{marca:16}] {it['nombre']}")
        if not it["puesta"]:
            lineas.append(f"                 falta: {', '.join(it['faltan'])}")
            lineas.append(f"                 donde: {it['donde']}")
            lineas.append(f"                 gana:  {it['gana']}")
            if it["gratis"]:
                lineas.append(f"                 donde pedir la clave: {it['gratis']}")
        lineas.append("")
    lineas.append(f"{r['puestas']} de {r['total']} integraciones puestas.")
    if r["esenciales_faltan"]:
        lineas.append("ESENCIAL QUE FALTA: " + ", ".join(r["esenciales_faltan"]))
        lineas.append("Sin eso JARVIS arranca, pero no contesta a nada.")
    else:
        lineas.append("Todo lo esencial esta puesto: JARVIS habla.")
    return "\n".join(lineas)


def main() -> int:
    if "--json" in sys.argv:
        print(json.dumps(revisar(), ensure_ascii=False, indent=2))
    else:
        print(texto())
    return 0


if __name__ == "__main__":
    sys.exit(main())
