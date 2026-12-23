"""Filtro de URLs: que JARVIS no sirva de puente a la red interna.

POR QUE
-------
`web_fetch` y `download_file` aceptaban CUALQUIER URL. Eso allowia:

    http://169.254.169.254/latest/meta-data/   <- credenciales de la nube
    http://127.0.0.1:8000/api/config/exportar-claves
    http://192.168.1.1/                        <- la red de casa

Y lo que descargaba volvia al modelo, o se dejaba en disco. Es SSRF de
manual: el LLM puede pedirlo y el contenido llega al prompt.

QUE HACE
--------
Se comprueba el esquema (solo http/https) y se resuelve el host. Se bloquea
si cae en:

  · loopback (127.0.0.0/8, ::1)
  · privada (10/8, 172.16/12, 192.168/16)
  · enlace local y sin ruta (169.254/16) <- ahi viven los metadatos
  · reservada, multicast, sin direccion
  · la IPv6 que corresponde a un IPv4 mapeado (::ffff:127.0.0.1)

Se puede desactivar con JARVIS_PERMITIR_URLS_PRIVADAS=1, para quien sepa
exactamente lo que esta haciendo (una red de pruebas, por ejemplo).
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

# Estos hosts estan permitidos siempre, porque son los que se usan de verdad.
PERMITIR_SIEMPRE = ("localhost",)


def _permitir_privadas() -> bool:
    return (os.environ.get("JARVIS_PERMITIR_URLS_PRIVADAS", "") or "").strip() not in (
        "",
        "0",
        "no",
        "false",
    )


def url_permitida(url: str) -> tuple:
    """(ok, motivo)."""
    if not url or not url.strip():
        return False, "URL vacia"
    partes = urlsplit(url.strip())
    esquema = (partes.scheme or "").lower()
    if esquema not in ("http", "https"):
        return False, f"esquema no permitido: {esquema or '(ninguno)'}"
    host = (partes.hostname or "").strip()
    if not host:
        return False, "la URL no tiene host"
    if _permitir_privadas():
        return True, ""
    if host.lower() in PERMITIR_SIEMPRE:
        return False, "host local"
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as exc:
        return False, f"no se pudo resolver el host: {exc}"
    for info in infos:
        ip_txt = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_txt)
        except ValueError:
            continue
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if (
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return False, f"la IP {ip_txt} es interna"
    return True, ""


def exigir_url_permitida(url: str) -> str:
    """Devuelve la URL si vale; si no, lanza ValueError con el motivo."""
    ok, motivo = url_permitida(url)
    if not ok:
        raise ValueError(f"No puedo ir a esa URL: {motivo}")
    return url
