"""Herramientas SSH genéricas para el LLM: JARVIS entra a cualquier equipo.

Los nombres ssh_exec / ssh_upload / ssh_download son los que el muro de
confirmaciones ya espera: existen para esto. Todo lo que ejecuta, sube,
baja o escribe pide permiso; leer y listar, no (igual que en la Raspberry).
"""

import logging

log = logging.getLogger("tools.ssh")


def _ssh():
    from integrations import ssh_hosts as _s

    return _s


def ssh_hosts_handler(params: dict) -> dict:
    return _ssh().listar_hosts()


def ssh_exec_handler(params: dict) -> dict:
    alias = (params.get("host") or "").strip()
    if not alias:
        raise RuntimeError("Pasa el equipo (host): el alias de SSH_HOSTS.")
    return _ssh().ejecutar(
        alias, params.get("command", ""), timeout=params.get("timeout", 60)
    )


def ssh_read_handler(params: dict) -> dict:
    alias = (params.get("host") or "").strip()
    ruta = (params.get("path") or "").strip()
    if not alias or not ruta:
        raise RuntimeError("Pasan el equipo y la ruta.")
    return _ssh().leer(alias, ruta)


def ssh_write_handler(params: dict) -> dict:
    alias = (params.get("host") or "").strip()
    ruta = (params.get("path") or "").strip()
    if not alias or not ruta:
        raise RuntimeError("Pasan el equipo y la ruta.")
    return _ssh().escribir(alias, ruta, params.get("content", ""))


def ssh_upload_handler(params: dict) -> dict:
    alias = (params.get("host") or "").strip()
    local = (params.get("local_path") or "").strip()
    remoto = (params.get("remote_path") or "").strip()
    if not alias or not local or not remoto:
        raise RuntimeError("Pasan el equipo, el fichero local y el destino.")
    return _ssh().subir(alias, local, remoto)


def ssh_download_handler(params: dict) -> dict:
    alias = (params.get("host") or "").strip()
    remoto = (params.get("remote_path") or "").strip()
    if not alias or not remoto:
        raise RuntimeError("Pasan el equipo y la ruta a descargar.")
    return _ssh().descargar(alias, remoto, params.get("destino", ""))


SSH_TOOLS = [
    {
        "name": "ssh_hosts",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {},
        "description": "Lista los equipos configurados en SSH_HOSTS a los que JARVIS puede entrar por SSH.",
        "label": "Mirando equipos",
        "handler": ssh_hosts_handler,
    },
    {
        "name": "ssh_exec",
        "risk_level": "medium",
        "requires_confirmation": True,
        "parameters": {
            "host": "str alias del equipo en SSH_HOSTS",
            "command": "str comando a ejecutar",
            "timeout": "int opcional 5-600",
        },
        "description": "Ejecuta un comando por SSH en uno de los equipos configurados en SSH_HOSTS.",
        "label": "Ejecutando por SSH",
        "handler": ssh_exec_handler,
    },
    {
        "name": "ssh_read",
        "risk_level": "low",
        "requires_confirmation": False,
        "parameters": {
            "host": "str alias del equipo",
            "path": "str ruta absoluta en el equipo",
        },
        "description": "Lee un fichero de uno de los equipos configurados en SSH_HOSTS.",
        "label": "Leyendo por SSH",
        "handler": ssh_read_handler,
    },
    {
        "name": "ssh_write",
        "risk_level": "medium",
        "requires_confirmation": True,
        "parameters": {
            "host": "str alias del equipo",
            "path": "str",
            "content": "str contenido",
        },
        "description": "Escribe (o sobrescribe) un fichero en uno de los equipos configurados en SSH_HOSTS.",
        "label": "Escribiendo por SSH",
        "handler": ssh_write_handler,
    },
    {
        "name": "ssh_upload",
        "risk_level": "medium",
        "requires_confirmation": True,
        "parameters": {
            "host": "str alias del equipo",
            "local_path": "str ruta en el servidor",
            "remote_path": "str destino en el equipo",
        },
        "description": "Sube un fichero del servidor a uno de los equipos configurados en SSH_HOSTS.",
        "label": "Subiendo por SSH",
        "handler": ssh_upload_handler,
    },
    {
        "name": "ssh_download",
        "risk_level": "medium",
        "requires_confirmation": True,
        "parameters": {
            "host": "str alias del equipo",
            "remote_path": "str ruta en el equipo",
            "destino": "str opcional: nombre local",
        },
        "description": "Descarga un fichero de uno de los equipos configurados en SSH_HOSTS al servidor.",
        "label": "Descargando por SSH",
        "handler": ssh_download_handler,
    },
]
