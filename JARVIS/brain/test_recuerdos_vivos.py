"""Los recuerdos estructurados: que se guarden DE VERDAD.

    python test_recuerdos_vivos.py

POR QUE ESTE TEST
-----------------
La auditoria dijo que el panel de "Recuerdos" estaba "medio vacio" y que
las dos bases de datos tenian CERO recuerdos estructurados. Se_BUSCABA el
motivo, y era este:

    main.py:  if not _rec.merece_recordarse(texto):

`merece_recordarse` NO EXISTE en `memory/recuerdos.py`: es un metodo de
`memory/manager.py`. El `AttributeError` lo tragaba un `except Exception`
que solo escribia en el log de depuracion. O sea: la conexion estaba
"hecha" en el papel y rota en la realidad, y ningun test lo habia visto
porque todos probaban la libreria por separado.

QUE SE COMPRUEBA
----------------
1. Que la funcion que decide existe de verdad (y donde debe estar).
2. Que un mensaje que merece la pena SE GUARDA en la base de datos.
3. Que un saludo o una pregunta NO se guardan.
4. Que un secreto NO se guarda.
5. Que lo de un momento concreto NO se guarda.
6. Que lo que se guarda se puede recuperar y listar.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def main_() -> int:
    print("RECUERDOS VIVOS · lo que dice el señor se guarda de verdad")

    datos = tempfile.mkdtemp(prefix="jarvis-recuerdos-")
    os.environ["JARVIS_DATA_DIR"] = datos

    # ------------------------------------------------------------------ #
    # 1. La funcion que decide, donde debe estar
    # ------------------------------------------------------------------ #
    print()
    print("    · la funcion que decide existe")
    from memory import recuerdos as rec
    from memory.manager import manager as _manager

    comprobar(
        not hasattr(rec, "merece_recordarse"),
        "`recuerdos.py` NO tiene `merece_recordarse` (y no la usa)",
    )
    comprobar(
        hasattr(_manager(), "merece_recordarse"),
        "la que decide esta en `memory.manager`",
    )

    # Y que main.py llame a la que existe.
    codigo = (BRAIN / "main.py").read_text(encoding="utf-8")
    codigo_sin_comentarios = "\n".join(
        ln for ln in codigo.splitlines() if not ln.strip().startswith("#")
    )
    comprobar(
        "_rec.merece_recordarse" not in codigo_sin_comentarios,
        "`main.py` ya no llama a la funcion que no existe (en codigo)",
    )
    comprobar(
        "manager().merece_recordarse" in codigo_sin_comentarios,
        "y llama a la que si existe, en codigo",
    )
    comprobar("merece_recordarse(texto)" in codigo, "y llama a la que si existe")

    # ------------------------------------------------------------------ #
    # 2. Lo que merece la pena, se guarda
    # ------------------------------------------------------------------ #
    print()
    print("    · lo que merece la pena se guarda")
    frases = [
        "Me llamo Lucas y vivo en Zaragoza, trabajo en el hospital de la Paz",
        "Prefiero que los informes se guarden en el directorio de Documentos",
    ]
    for frase in frases:
        ok, motivo = _manager().merece_recordarse(frase)
        comprobar(ok, f"decide que si: '{frase[:52]}...' ({motivo})")

    # Lo que NO debe guardarse
    print()
    print("    · lo que no merece la pena, no se guarda")
    ophres = [
        "hola",
        "gracias",
        "¿qué hora es?",
        "ok",
        "Mi clave de la API es sk-abc1234567890",
        "La contrasena del router es la de siempre, cambiala en verano",
    ]
    for frase in ophres:
        ok, motivo = _manager().merece_recordarse(frase)
        comprobar(not ok, f"decide que no: '{frase[:44]}' ({motivo})")

    # ------------------------------------------------------------------ #
    # 3. Y de verdad se escribe en la base de datos
    # ------------------------------------------------------------------ #
    print()
    print("    · y se escribe en la base de datos")
    antes = len(rec.listar(limite=200))
    guardados = 0
    for frase in frases[:2]:
        res = rec.recordar(frase, origen="conversacion")
        if res.get("ok"):
            guardados += 1
    despues = len(rec.listar(limite=200))
    comprobar(
        despues == antes + guardados,
        f"la tabla de recuerdos crece ({antes} -> {despues})",
    )
    comprobar(guardados == 2, f"se guardaron {guardados} de 2")

    # Un transitorio no se guarda, aunque venga de la conversacion
    antes2 = len(rec.listar(limite=200))
    rec.recordar("Hoy estoy con Ana en la oficina", origen="conversacion")
    comprobar(
        len(rec.listar(limite=200)) == antes2, "lo de un momento concreto no se guarda"
    )

    # ------------------------------------------------------------------ #
    # 4. Se pueden recuperar y listar
    # ------------------------------------------------------------------ #
    print()
    print("    · se pueden recuperar y listar")
    lista = rec.listar(limite=50)
    comprobar(len(lista) >= 2, f"se listan ({len(lista)})")
    encontrados = rec.recuperar("Zaragoza", topes=5)
    comprobar(
        len(encontrados) >= 1, f"y se recuperan por lo que se dijo ({len(encontrados)})"
    )

    # ------------------------------------------------------------------ #
    # 4bis. Y de verdad: una conversacion guarda el recuerdo
    # ------------------------------------------------------------------ #
    print()
    print("    · y una conversacion de verdad guarda el recuerdo")
    # Esto es lo que hacia la auditoria: la funcion "_guardar_recuerdo"
    # llamaba a una que no existia, y el `except` lo silenciaba. La tabla
    # estaba vacia. Aqui se hace el camino ENTERO: el mensaje entra por
    # `handle_user_message` (el mismo camino que el WebSocket) y tiene que
    # acabar en la tabla.
    import test_fuzz_conversacion as fz

    fz._sin_indexacion()
    import main as _main

    _main.brain.router = fz._todo_falla().router
    antes2 = len(rec.listar(limite=500))
    _main.handle_user_message(
        "Me llamo Lucas y trabajo en el hospital de la Paz de Zaragoza",
        "text",
        broadcast=False,
    )
    despues2 = len(rec.listar(limite=500))
    comprobar(
        despues2 > antes2,
        f"una conversacion guarda el recuerdo ({antes2} -> {despues2})",
    )

    # OJO: la busqueda necesita palabras de cuatro letras o mas ("Paz" son
    # tres y no encuentra nada).
    encontrados2 = rec.recuperar("hospital", topes=5)
    comprobar(len(encontrados2) >= 1, f"y se puede recuperar ({len(encontrados2)})")

    # ------------------------------------------------------------------ #
    # 5. El resumen que lee el panel
    # ------------------------------------------------------------------ #
    print()
    print("    · el resumen del panel")
    res = rec.resumen()
    comprobar(isinstance(res, dict), f"el resumen es un dict: {res}")
    comprobar(res.get("total", 0) >= 2, f"y dice cuantos hay ({res.get('total')})")

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LOS RECUERDOS SE GUARDAN: LA MEMORIA YA NO ESTA VACIA.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
