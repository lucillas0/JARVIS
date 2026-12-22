"""LibreOffice sin LibreOffice: validación y conversión simulada.

python test_office.py
"""

import os
import sys
import tempfile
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
    print("OFFICE · sin LibreOffice no se rompe")
    from integrations import office as o

    if not o.disponible():
        r = o.convertir("/tmp/x.docx")
        comprobar(
            "error" in r and "LibreOffice" in r["error"],
            "sin soffice: error claro, no excepción",
        )
    else:
        print("    (hay soffice aquí: se prueba igual con binario simulado)")

    # --- binario simulado: un falso soffice que crea la salida ---
    def falso_binario():
        return "soffice-falso"

    o.binario = falso_binario
    tmp = tempfile.mkdtemp(prefix="jarvis-office-test")
    doc = os.path.join(tmp, "informe.docx")
    Path(doc).write_bytes(b"PK falso")

    real_run = o.subprocess.run

    class _P:
        returncode = 0
        stdout = ""
        stderr = ""

    def falso_run(cmd, **kw):
        assert cmd[0] == "soffice-falso", cmd
        assert "--headless" in cmd and "--convert-to" in cmd, cmd
        assert "--outdir" in cmd, cmd
        i = cmd.index("--outdir")
        outdir, origen = cmd[i + 1], cmd[-1]
        fmt = cmd[cmd.index("--convert-to") + 1]
        base = os.path.splitext(os.path.basename(origen))[0]
        Path(os.path.join(outdir, base + "." + fmt)).write_bytes(b"PDF")
        return _P()

    o.subprocess.run = falso_run
    try:
        r = o.convertir(doc, formato="pdf", destino_dir=os.path.join(tmp, "out"))
        comprobar(
            r.get("ok") and r["ruta"].endswith("informe.pdf"),
            "convierte docx a pdf (simulado)",
        )
        r = o.convertir(doc, formato="exe")
        comprobar("error" in r and "soportado" in r["error"], "formato raro se rechaza")
        r = o.convertir(os.path.join(tmp, "noexiste.docx"))
        comprobar(
            "error" in r and "No existe" in r["error"], "origen inexistente se dice"
        )
        r = o.convertir(os.path.join(tmp, "foto.png"))
        # png no creado: cae en "No existe"; crearlo probaría ext.
        Path(os.path.join(tmp, "foto.png")).write_bytes(b"PNG")
        r = o.convertir(os.path.join(tmp, "foto.png"))
        comprobar(
            "error" in r and "solo documentos" in r["error"],
            "extensión no ofimática se rechaza",
        )
    finally:
        o.subprocess.run = real_run
        import shutil as _s2

        _s2.rmtree(tmp, ignore_errors=True)

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS")
        sys.exit(1)
    print("OFFICE SIN LIBREOFFICE: TODO CUADRA.")
