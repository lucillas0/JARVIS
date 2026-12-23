"""El estado que comparten el servidor y el cerebro de la conversacion.

QUE HAY AQUI
------------
Dos cosas, y solo dos, que se modifican mientras JARVIS habla:

  - `_ultimo_texto`: el ultimo mensaje del senor. Lo usa el reloj del
    modelo para saber cuanto puede tardar.
  - `_profile_cache`: la cache del perfil (el nombre del senor, sus
    preferencias). Se renueva cada cierto tiempo.

POR QUE ESTAN AQUI Y NO EN MAIN.PY
-----------------------------------
Porque los modificaba `main.py` y los leia `chat.py`, y cada uno tenia su
propia copia. O sea: dos verdades y la posibilidad de que no coincidieran.

Ahora estan en un solo sitio. `main.py` los importa, asi que el resto del
codigo no cambia ni una linea.
"""

from __future__ import annotations

_profile_cache = {"t": 0.0, "v": ""}

_ultimo_texto = [""]
