"""Rollback automático para cambios de OpenCode (Problema #7 del top 10).

Antes de que OpenCode escriba o modifique un fichero, este módulo hace una
copia de seguridad (snapshot). Si algo sale mal, el señor puede revertir a
un estado anterior mediante la API o el panel de JARVIS Live.

Cada snapshot guarda:
  * Ruta del fichero original
  * Contenido antes del cambio (bytes)
  * Marca de tiempo
  * ID de la tarea de OpenCode que lo originó
  * Hash SHA256 para verificar integridad

Los snapshots se guardan en DATA_DIR/rollback/ y sobreviven a reinicios.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from pathlib import Path

from config import DATA_DIR

log = logging.getLogger("brain.rollback")

_SNAPSHOT_DIR = Path(DATA_DIR) / "rollback"
_MAX_SNAPSHOTS = 500  # Límite para no llenar el disco


def _ruta_snapshot(snapshot_id: str) -> Path:
    return _SNAPSHOT_DIR / f"{snapshot_id}.json"


def _ruta_copia(snapshot_id: str) -> Path:
    return _SNAPSHOT_DIR / f"{snapshot_id}.copy"


def _hash_contenido(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()[:16]


def inicializar() -> None:
    """Crea el directorio de snapshots si no existe."""
    try:
        _SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.debug("no se pudo crear el directorio de rollback: %s", exc)


def hacer_snapshot(ruta_archivo: str, tarea_id: str = "") -> str | None:
    """Hace una copia de seguridad de un fichero antes de modificarlo.

    Devuelve el ID del snapshot, o None si no se pudo hacer.
    """
    ruta = Path(ruta_archivo)
    if not ruta.is_file():
        return None
    try:
        contenido = ruta.read_bytes()
    except OSError as exc:
        log.debug("no se pudo leer %s para snapshot: %s", ruta_archivo, exc)
        return None

    snapshot_id = f"snap-{uuid.uuid4().hex[:8]}"
    meta = {
        "id": snapshot_id,
        "archivo": str(ruta),
        "hash": _hash_contenido(contenido),
        "tamaño": len(contenido),
        "creada_en": time.time(),
        "tarea_id": tarea_id,
    }
    try:
        _ruta_snapshot(snapshot_id).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        _ruta_copia(snapshot_id).write_bytes(contenido)
        _limpiar_antiguos()
        log.info("Snapshot %s creado para %s", snapshot_id, ruta_archivo)
        return snapshot_id
    except OSError as exc:
        log.debug("no se pudo guardar snapshot de %s: %s", ruta_archivo, exc)
        return None


def _limpiar_antiguos() -> None:
    """Mantiene solo los _MAX_SNAPSHOTS más recientes."""
    try:
        snapshots = sorted(
            _SNAPSHOT_DIR.glob("snap-*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for viejo in snapshots[_MAX_SNAPSHOTS:]:
            sid = viejo.stem
            try:
                viejo.unlink()
                copia = _ruta_copia(sid)
                if copia.exists():
                    copia.unlink()
            except OSError:
                pass
    except OSError:
        pass


def listar_snapshots(limite: int = 50) -> list[dict]:
    """Devuelve los snapshots disponibles, ordenados de más reciente a más antiguo."""
    inicializar()
    resultado = []
    try:
        for f in sorted(
            _SNAPSHOT_DIR.glob("snap-*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:limite]:
            try:
                meta = json.loads(f.read_text(encoding="utf-8"))
                # Verificar que la copia aún existe
                copia = _ruta_copia(meta["id"])
                meta["copia_disponible"] = copia.exists()
                resultado.append(meta)
            except (json.JSONDecodeError, KeyError, OSError):
                pass
    except OSError:
        pass
    return resultado


def restaurar(snapshot_id: str) -> dict:
    """Restaura un fichero desde un snapshot.

    Devuelve {"ok": True/False, "error": ...}
    """
    meta_path = _ruta_snapshot(snapshot_id)
    copia_path = _ruta_copia(snapshot_id)
    if not meta_path.is_file() or not copia_path.is_file():
        return {"ok": False, "error": "Snapshot no encontrado o copia perdida."}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        ruta_original = Path(meta["archivo"])
        contenido = copia_path.read_bytes()
        # Verificar integridad
        actual_hash = _hash_contenido(contenido)
        if actual_hash != meta["hash"]:
            return {
                "ok": False,
                "error": "El hash del snapshot no coincide (posible corrupción).",
            }
        ruta_original.write_bytes(contenido)
        log.info("Snapshot %s restaurado en %s", snapshot_id, ruta_original)
        return {"ok": True, "archivo": str(ruta_original), "hash": meta["hash"]}
    except (json.JSONDecodeError, KeyError, OSError) as exc:
        return {"ok": False, "error": str(exc)[:200]}


def eliminar_snapshot(snapshot_id: str) -> bool:
    """Elimina un snapshot y su copia."""
    try:
        meta_path = _ruta_snapshot(snapshot_id)
        copia_path = _ruta_copia(snapshot_id)
        if meta_path.exists():
            meta_path.unlink()
        if copia_path.exists():
            copia_path.unlink()
        return True
    except OSError:
        return False


# Instancia global (se inicializa desde main.py al arrancar)
_inicializado = False


def asegurar_inicializado() -> None:
    """Asegura que el directorio de snapshots existe."""
    global _inicializado
    if not _inicializado:
        inicializar()
        _inicializado = True
