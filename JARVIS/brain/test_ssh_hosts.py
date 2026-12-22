"""SSH genérico sin red: config, validación y errores con paramiko simulado.

python test_ssh_hosts.py
"""

import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

fallos = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


if __name__ == "__main__":
    print("SSH GENERICO · sin red no se rompe")
    import config as _cfg

    _cfg.Config.SSH_HOSTS = ""
    _cfg.Config.SSH_HOST_KEYS = "{}"
    _cfg.Config.SSH_KNOWN_HOSTS = ""
    _cfg.Config.SSH_ACEPTAR_HOST = False

    from integrations import ssh_hosts as s

    r = s.listar_hosts()
    comprobar(
        "error" in r and "SSH_HOSTS" in r["error"],
        "sin equipos: error claro, no excepción",
    )

    _cfg.Config.SSH_HOSTS = "{roto"
    comprobar("JSON" in s.listar_hosts()["error"], "JSON roto se dice")

    _cfg.Config.SSH_HOSTS = '{"mal alias": {"host": "h", "user": "u"}}'
    comprobar("Alias" in s.listar_hosts()["error"], "alias raro se rechaza")

    _cfg.Config.SSH_HOSTS = '{"srv": {"host": "hola.invalid", "user": "u"}}'
    r = s.ejecutar("srv", "uptime")
    comprobar("error" in r, "sin credenciales no conecta")

    _cfg.Config.SSH_HOSTS = (
        '{"srv": {"host": "hola.invalid", "user": "u", "password": "x"}}'
    )
    r = s.ejecutar("otro", "uptime")
    comprobar("No conozco" in r["error"], "alias desconocido se dice")

    # --- paramiko simulado ---
    import types

    fake = types.ModuleType("paramiko")
    exc = types.ModuleType("paramiko.ssh_exception")

    class BadHostKeyException(Exception):
        pass

    class SSHException(Exception):
        pass

    exc.BadHostKeyException = BadHostKeyException
    exc.SSHException = SSHException
    fake.ssh_exception = exc

    class _Reject:
        pass

    class _Auto:
        pass

    fake.RejectPolicy = _Reject
    fake.AutoAddPolicy = _Auto

    class _Client:
        ultimo = None

        def __init__(self):
            _Client.ultimo = self
            self.politica = None

        def get_host_keys(self):
            return {}

        def set_missing_host_key_policy(self, p):
            self.politica = p

        def load_host_keys(self, p):
            raise FileNotFoundError(p)

        def save_host_keys(self, p):
            pass

        def connect(self, **kw):
            raise SSHException("Server 'h' not found in known_hosts")

        def close(self):
            pass

    fake.SSHClient = _Client

    class _HostKeys(dict):
        pass

    fake.HostKeys = _HostKeys
    sys.modules["paramiko"] = fake
    sys.modules["paramiko.ssh_exception"] = exc

    _cfg.Config.SSH_ACEPTAR_HOST = False
    r = s.ejecutar("srv", "uptime")
    comprobar(
        "error" in r and "ssh-keyscan" in r["error"],
        "clave desconocida: pista de ssh-keyscan, no auto-acepta",
    )

    _cfg.Config.SSH_HOST_KEYS = '{"srv": "esto-no-es-una-clave"}'
    r = s.ejecutar("srv", "uptime")
    comprobar(
        "error" in r and "no se entiende" in r["error"],
        "clave fijada malformada se rechaza",
    )
    _cfg.Config.SSH_HOST_KEYS = "{}"

    r = s.leer("srv", "")
    comprobar("error" in r and "ruta" in r["error"].lower(), "leer sin ruta se rechaza")
    r = s.descargar("srv", "")
    comprobar("error" in r, "descargar sin ruta se rechaza")

    del sys.modules["paramiko"]
    del sys.modules["paramiko.ssh_exception"]

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS")
        sys.exit(1)
    print("SSH GENERICO SIN RED: TODO CUADRA.")
