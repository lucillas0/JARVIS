"""SSH genérico: de JARVIS a cualquier equipo (también desde Docker).

La Raspberry tiene su módulo propio (integrations/raspberry.py) por
historia; esto es lo general: N equipos configurados en una sola
variable del .env:

    SSH_HOSTS={"casa": {"host": "192.168.1.50", "port": 22, "user": "lucas",
                        "password": "..."},
               "mini": {"host": "mini.lan", "user": "lucas",
                        "key": "/data/ssh/id_mini"}}

Claves fijadas (lo más seguro) en otra variable:

    SSH_HOST_KEYS={"casa": "ssh-ed25519 AAAA..."}

La clave del host se COMPRUEBA, no se acepta: orden de preferencia,
igual que con la Raspberry:

1. Clave fijada para ese alias (SSH_HOST_KEYS) o en SSH_HOSTS.host_key.
2. La que ya esté en el fichero de claves conocidas.
3. Nada: se devuelve el error con la pista de `ssh-keyscan`. Solo si
   el señor pone SSH_ACEPTAR_HOST=1 se acepta una vez y se guarda.

Credenciales SOLO en .env, jamás en logs.
"""

import contextlib
import json
import logging
import os
import re

from errores import silenciado

log = logging.getLogger("integrations.ssh_hosts")

_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def _env(nombre, defecto=""):
    try:
        from config import Config

        return str(getattr(Config, nombre, None) or defecto)
    except Exception:
        return os.environ.get(nombre, defecto)


def _cargar_hosts():
    """(hosts, error). hosts: alias → {host, port, user, password, key, host_key}."""
    raw = (_env("SSH_HOSTS") or "").strip()
    if not raw:
        return {}, (
            "Sin equipos: define SSH_HOSTS en el .env con al menos "
            "un alias, host y usuario. Ejemplo en .env.example."
        )
    try:
        data = json.loads(raw)
    except Exception:
        return {}, "SSH_HOSTS no es un JSON válido."
    if not isinstance(data, dict) or not data:
        return {}, "SSH_HOSTS vacío o con forma rara: alias → {host, user...}."
    hosts = {}
    for alias, h in data.items():
        if not isinstance(alias, str) or not _ALIAS_RE.match(alias):
            return {}, f"Alias '{alias}' no válido (letras, números, - y _)."
        if not isinstance(h, dict):
            return {}, f"El equipo '{alias}' tiene que ser un objeto."
        host = str(h.get("host", "")).strip()
        user = str(h.get("user", "")).strip()
        if not host or not user:
            return {}, f"El equipo '{alias}' necesita host y user."
        try:
            port = int(h.get("port", 22) or 22)
        except Exception:
            return {}, f"El equipo '{alias}' tiene un puerto raro."
        hosts[alias] = {
            "host": host,
            "port": port,
            "user": user,
            "password": str(h.get("password", "") or ""),
            "key": str(h.get("key", "") or "").strip(),
            "host_key": str(h.get("host_key", "") or "").strip(),
        }
    return hosts, ""


def listar_hosts():
    """Aliases configurados, sin secretos."""
    hosts, err = _cargar_hosts()
    if err:
        return {"error": err}
    return {
        "ok": True,
        "hosts": [
            {"alias": a, "host": h["host"], "port": h["port"], "user": h["user"]}
            for a, h in sorted(hosts.items())
        ],
    }


def _fichero_known_hosts():
    propio = (_env("SSH_KNOWN_HOSTS") or "").strip()
    if propio:
        return propio
    return os.path.join(os.path.expanduser("~"), ".ssh", "known_hosts")


def _claves_fijadas():
    try:
        data = json.loads((_env("SSH_HOST_KEYS") or "").strip() or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _pista(host, port):
    return (
        f"La clave de {host}:{port} no está en las conocidas. "
        f"Compruébala con 'ssh-keyscan -p {port} {host}' y fíjala en "
        f"SSH_HOST_KEYS, o acepta una vez con SSH_ACEPTAR_HOST=1."
    )


def _conectar(alias):
    """Cliente paramiko conectado con la clave comprobada, o (None, error)."""
    hosts, err = _cargar_hosts()
    if err:
        return None, err
    if alias not in hosts:
        return None, (
            f"No conozco '{alias}'. Configurados: "
            f"{', '.join(sorted(hosts)) or 'ninguno'}."
        )
    c = hosts[alias]
    if not c["password"] and not c["key"]:
        return None, (f"El equipo '{alias}' no tiene ni password ni key en SSH_HOSTS.")
    if c["key"] and not os.path.isfile(c["key"]):
        return None, (
            f"La clave '{c['key']}' no existe dentro del servidor "
            f"(súbela a /data/ssh/)."
        )
    try:
        import paramiko
    except Exception:
        return None, "Sin paramiko aquí: en Docker viene instalado."
    cliente = paramiko.SSHClient()
    try:
        fijada = c["host_key"] or str(_claves_fijadas().get(alias, "")).strip()
        if fijada:
            # La clave se conoce de antemano: no hay nada que aceptar.
            import base64 as _b64

            from paramiko import HostKeys as _HostKeys

            hk = _HostKeys()
            partes = fijada.split()
            if len(partes) < 2 or not partes[0].startswith("ssh-"):
                return None, (
                    f"La clave fijada de '{alias}' no se entiende "
                    f"(formato: 'ssh-ed25519 AAAA...')."
                )
            tipo, valor = partes[0], partes[1]
            clave = None
            for clase in ("Ed25519Key", "RSAKey", "ECDSAKey"):
                # Se prueban los tipos por turno: fallar es lo esperado
                # (la clave es de un solo tipo), no un error que registrar.
                with contextlib.suppress(Exception):
                    mod = __import__("paramiko", fromlist=[clase])
                    clave = getattr(mod, clase)(data=_b64.b64decode(valor))
                    break
            if clave is None:
                return None, f"La clave fijada de '{alias}' no se entiende."
            hk.add(c["host"], tipo, clave)
            cliente.get_host_keys().update(hk)
            cliente.set_missing_host_key_policy(paramiko.RejectPolicy())
        else:
            kh = _fichero_known_hosts()
            if os.path.isfile(kh):
                try:
                    cliente.load_host_keys(kh)
                except Exception as _exc:
                    silenciado(_exc, "integrations/ssh_hosts.py.known_hosts")
            cliente.set_missing_host_key_policy(paramiko.RejectPolicy())
            conecta = {
                "hostname": c["host"],
                "port": c["port"],
                "username": c["user"],
                "timeout": 20,
                "banner_timeout": 20,
                "auth_timeout": 20,
            }
        if c["key"]:
            conecta["key_filename"] = c["key"]
        if c["password"]:
            conecta["password"] = c["password"]
        try:
            cliente.connect(**conecta)
            return cliente, ""
        except paramiko.ssh_exception.BadHostKeyException:
            return None, (
                f"¡OJO! La clave de '{alias}' NO coincide con la "
                f"guardada: no conecto. Si cambió a propósito, "
                f"actualízala en SSH_HOST_KEYS."
            )
        except paramiko.ssh_exception.SSHException as e:
            if (
                "known_hosts" not in str(e).lower()
                and "not found" not in str(e).lower()
            ):
                raise
            if (_env("SSH_ACEPTAR_HOST") or "").strip().lower() not in (
                "1",
                "true",
                "si",
                "sí",
                "yes",
                "on",
            ):
                return None, _pista(c["host"], c["port"])
            cliente.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            cliente.connect(**conecta)
            try:
                cliente.save_host_keys(_fichero_known_hosts())
            except Exception as _exc:
                silenciado(_exc, "integrations/ssh_hosts.py.known_hosts")
            log.warning("SSH: aceptada una vez la clave de '%s'.", alias)
            return cliente, ""
    except Exception as e:
        with contextlib.suppress(Exception):
            cliente.close()
        return None, f"No pude conectar con '{alias}': {e}"


def ejecutar(alias, comando, timeout=60):
    comando = (comando or "").strip()
    if not comando:
        return {"error": "Sin comando que ejecutar."}
    try:
        timeout = max(5, min(600, int(timeout or 60)))
    except Exception:
        timeout = 60
    cliente, err = _conectar(alias)
    if err:
        return {"error": err}
    try:
        _, out, errf = cliente.exec_command(comando, timeout=timeout)
        salida = out.read(100 * 1024).decode("utf-8", "replace")
        error = errf.read(20 * 1024).decode("utf-8", "replace")
        return {
            "ok": True,
            "alias": alias,
            "codigo": out.channel.recv_exit_status(),
            "salida": salida,
            "error": error,
        }
    except Exception as e:
        return {"error": f"Falló en '{alias}': {e}"}
    finally:
        with contextlib.suppress(Exception):
            cliente.close()


def leer(alias, ruta, max_kb=200):
    ruta = (ruta or "").strip()
    if not ruta:
        return {"error": "Sin ruta que leer."}
    cliente, err = _conectar(alias)
    if err:
        return {"error": err}
    try:
        sftp = cliente.open_sftp()
        try:
            with sftp.open(ruta, "rb") as f:
                data = f.read(max(1, min(2048, int(max_kb or 200))) * 1024)
        finally:
            with contextlib.suppress(Exception):
                sftp.close()
        return {
            "ok": True,
            "alias": alias,
            "ruta": ruta,
            "contenido": data.decode("utf-8", "replace"),
        }
    except Exception as e:
        return {"error": f"No pude leer {ruta} en '{alias}': {e}"}
    finally:
        with contextlib.suppress(Exception):
            cliente.close()


def escribir(alias, ruta, contenido):
    ruta = (ruta or "").strip()
    if not ruta:
        return {"error": "Sin ruta donde escribir."}
    import posixpath

    cliente, err = _conectar(alias)
    if err:
        return {"error": err}
    try:
        d = posixpath.dirname(ruta)
        if d:
            import shlex

            cliente.exec_command(f"mkdir -p {shlex.quote(d)}", timeout=20)
        sftp = cliente.open_sftp()
        try:
            with sftp.open(ruta, "wb") as f:
                f.write((contenido or "").encode("utf-8"))
        finally:
            with contextlib.suppress(Exception):
                sftp.close()
        return {
            "ok": True,
            "alias": alias,
            "ruta": ruta,
            "bytes": len((contenido or "").encode("utf-8")),
        }
    except Exception as e:
        return {"error": f"No pude escribir {ruta} en '{alias}': {e}"}
    finally:
        with contextlib.suppress(Exception):
            cliente.close()


def subir(alias, local, remoto):
    if not local or not os.path.isfile(local):
        return {"error": f"No existe ese fichero aquí: {local}"}
    if not (remoto or "").strip():
        return {"error": "Sin ruta de destino en el equipo."}
    import posixpath

    cliente, err = _conectar(alias)
    if err:
        return {"error": err}
    try:
        d = posixpath.dirname(remoto)
        if d:
            import shlex

            cliente.exec_command(f"mkdir -p {shlex.quote(d)}", timeout=20)
        sftp = cliente.open_sftp()
        try:
            sftp.put(local, remoto)
        finally:
            with contextlib.suppress(Exception):
                sftp.close()
        return {
            "ok": True,
            "alias": alias,
            "remoto": remoto,
            "bytes": os.path.getsize(local),
        }
    except Exception as e:
        return {"error": f"No pude subir a '{alias}': {e}"}
    finally:
        with contextlib.suppress(Exception):
            cliente.close()


def descargar(alias, remoto, destino=""):
    remoto = (remoto or "").strip()
    if not remoto:
        return {"error": "Sin ruta que descargar del equipo."}
    try:
        base_datos = _env("JARVIS_DATA_DIR") or os.environ.get("JARVIS_DATA_DIR", "")
    except Exception:
        base_datos = ""
    if not base_datos:
        import tempfile

        base_datos = tempfile.gettempdir()
    carpeta = os.path.join(base_datos, "descargas-ssh")
    try:
        os.makedirs(carpeta, exist_ok=True)
    except Exception as e:
        return {"error": f"No puedo crear {carpeta}: {e}"}
    if destino:
        local = destino if os.path.isabs(destino) else os.path.join(carpeta, destino)
    else:
        import posixpath

        local = os.path.join(carpeta, f"{alias}_{posixpath.basename(remoto)}")
    cliente, err = _conectar(alias)
    if err:
        return {"error": err}
    try:
        sftp = cliente.open_sftp()
        try:
            sftp.get(remoto, local)
        finally:
            with contextlib.suppress(Exception):
                sftp.close()
        return {
            "ok": True,
            "alias": alias,
            "ruta": local,
            "bytes": os.path.getsize(local),
        }
    except Exception as e:
        return {"error": f"No pude descargar {remoto} de '{alias}': {e}"}
    finally:
        with contextlib.suppress(Exception):
            cliente.close()
