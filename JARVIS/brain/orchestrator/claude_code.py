"""Motor de Claude Code para el orquestador: encarga el trabajo al CLI `claude`.

Devuelve lo mismo que `service.ejecutar_cli` ({ok, error, reply, texto,
codigo}), así que el adaptador no cambia. Mientras trabaja, traduce lo que
hace Claude a mensajes con la forma de los de OpenCode (`al_mensaje`), para
que el vigilante de siempre registre herramientas, tests y progreso.

Permisos (decididos por el dueño): edita ficheros y ejecuta comandos de
terminal sin preguntar, porque en modo no interactivo no hay nadie que apruebe.
Lo destructivo o que saca datos fuera queda vetado en `_VETADAS`.

Ajustes: `--setting-sources project` deja fuera los hooks y ajustes globales
del usuario (que no son de JARVIS y encarecían cada llamada). `--bare` no se
usa: rompe el inicio de sesión de cuenta.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
import uuid

log = logging.getLogger("brain.orchestrator.claude_code")

MODELO_POR_DEFECTO = "sonnet"
_PERMITIDAS = ["Read", "Edit", "Write", "Glob", "Grep", "Bash", "PowerShell"]
_VETADAS = [
    "Bash(rm -rf:*)", "Bash(rm -fr:*)", "Bash(git push:*)", "Bash(git reset --hard:*)",
    "Bash(git clean:*)", "Bash(curl:*)", "Bash(wget:*)", "Bash(shutdown:*)",
    "Bash(format:*)", "Bash(del /s:*)", "Bash(rd /s:*)",
    "PowerShell(Remove-Item:*)", "PowerShell(rm:*)", "PowerShell(del:*)",
    "PowerShell(Invoke-WebRequest:*)", "PowerShell(iwr:*)", "PowerShell(Invoke-RestMethod:*)",
    "PowerShell(Stop-Computer:*)", "PowerShell(Restart-Computer:*)", "PowerShell(Format-Volume:*)",
    "WebFetch", "WebSearch",
]


def _exe() -> str:
    return shutil.which("claude") or shutil.which("claude.cmd") or ""


def disponible() -> bool:
    return bool(_exe())


def _uuid_de(sesion: str) -> str:
    """Claude Code exige un UUID; las sesiones de JARVIS no lo son."""
    if not sesion:
        return str(uuid.uuid4())
    try:
        return str(uuid.UUID(sesion))
    except (ValueError, TypeError, AttributeError):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, "jarvis:" + str(sesion)))


def _resultado(ok: bool, error: str, textos: list, codigo: int) -> dict:
    resumen = " ".join(textos).strip()
    return {
        "ok": ok,
        "error": error,
        "reply": resumen[-4000:],
        "texto": textos,
        "codigo": codigo,
    }


def _texto_de(contenido) -> str:
    if isinstance(contenido, str):
        return contenido
    trozos = []
    for b in contenido or []:
        if isinstance(b, dict) and isinstance(b.get("text"), str):
            trozos.append(b["text"])
    return "\n".join(trozos)


def _nombre(tool: str) -> str:
    # El vigilante reconoce los comandos de terminal por el nombre "bash".
    return "bash" if tool in ("Bash", "PowerShell") else (tool or "herramienta").lower()


def traducir(evento: dict, llamadas: dict) -> list[dict]:
    """Un evento de `stream-json` de Claude -> mensajes con forma de OpenCode."""
    tipo = evento.get("type")
    msg = evento.get("message") or {}
    salida: list[dict] = []
    if tipo == "assistant":
        partes = []
        for b in msg.get("content") or []:
            if b.get("type") == "text" and (b.get("text") or "").strip():
                partes.append({"type": "text", "text": b["text"]})
            elif b.get("type") == "tool_use":
                llamadas[b.get("id")] = (b.get("name"), b.get("input") or {})
                partes.append({
                    "type": "tool", "tool": _nombre(b.get("name")), "callID": b.get("id"),
                    "state": {"status": "running", "input": b.get("input") or {}},
                })
        if partes:
            salida.append({"id": f"{msg.get('id') or uuid.uuid4().hex}", "type": "assistant",
                           "agent": "Claude Code", "content": partes})
    elif tipo == "user":
        for b in msg.get("content") or []:
            if not isinstance(b, dict) or b.get("type") != "tool_result":
                continue
            nombre, entrada = llamadas.get(b.get("tool_use_id"), ("herramienta", {}))
            texto = _texto_de(b.get("content"))
            estado = {"status": "error" if b.get("is_error") else "completed",
                      "input": entrada, "content": [{"text": texto[:4000]}]}
            if b.get("is_error"):
                estado["error"] = {"message": texto[:300]}
            salida.append({"id": f"{b.get('tool_use_id')}:fin", "type": "assistant",
                           "agent": "Claude Code",
                           "content": [{"type": "tool", "tool": _nombre(nombre),
                                        "callID": b.get("tool_use_id"), "state": estado}]})
    return salida


def ejecutar_claude(
    workdir: str,
    prompt: str,
    modelo: str = "",
    sesion: str = "",
    timeout: float = 3600.0,
    al_proceso=None,
    al_mensaje=None,
    herramientas: list | None = None,
    retomar: bool = False,
) -> dict:
    """`herramientas` recorta lo que puede usar (p. ej. solo leer)."""
    exe = _exe()
    if not exe:
        return _resultado(False, "No se encuentra el CLI de Claude Code.", [], 127)
    if not (prompt or "").strip():
        return _resultado(False, "El encargo está vacío.", [], 0)

    # `--session-id` solo crea; una sesión que ya existe se retoma con `--resume`.
    id_sesion = _uuid_de(sesion)
    # Los modelos de OpenCode llevan «proveedor/modelo»; Claude Code usa sus alias.
    modelo = modelo if modelo and "/" not in modelo else MODELO_POR_DEFECTO
    cmd = [
        exe, "-p",
        "--model", modelo,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project",
        "--permission-mode", "default" if herramientas else "acceptEdits",
        "--allowedTools", *(herramientas or _PERMITIDAS),
        "--disallowedTools", *_VETADAS,
        # Con lista recortada, lo demás ni siquiera existe.
        *(["--tools", ",".join(herramientas)] if herramientas else []),
        "--resume" if retomar else "--session-id", id_sesion,
    ]

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        cwd=workdir if os.path.isdir(workdir) else None,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        proc.stdin.write(prompt)
        proc.stdin.close()
    except OSError as exc:
        log.debug("escribiendo el encargo a Claude Code: %s", exc)
    if al_proceso is not None:
        try:
            al_proceso(proc)
        except Exception as exc:
            log.debug("al_proceso: %s", exc)

    textos: list = []
    error = ""
    llamadas: dict = {}
    fin = time.monotonic() + max(60.0, float(timeout or 3600.0))
    try:
        while time.monotonic() < fin:
            linea = proc.stdout.readline() if proc.stdout else ""
            if not linea:
                if proc.poll() is not None:
                    break
                continue
            try:
                evento = json.loads(linea)
            except ValueError:
                # Errores del propio CLI: llegan en texto, no en JSON.
                if linea.startswith("Error:"):
                    error = linea.strip()[:300]
                continue
            if al_mensaje is not None:
                for m in traducir(evento, llamadas):
                    try:
                        al_mensaje(m)
                    except Exception as exc:
                        log.debug("al_mensaje: %s", exc)
            tipo = evento.get("type")
            if tipo == "assistant":
                for bloque in (evento.get("message") or {}).get("content") or []:
                    if bloque.get("type") == "text" and (bloque.get("text") or "").strip():
                        textos.append(bloque["text"].strip())
            elif tipo == "result" and evento.get("is_error"):
                error = str(evento.get("result") or evento.get("subtype") or "Claude Code notificó un error.")[:300]
                if "Not logged in" in error or "/login" in error:
                    error = "Claude Code no tiene sesión iniciada: ejecuta «claude auth login»."
    except Exception as exc:
        log.debug("leyendo Claude Code: %s", exc)
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
    codigo = proc.wait(timeout=30)
    if not retomar and "already in use" in error:
        return ejecutar_claude(
            workdir, prompt, modelo, sesion, timeout, al_proceso, al_mensaje,
            herramientas, retomar=True,
        )
    if codigo != 0 and not error:
        error = f"Claude Code terminó con código {codigo}."
    return _resultado(codigo == 0 and not error, error, textos, codigo)
