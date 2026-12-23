"""El entorno que se le da a OpenCode: el justo y nada mas.

POR QUE
-------
El agente de codigo recibia `dict(os.environ)`, o sea TODAS las claves de la
casa: `GROQ_API_KEY`, `GEMINI_API_KEY`, `SPOTIFY_CLIENT_SECRET`,
`DSM_NAS_PASSWORD`, `HA_TOKEN`... El agente puede leerlas con una sola
llamada a `env` y subirlas a un README, a un fichero o a una peticion HTTP.

QUE HAY AHORA
--------------
El entorno minimo: PATH, HOME, TMP, LANG, LC_ALL, TZ y las variables
`OPENCODE_*`. Las claves de otros proveedores SOLO se pasan si el senor las
pone a proposito:

  · en un fichero `opencode.env` al lado del token de sesion, o
  · con `OPENCODE_KEYS=1` en el entorno.

El Zen necesita OPENCODE_API_KEY para ejecutar tareas de programación; sin
esa clave, JARVIS falla con el motivo en vez de abrir una sesión que nunca
responde.
"""

from __future__ import annotations

import os

# Para registrar los fallos que se tragan a proposito.

# Lo que se pasa siempre.
BASE = (
    "PATH",
    "HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "TZ",
    "TERM",
    "SHELL",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "HOMEDRIVE",
    "HOMEPATH",
    "WINDIR",
)


def _fichero_de_claves() -> str:
    """Donde puede el senor poner, a proposito, las claves del agente."""
    candidatos = []
    if os.environ.get("OPENCODE_KEYS_FILE"):
        candidatos.append(os.environ["OPENCODE_KEYS_FILE"])
    try:
        from config import DATA_DIR

        candidatos.append(os.path.join(str(DATA_DIR), "opencode.env"))
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "entorno_opencode.py.modulo")
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidatos.append(os.path.join(appdata, "JARVIS", "opencode.env"))
    candidatos.append("/data/opencode.env")
    return next((ruta for ruta in candidatos if os.path.isfile(ruta)), "")


def entorno_minimo(extra: dict | None = None) -> dict:
    """El entorno para OpenCode: lo justo, y las claves solo si se piden."""
    env = {k: v for k, v in os.environ.items() if k in BASE}
    # Las variables propias de OpenCode se pasan siempre: son su configuracion.
    for k, v in os.environ.items():
        if k.startswith("OPENCODE_") and k not in ("OPENCODE_KEYS",):
            env[k] = v
    # Las claves de otros proveedores, solo si el senor lo ha pedido.
    quiere = (os.environ.get("OPENCODE_KEYS", "") or "").strip().lower() not in (
        "",
        "0",
        "no",
        "false",
    )
    if quiere:
        env.update(
            {
                k: v
                for k, v in os.environ.items()
                if k.endswith(("_API_KEY", "_SECRET", "_TOKEN"))
            }
        )
    # Un fichero dedicado autoriza sus propias claves sin heredar la sesión entera.
    ruta = _fichero_de_claves()
    if ruta:
        try:
            with open(ruta, encoding="utf-8") as f:
                for linea in f:
                    linea = linea.strip()
                    if not linea or linea.startswith("#") or "=" not in linea:
                        continue
                    k, _, v = linea.partition("=")
                    env[k.strip()] = v.strip()
        except OSError:
            pass
    env.setdefault("HOME", os.path.expanduser("~"))
    for k, v in (extra or {}).items():
        env[k] = v
    return env
