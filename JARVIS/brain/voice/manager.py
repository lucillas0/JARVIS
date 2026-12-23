"""Una orden de voz por activación, con detección local en reposo."""

import logging
import time
from collections.abc import Callable
from threading import Event, Thread

import numpy as np
from config import Config

from voice import audio, wake_word
from voice.audio import RATE, AudioEngine

log = logging.getLogger("voice.manager")

IDLE, LISTENING, THINKING, SPEAKING = "idle", "listening", "thinking", "speaking"


class VoiceManager:
    def __init__(
        self,
        engine: AudioEngine,
        on_text: Callable[[str], str | None],
        emit: Callable[[dict], None],
    ):
        """on_text(texto) → respuesta a hablar o None."""
        self.engine = engine
        self.on_text = on_text
        self.emit = emit

        self.state = IDLE
        self._active = True
        self._wake_detected_at = 0.0
        self._wake_from_audio = False
        self._listen_started = 0.0
        self._heard_speech = False
        self._last_speech_ts = 0.0
        self._wake_ready_at = 0.0
        self._waiting_after_wake = False
        self._room_rms = 0.0025
        self._thread: Thread | None = None
        self._speech_queued = Event()
        self.mic_muted = False

        self.engine.on_mic_chunk = self._on_mic_chunk
        # El micrófono puede captar los altavoces del mismo equipo.
        self.engine.on_barge_in = None
        self.engine.on_output_level = self._on_output_level
        self.engine.playback_rate = RATE

    # ---------------- API pública ----------------
    def start(self):
        if not self.engine.start():
            log.error("Sin audio, arranco igualmente pero sin voz.")
        # El interruptor de palmadas se lee del dashboard (jarvis_config.voice).
        # Si nunca se guardo, queda OFF y el detector no calcula nada.
        try:
            from voice import clap as _clap

            _clap.aplicar_preferencia()
        except Exception as e:
            log.debug("clap init: %s", e)
        self._arrancar_bucle()
        if not self.engine.has_input:
            log.warning("Sin micro: modo output-only (hablar sí, escuchar no).")
        if not self.engine.has_output:
            log.warning("Sin altavoz: conecta unos altavoces o auriculares y hablaré.")
        Thread(target=self._vigilar_audio, daemon=True, name="audio-hotplug").start()

    def _vigilar_audio(self, cada: float = 5.0) -> None:
        """Reabre el audio cuando se enchufa o se quita un altavoz o un micro."""
        antes = audio.dispositivos_windows()
        while self._active and antes is not None:
            time.sleep(cada)
            ahora = audio.dispositivos_windows()
            if ahora == antes or self.state != IDLE:
                continue
            log.info("Cambio de dispositivos de audio: %s -> %s", antes, ahora)
            antes = ahora
            try:
                self.engine.reabrir()
            except Exception as e:
                log.warning("No pude reabrir el audio: %s", e)
            self._arrancar_bucle()

    def _arrancar_bucle(self) -> None:
        if self._thread is None and (self.engine.has_input or self.engine.has_output):
            # También vigila el final del TTS si solo hay altavoces; antes, sin
            # micro no arrancaba el bucle y el HUD quedaba eternamente en SPEAKING.
            self._thread = Thread(target=self._loop, daemon=True, name="voice-loop")
            self._thread.start()

    def stop(self):
        self._active = False
        self._speech_queued.clear()
        self.engine.stop_playback()

    def wake_now(self, *, from_audio=False):
        """Activación forzada (botón del HUD o comando de texto)."""
        if self.mic_muted or self.state != IDLE:
            return
        self._wake_from_audio = from_audio
        self._wake_detected_at = time.monotonic()

    def set_mic_muted(self, muted: bool, silent: bool = False) -> bool:
        """Silencia/habilita el micrófono (botón del orbe). Persiste."""
        self.mic_muted = bool(muted)
        try:
            from memory import sqlite_store as _db

            _db.set_setting("mic_muted", "1" if self.mic_muted else "0")
        except Exception as exc:
            # Si no se guarda, el silencio dura hasta que se reinicie: el
            # micro vuelve a abrir solo. Por eso se anota en vez de callar.
            log.debug("no se pudo guardar el estado del micro: %s", exc)
        if self.mic_muted:
            try:
                self.engine.end_recording()
            except Exception as exc:
                log.debug("no se pudo cerrar la grabacion al silenciar: %s", exc)
            self._wake_detected_at = 0.0
            try:
                from voice import clap as _clap

                _clap.detector().reiniciar()
            except Exception as exc:
                log.debug("el detector de palmas no se reinicio: %s", exc)
            if self.state != SPEAKING:
                self._idle()
        if not silent:
            self.emit({"type": "mic_state", "muted": self.mic_muted})
        return self.mic_muted

    # ---------------- callbacks ---------------
    def _on_mic_chunk(self, chunk: np.ndarray):
        if self.mic_muted:
            return
        rms = float(np.sqrt(np.mean(chunk * chunk))) if len(chunk) else 0.0
        if self.state == LISTENING:
            if rms >= max(0.005, self._room_rms * 1.8):
                self._heard_speech = True
                self._last_speech_ts = time.monotonic()
            return
        if (
            self.state == IDLE
            and not self._wake_detected_at
            and time.monotonic() >= self._wake_ready_at
        ):
            if rms < 0.024:
                self._room_rms += 0.04 * (rms - self._room_rms)
            try:
                from voice import clap as _clap

                if _clap.detector().process(chunk):
                    if _clap.default_enabled():
                        self.emit({"type": "desktop_wake", "source": "clap"})
                    else:
                        self.emit({"type": "action_status", "label": "Activación por palmadas", "state": "done"})
                        self.wake_now()
                    wake_word.reset_stream()
                    return
            except Exception as e:
                log.debug("clap: %s", e)
            if wake_word.process_audio(chunk):
                log.info("Wake word detectado.")
                self.wake_now(from_audio=True)

    def _on_output_level(self, level: float):
        self.emit({"type": "audio_level", "level": level})

    def _set_state(self, st):
        if st != self.state:
            self.state = st
            self.emit({"type": "conversation_state", "state": st})
            log.info("estado voz → %s", st)

    # ---------------- bucle ----------------
    def _idle(self, *, after_speech=False):
        self._wake_detected_at = 0.0
        self._wake_from_audio = False
        self._waiting_after_wake = False
        self._wake_ready_at = time.monotonic() + (0.65 if after_speech else 0)
        if self.engine.is_recording():
            self.engine.end_recording()
        wake_word.reset_stream()
        self._set_state(IDLE)

    def _finish_speech(self):
        self._speech_queued.clear()
        self.engine.set_gain(0.4 if self.engine.music_active() else 1.0)
        self.emit({"type": "speech_end", "ok": True})
        self._idle(after_speech=True)

    def _loop(self):
        min_active_speaking = max(0.35, Config.CONVERSATION_SILENCE_SECONDS)
        while self._active:
            now = time.monotonic()
            if self.mic_muted:
                if self.state == LISTENING:
                    try:
                        self.engine.end_recording()
                    except Exception as exc:
                        log.debug(
                            "no se pudo cerrar la grabacion (micro mudo): %s", exc
                        )
                    self._idle()
                if (
                    self.state == SPEAKING
                    and self._speech_queued.is_set()
                    and not self.engine.speaking()
                ):
                    self._finish_speech()
                time.sleep(0.05)
                continue
            if self.engine.has_input and self.state == IDLE and self._wake_detected_at:
                self._start_conversation()

            elif self.state == LISTENING:
                if not self._heard_speech and now - self._listen_started >= 5:
                    self._idle()
                elif self._heard_speech and (
                    now - self._last_speech_ts >= (
                        max(0.95, min_active_speaking)
                        if self._wake_from_audio else min_active_speaking
                    )
                    or now - self._listen_started >= 25
                ):
                    try:
                        self._finish_recording()
                    except Exception:
                        log.exception("Error procesando la orden de voz")
                        self._idle()

            elif (
                self.state == SPEAKING
                # Mientras Piper sintetiza todavía no hay audio en la cola; no
                # volver a escuchar hasta que la reproducción haya empezado y acabe.
                and self._speech_queued.is_set()
                and not self.engine.speaking()
            ):
                self._finish_speech()
            time.sleep(0.05)

    def _listen(self, *, preroll=False):
        self._listen_started = self._last_speech_ts = time.monotonic()
        self._heard_speech = preroll
        if preroll:
            self.engine.begin_recording(preroll=True)
        else:
            self.engine.begin_recording()
        self._set_state(LISTENING)

    def _start_conversation(self):
        self._wake_detected_at = 0.0
        self._waiting_after_wake = self._wake_from_audio
        self._listen(preroll=self._wake_from_audio)
        self.emit({"type": "conversation_active"})

    def _finish_recording(self):
        audio = self.engine.end_recording()
        if len(audio) < RATE * 0.35:
            self._idle()
            return
        self._set_state(THINKING)
        from voice import stt

        text = stt.transcribe(audio)
        if self._wake_from_audio:
            from voice.local_stt import strip_wake_prefix

            text = strip_wake_prefix(text)
            self._wake_from_audio = False
        if self.mic_muted or self.state != THINKING:
            self._idle()
            return
        if not text:
            if self._waiting_after_wake:
                # Permite decir «Jarvis», hacer una pausa y después dar la orden.
                self._waiting_after_wake = False
                self._listen()
            else:
                self._idle()
            return
        self.emit({"type": "voice_result", "text": text})
        self._speak(self.on_text(text))

    def speak_out(self, text: str | None) -> bool:
        """Habla el texto si hay salida de audio real. Devuelve True si sonó.

        Sin salida (p. ej. PC sin altavoces configurados) devuelve False para
        que el llamante lo entregue como texto en su lugar.
        """
        if not text:
            return False
        try:
            if not self.engine.has_output:
                return False
        except Exception:
            return False
        try:
            return self._speak(text)
        except Exception as e:
            log.warning("speak_out: %s", e)
            return False

    def _speak(self, text: str | None) -> bool:
        if not text:
            self._idle()
            return False
        if self.engine.is_recording():
            self.engine.end_recording()
        self._speech_queued.clear()
        # Descarta audio anterior si se inicia una respuesta mientras otra voz
        # seguía en cola, por ejemplo un ACK seguido de la respuesta final.
        self.engine.stop_playback(emit=False)
        self._set_state(SPEAKING)
        self.emit({"type": "speech_start"})
        # Ducking: si suena música de fondo, la bajamos mientras JARVIS habla.
        self.engine.set_gain(0.12 if self.engine.music_active() else 1.0)
        from voice import tts

        ok = tts.speak(text, self.engine)
        self.engine.set_gain(0.4 if self.engine.music_active() else 1.0)
        if not ok:
            self.emit({"type": "speech_end", "ok": False})
            self._idle(after_speech=True)
            return False
        self._speech_queued.set()
        return True
