"""Corre TODAS las pruebas de JARVIS y dice el numero real de cada una.

    cd brain && python todas_las_pruebas.py

Cada suite corre en su propio proceso: si una se rompe al principio, las otras
siguen dando su resultado en vez de no decir nada.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BRAIN = Path(__file__).resolve().parent

SUITES = [
    ("Contexto", Path("test_context.py")),
    ("AI Gateway", Path("ai_gateway") / "test_ai.py"),
    ("Centro de mando", Path("command") / "test_cmd.py"),
    ("Ciclo de misiones", Path("orchestrator") / "test_ciclo.py"),
    ("Seguridad de la API", Path("test_seguridad.py")),
    ("Degradacion (FULL/LIGHT)", Path("test_degradacion.py")),
    ("Reconstruccion", Path("test_reconstruccion.py")),
    ("Cierre de huecos", Path("test_gap_closure.py")),
    ("Audio", Path("test_audio.py")),
    ("Conversacion de investigacion", Path("test_conversacion_investigacion.py")),
    ("Endpoints vivos", Path("test_endpoints_vivos.py")),
    ("Fuzz de conversacion", Path("test_fuzz_conversacion.py")),
    ("Plazo de investigacion", Path("test_plazo_investigacion.py")),
    ("Rutas cross-platform", Path("test_rutas_crossplatform.py")),
    ("Tiempos de respuesta", Path("test_tiempos_respuesta.py")),
    ("Fallo de modelos", Path("test_fallo_modelos.py")),
    ("Auditor de claves", Path("test_auditor_claves.py")),
    ("Idea a Live", Path("test_idea_a_live.py")),
    ("Agentes del notch", Path("test_agentes_chat.py")),
    ("Seguridad de proyectos", Path("test_seguridad_proyectos.py")),
    ("Atascamiento", Path("test_atascamiento.py")),
    ("Auto-aprobación", Path("orchestrator") / "test_autoaprobar.py"),
    ("Proveedores de OpenCode", Path("test_proveedores_opencode.py")),
    ("Veto de credenciales", Path("test_veto_credenciales.py")),
    ("Importes", Path("test_imports.py")),
    ("Comandos de Discord", Path("test_comandos_discord.py")),
    ("Memoria semantica", Path("test_memoria_semantica.py")),
    ("Busqueda web automatica", Path("test_busqueda_web.py")),
    ("Inyeccion de prompt", Path("test_inyeccion_prompt.py")),
    ("OpenCode CLI", Path("test_opencode_cli.py")),
    ("Guardian del shell", Path("test_shell_guard.py")),
    ("Controles del PC", Path("test_control_pc.py")),
    ("Respuestas rápidas", Path("test_rapidas.py")),
    ("El cerebro", Path("test_cerebro.py")),
    ("Recuerdos vivos", Path("test_recuerdos_vivos.py")),
    ("Niveles de herramientas", Path("test_niveles_herramientas.py")),
    ("Límite de herramientas", Path("test_limite_herramientas.py")),
    ("Home Assistant", Path("test_home_assistant.py")),
    ("Límite HTTP", Path("test_limite_http.py")),
    ("Rendimiento del panel", Path("test_rendimiento_panel.py")),
    ("La clave del host (SSH)", Path("test_ssh_hostkey.py")),
    ("Estados de carga", Path("test_carga_panel.py")),
    ("Estructura del codigo", Path("test_estructura.py")),
    ("Mem0 honesto", Path("test_mem0_honesto.py")),
    ("Instalar: verbos", Path("test_instalar_verbos.py")),
    ("Los nombres estan definidos", Path("test_nombres.py")),
    ("El barrido del codigo", Path("test_barrido.py")),
    ("La CI esta bien", Path("test_ci.py")),
    ("Atajos rapidos", Path("test_atajos_rapidos.py")),
    ("Agent Manager real", Path("test_agent_manager_real.py")),
    ("Puente de Discord", Path("test_discord_puente.py")),
    ("La jaula del agente", Path("test_jaula.py")),
    ("Sistema visual", Path("test_sistema_visual.py")),
    ("Cuota de proveedores", Path("test_cuota_proveedores.py")),
    ("Audio en caliente y modelo local", Path("test_audio_y_local.py")),
    ("Complemento de Gmail", Path("test_gmail_conexion.py")),
    ("Contesta de verdad (escritorio)", Path("verificar_escritorio.py")),
]

# Cada suite cierra con su frase ("... VERIFICADO", "... VERIFICADA", "... PROTEGIDA").
CIERRES = ("VERIFICADO", "VERIFICADA", "PROTEGIDA")
fallos: list = []


def main() -> int:
    print("TODAS LAS PRUEBAS DE JARVIS\n" + "=" * 62)
    filas = []
    for nombre, relativo in SUITES:
        ruta = BRAIN / relativo
        if not ruta.is_file():
            filas.append((nombre, "NO EXISTE", 0, ""))
            fallos.append(f"{nombre}: no existe {relativo}")
            continue
        env = dict(os.environ)
        # El nombre de la suite va a un prefijo de carpeta, y con "/" ni "(" en
        # un nombre de carpeta Windows se rompe el tempfile.
        limpio = "".join(c if c.isalnum() else "-" for c in nombre)
        env["JARVIS_DATA_DIR"] = tempfile.mkdtemp(prefix=f"jarvis-{limpio}-")
        env["PYTHONPATH"] = str(BRAIN)
        inicio = time.time()
        proc = subprocess.run(
            [sys.executable, str(ruta)],
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
        tardanza = time.time() - inicio
        salida = (proc.stdout or "") + (proc.stderr or "")
        resumen = ""
        for linea in salida.splitlines():
            if any(c in linea for c in CIERRES):
                resumen = linea.strip()
        estado = "OK" if proc.returncode == 0 else "FALLA"
        if proc.returncode != 0:
            fallos.append(f"{nombre}: {proc.returncode}")
            # Se muestran las ultimas lineas de la salida para ver que fallo.
            ultimas = [x for x in salida.splitlines() if x.strip()][-6:]
            print(f"\n--- {nombre}: ultimas lineas ---")
            for u in ultimas:
                print("   ", u[:110])
        filas.append((nombre, estado, tardanza, resumen))
        print(f"  {nombre:26} {estado:5} {tardanza:6.1f}s  {resumen[:46]}")

    print("=" * 62)
    if fallos:
        print(f"\n{len(fallos)} suite(s) con fallos:")
        for f in fallos:
            print("  ·", f)
        return 1
    print("\nTODAS LAS SUITES EN VERDE.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
