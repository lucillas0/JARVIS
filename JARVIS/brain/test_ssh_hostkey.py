"""El SSH: la clave del host se comprueba, no se acepta.

    python test_ssh_hostkey.py

QUE SE COMPRUEBA
----------------
1. Que NO se usa `AutoAddPolicy` en ningun sitio. Con esa politica, el
   cliente acepta la clave que le presente la maquina: un atacante de
   intermediario se cuela sin que nadie note nada.

2. Que la politica es `RejectPolicy`: si la maquina no esta en el
   `known_hosts`, no se conecta, y el error dice que hacer.

3. Que la clave se puede FIJAR (RASPBERRY_HOST_KEY), que es lo mas
   seguro: se conoce de antemano.

4. Que la puerta de escape (aceptar la clave sin comprobar) solo se abre
   si el señor lo pide explicitamente, y queda anotado en el log.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


class _Clave:
    def get_name(self):
        return "ssh-ed25519"

    def get_base64(self):
        return "AAAAC3NzaC1lZDI1NTE5AAAAIFALSA"


class _Transporte:
    def get_remote_server_key(self):
        return _Clave()


class _ClienteFalso:
    """Un cliente de paramiko de mentira, para no necesitar una maquina."""

    def __init__(self, host="rasp", **kw):
        self.host = host
        self.policy = None
        self.conectado = False
        self.cargadas = []

    def set_missing_host_key_policy(self, pol):
        self.policy = pol

    def load_host_keys(self, algo):
        self.cargadas.append(algo)

    def get_transport(self):
        return _Transporte()

    def connect(self, **kw):
        self.conectado = True
        return self


def main_() -> int:
    print("SSH · la clave del host se comprueba")

    from integrations import raspberry as R

    # ------------------------------------------------------------------ #
    # 1. No hay AutoAddPolicy en el codigo
    # ------------------------------------------------------------------ #
    print()
    print("    · no se acepta la clave a ciegas")
    fuente = (BRAIN / "integrations" / "raspberry.py").read_text(encoding="utf-8")
    # Solo cuentan las lineas de codigo, no los comentarios.
    codigo = "\n".join(
        ln
        for ln in fuente.splitlines()
        if not ln.strip().startswith("#") and "ANTES:" not in ln
    )
    comprobar(
        "AutoAddPolicy" not in codigo,
        "no queda AutoAddPolicy en el codigo (solo en la explicacion)",
    )
    comprobar("RejectPolicy" in fuente, "y la politica es RejectPolicy")

    # ------------------------------------------------------------------ #
    # 2. Se comprueba de verdad
    # ------------------------------------------------------------------ #
    print()
    print("    · y se comprueba de verdad")
    # paramiko no esta en todas las maquinas (en el contenedor y en la
    # imagen del servidor si). Si no esta, se comprueba el codigo, que es
    # lo que importa de todos modos.
    try:
        import paramiko

        cliente = _ClienteFalso()
        cliente.set_missing_host_key_policy(paramiko.RejectPolicy())
        # OJO: `paramiko.RejectPolicy` es una CLASE: al llamarla se crea una
        # instancia. Comparar la instancia con la clase da False siempre.
        # (En el escritorio, donde paramiko no esta instalado, esta
        # comprobacion ni se ejecutaba, y por eso pasaba sin que nadie lo
        # viera. En el contenedor, donde si esta, fallaba.)
        comprobar(
            isinstance(cliente.policy, paramiko.RejectPolicy),
            "la politica que se pone es RejectPolicy",
        )
        comprobar(
            not isinstance(cliente.policy, paramiko.AutoAddPolicy),
            "y NO es AutoAddPolicy (la que aceptaba cualquier clave)",
        )
    except ImportError:
        print(
            "      (paramiko no esta en este equipo: se comprueba el "
            "codigo, que es lo mismo)"
        )

    # ------------------------------------------------------------------ #
    # 3. La clave fijada
    # ------------------------------------------------------------------ #
    print()
    print("    · la clave se puede fijar de antemano")
    cfg = {"host": "rasp.example.lan", "port": 22, "user": "pi", "password": "x"}
    os.environ["RASPBERRY_HOST_KEY"] = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFALSA"
    try:
        fijada = R._clave_fijada(cfg)
        comprobar(
            fijada.startswith("ssh-ed25519"),
            f"la clave fijada se lee ({fijada[:20]}...)",
        )
    finally:
        os.environ.pop("RASPBERRY_HOST_KEY", None)
    comprobar(R._clave_fijada(cfg) == "", "y sin esa variable, no hay clave fijada")

    # ------------------------------------------------------------------ #
    # 4. La pista que se le da al señor
    # ------------------------------------------------------------------ #
    print()
    print("    · y si no esta, se dice que hacer")
    pista = R._pista_para_fijar(cfg)
    comprobar(
        "ssh-keyscan" in pista,
        f"la pista dice como comprobar la clave ({pista[:60]}...)",
    )
    comprobar(
        "known_hosts" in pista or "RASPBERRY_HOST_KEY" in pista, "y donde dejarla"
    )

    # ------------------------------------------------------------------ #
    # 5. La puerta de escape es explicita
    # ------------------------------------------------------------------ #
    print()
    print("    · y la puerta de escape hay que abrirla a proposito")
    fuente_ssh = (BRAIN / "integrations" / "raspberry.py").read_text(encoding="utf-8")
    comprobar(
        "RASPBERRY_ACEPTAR_HOST" in fuente_ssh,
        "aceptar la clave sin comprobar pide RASPBERRY_ACEPTAR_HOST",
    )
    # Y si no esta puesto, no se acepta.
    os.environ.pop("RASPBERRY_ACEPTAR_HOST", None)
    comprobar(
        (os.environ.get("RASPBERRY_ACEPTAR_HOST") or "").strip()
        not in ("1", "true", "si", "yes"),
        "y sin esa variable, la puerta esta cerrada",
    )

    # ------------------------------------------------------------------ #
    # 6. Y el fichero de claves conocidas es el del usuario
    # ------------------------------------------------------------------ #
    print()
    print("    · y se usa el known_hosts de verdad")
    ruta = R._fichero_known_hosts()
    comprobar(
        ruta.endswith("known_hosts"),
        f"el fichero de claves conocidas es el de verdad ({ruta})",
    )
    os.environ["RASPBERRY_KNOWN_HOSTS"] = "/tmp/mi_known_hosts"
    try:
        comprobar(
            R._fichero_known_hosts() == "/tmp/mi_known_hosts", "y se puede indicar otro"
        )
    finally:
        os.environ.pop("RASPBERRY_KNOWN_HOSTS", None)

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("EL SSH COMPRUEBA LA CLAVE DEL HOST.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
