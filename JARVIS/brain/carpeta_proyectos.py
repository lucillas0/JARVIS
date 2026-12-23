"""La carpeta donde trabaja el agente: FUERA del arbol de JARVIS.

EL PROBLEMA
-----------
El agente de codigo (OpenCode) trabaja en una carpeta de proyectos. Esa
carpeta salia de `DATA_DIR/proyectos`.

Y en el escritorio, `DATA_DIR` es `JARVIS/brain/db`: esta DENTRO del
repositorio. O sea que el agente escribia dentro del arbol de JARVIS.

Medido hoy, en las pruebas:
    JARVIS/brain/db/proyectos/anadas-autenticacion-google-al
    jarvis-wordpress-design/        (en la raiz del repo)
    office-plugins/                 (en la raiz del repo)
    JARVISbraintoolsgithub_tools.py (0 bytes: el agente quiso escribir
                                     JARVIS/brain/tools/github_tools.py y
                                     se comio las barras de la ruta)

Lo ultimo es lo que mas da miedo: el agente a punto de machacar un
fichero de codigo de JARVIS. Y lo que hay en la raiz del repositorio
ensucia el repo y se puede commitear sin querer.

LO QUE SE HACE
---------------
Una carpeta de proyectos que nunca esta dentro del codigo de JARVIS:

  - si `DATA_DIR` esta fuera del repositorio (Docker, NAS): se usa
    `DATA_DIR/proyectos`, como antes.
  - si `DATA_DIR` esta dentro (escritorio): se usa una carpeta de
    usuario, `%LOCALAPPDATA%\\JARVIS\\proyectos` en Windows y
    `~/.local/share/jarvis/proyectos` en Linux.

Y el orquestador y las herramientas usan ESA, no `DATA_DIR/proyectos`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

from config import DATA_DIR, ROOT_DIR


def _dentro_de(una: Path, otra: Path) -> bool:
    try:
        return os.path.commonpath([str(una), str(otra)]) == str(otra)
    except (ValueError, OSError):
        return False


def _carpeta_de_usuario() -> Path:
    """La carpeta de JARVIS del usuario, fuera del codigo."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return Path(base) / "JARVIS" / "proyectos"
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share"
    )
    return Path(base) / "jarvis" / "proyectos"


def carpeta_de_proyectos() -> Path:
    """Donde trabaja el agente. Nunca dentro del codigo de JARVIS."""
    raiz_repo = Path(ROOT_DIR).resolve()
    data = Path(DATA_DIR).resolve()
    # Si DATA_DIR esta fuera del repositorio, se usa el de siempre.
    try:
        fuera = not _dentro_de(data, raiz_repo)
    except Exception:
        fuera = False
    if fuera:
        destino = data / "proyectos"
    else:
        # Esta dentro del repo: se va a la carpeta del usuario.
        destino = _carpeta_de_usuario()
    try:
        destino.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return destino


if __name__ == "__main__":
    print("DATA_DIR:      ", DATA_DIR)
    print("ROOT_DIR:      ", ROOT_DIR)
    print("proyectos:     ", carpeta_de_proyectos())
    dentro = _dentro_de(carpeta_de_proyectos().resolve(), Path(ROOT_DIR).resolve())
    print("dentro del repo:", dentro)
