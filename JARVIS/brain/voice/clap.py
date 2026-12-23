"""Detecta dos palmadas con el mismo audio local que la activación por voz."""

import logging
import os
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger("voice.clap")

_RATE = 16000
_WINDOW = 320  # 20 ms, aunque el motor entregue varios bloques juntos
_SUELO_MIN = 1.5e-4
_RMS_MIN = 0.017
_STRONG_RMS = 0.075
_PEAK_MIN = 0.065
_SUBIDA = 2.1
_SOBRE_RUIDO = 4.5
_CAIDA = 0.23
_COLA_MAX = 0.145
_ENVELOPE_WINDOW = 80  # 5 ms: una tecla puede caer entre dos bloques grandes
_MIN_ACTIVE_WINDOWS = 8
_QUIET_RMS = 0.007
_QUIET_BEFORE = 5
_QUIET_AFTER = 4
_CONFIRM_AFTER = 0.22
MIN_GAP = 0.24
MAX_GAP = 0.8
REFRACTARIO = 1.35


@dataclass
class _Attack:
    onset: float
    rms: float
    envelope: list[float] = field(default_factory=list)

    def add(self, samples: np.ndarray, rms: float) -> None:
        self.rms = max(self.rms, rms)
        usable = samples.size // _ENVELOPE_WINDOW * _ENVELOPE_WINDOW
        windows = samples[:usable].reshape(-1, _ENVELOPE_WINDOW)
        self.envelope.extend(np.sqrt(np.mean(np.square(windows), axis=1)))

    def is_clap(self) -> bool:
        # Un pico de pocos milisegundos puede ser alto. Exige energía durante
        # unos 40 ms, también después del ataque, antes de contar la palmada.
        threshold = max(0.008, max(self.envelope, default=0.0) * 0.16)
        active_windows = sum(level >= threshold for level in self.envelope)
        return self.rms >= _STRONG_RMS and active_windows >= _MIN_ACTIVE_WINDOWS


class ClapDetector:
    """Confirma un ataque breve antes de contar el siguiente."""

    def __init__(self, enabled: bool = False, reloj=None):
        self.enabled = bool(enabled)
        self._lock = threading.Lock()
        self._reloj = reloj or time.monotonic
        self.activaciones = 0
        self._reset()

    def _reset(self):
        self._suelo = _SUELO_MIN
        self._prev = 0.0
        self._primera = None
        self._ataque = None
        self._pendiente = None
        self._recent: deque[float] = deque(maxlen=_QUIET_BEFORE)
        self._refractario = 0.0

    def activar(self, encendido: bool) -> None:
        with self._lock:
            self.enabled = bool(encendido)
            self._reset()

    def reiniciar(self) -> None:
        """Olvida ataques y palmadas pendientes al silenciar el micrófono."""
        with self._lock:
            self._reset()

    def process(self, chunk) -> bool:
        if not self.enabled:
            return False
        try:
            samples = np.asarray(chunk, dtype=np.float32).ravel()
            now = self._reloj()
            with self._lock:
                if not self.enabled:
                    return False
                for start in range(0, samples.size, _WINDOW):
                    end = min(start + _WINDOW, samples.size)
                    timestamp = now - (samples.size - end) / _RATE
                    if self._process(samples[start:end], timestamp):
                        return True
            return False
        except Exception as exc:
            log.debug("clap: %s", exc)
            return False

    def _process(self, samples, now: float) -> bool:
        rms = float(np.sqrt(np.mean(np.square(samples))))
        previous = self._prev
        self._prev = rms
        history = tuple(self._recent)
        self._recent.append(rms)

        if now < self._refractario:
            self._adapt_noise(rms)
            return False
        if self._pendiente is not None and now - self._pendiente >= _CONFIRM_AFTER:
            onset = self._pendiente
            self._pendiente = None
            quiet_after = (*history, rms)[-_QUIET_AFTER:]
            if self._is_quiet(quiet_after, _QUIET_AFTER) and self._count_clap(onset):
                return True
        if self._ataque is not None:
            attack = self._ataque
            if now - attack.onset <= _COLA_MAX:
                attack.add(samples, rms)
                if rms >= attack.rms * _CAIDA:
                    return False
                self._ataque = None
                self._adapt_noise(rms)
                if attack.is_clap():
                    self._pendiente = attack.onset
                return False
            self._ataque = None

        threshold = max(_RMS_MIN, _SOBRE_RUIDO * self._suelo, _SUBIDA * previous)
        if rms >= threshold and self._is_quiet(history, _QUIET_BEFORE):
            peak = float(np.max(np.abs(samples)))
            if peak >= max(_PEAK_MIN, rms * 1.65) and samples.size > 1:
                high = float(np.sqrt(np.mean(np.square(np.diff(samples)))))
                if high >= rms * 0.30:
                    attack = _Attack(now, rms)
                    attack.add(samples, rms)
                    self._ataque = attack
                    return False

        self._adapt_noise(rms)
        return False

    def _adapt_noise(self, rms: float) -> None:
        rate = 0.15 if rms < self._suelo else 0.035
        self._suelo = max(_SUELO_MIN, self._suelo + (rms - self._suelo) * rate)

    @staticmethod
    def _is_quiet(levels: tuple[float, ...], windows: int) -> bool:
        energy = sum(level * level for level in levels)
        return len(levels) == windows and energy <= windows * _QUIET_RMS ** 2

    def _count_clap(self, onset: float) -> bool:
        if self._primera is not None:
            gap = onset - self._primera
            if gap < MIN_GAP:
                return False
            if gap <= MAX_GAP:
                self._primera = None
                self._refractario = onset + REFRACTARIO
                self.activaciones += 1
                log.info("Dos palmadas detectadas.")
                return True
        self._primera = onset
        return False


# ----------------------------------------------------------------------
# Preferencia: lee y escribe la opcion del dashboard
# ----------------------------------------------------------------------
# Vive en la MISMA clave que el resto del panel (settings.jarvis_config, dentro
# de la seccion "voice"), que es donde ya viven la velocidad de la voz y lo de
# leer en alto. No hay una segunda base de configuracion ni una segunda clave.
_CLAVE = "jarvis_config"


def default_enabled() -> bool:
    return sys.platform == "win32" and bool(os.environ.get("JARVIS_USER_DATA_DIR"))


def _leer_preferencia() -> bool:
    """Conserva la elección guardada. El escritorio Windows la trae activa."""
    try:
        import json as _js

        from memory import sqlite_store as _db

        crudo = _db.get_setting(_CLAVE, "") or ""
        d = _js.loads(crudo) if crudo else {}
        voz = d.get("voice") if isinstance(d, dict) else None
        if isinstance(voz, dict) and "clap_enabled" in voz:
            return voz["clap_enabled"] is True
        return default_enabled()
    except Exception:
        return False


# El detector vive durante toda la sesion, igual que el motor de voz. Se crea
# de forma perezosa para que importar este modulo no tenga coste en un NAS sin
# microfono.
_detector: ClapDetector | None = None
_lock_detector = threading.Lock()


def detector() -> ClapDetector:
    global _detector
    if _detector is None:
        with _lock_detector:
            if _detector is None:
                _detector = ClapDetector(enabled=_leer_preferencia())
    return _detector


def aplicar_preferencia(encendido: bool | None = None) -> bool:
    """Enciende o apaga el detector. Sin argumento, relee la del dashboard.

    Devuelve el estado que ha quedado. Se puede llamar en caliente: el
    dashboard la llama al guardar y asi el interruptor sirve al momento, sin
    reiniciar JARVIS.
    """
    if encendido is None:
        encendido = _leer_preferencia()
    d = detector()
    if d.enabled != bool(encendido):
        d.activar(bool(encendido))
        if encendido:
            log.info("Activacion por palmadas activada.")
        else:
            log.info("Activacion por palmadas desactivada.")
    return d.enabled


def estado() -> dict:
    d = detector()
    return {"activado": d.enabled, "detecciones": d.activaciones}
