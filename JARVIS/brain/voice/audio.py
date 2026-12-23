"""Motor de audio (micrófono + altavoz) con barge-in.

Usa DOS streams separados de sounddevice a 16 kHz: uno de entrada (micro)
y otro de salida (altavoz). En Windows muchos equipos exponen el micro solo
por WDM-KS y el altavoz por MME/WASAPI, y PortAudio rechaza combinarlos en un
único stream full-duplex ("Illegal combination of I/O devices"). Por eso los
abrimos por separado, lo que además da máxima compatibilidad de hardware.
En reposo el micro está activo (para el wake word); en reproducción, el micro
vigila el barge-in: si el usuario habla, la reproducción se detiene al instante.
"""

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable

import numpy as np

log = logging.getLogger("voice.audio")

RATE = 16000
CHANNELS = 1

try:
    import sounddevice as sd

    _HAS_SD = True
except Exception as e:
    _HAS_SD = False
    log.warning("sounddevice no disponible: %s", e)


def dispositivos_windows() -> tuple[int, int] | None:
    """(salidas, entradas) que ve Windows ahora; PortAudio solo mira al arrancar."""
    try:
        import ctypes

        mm = ctypes.windll.winmm
        return mm.waveOutGetNumDevs(), mm.waveInGetNumDevs()
    except (AttributeError, OSError):
        return None


def _try_open(device_id: int, kind: str) -> bool:
    """Prueba si el dispositivo se puede abrir realmente (no devuelve False
    porque no existe o WDM-KS lo bloquea)."""
    try:
        kwargs = {
            "samplerate": RATE,
            "channels": CHANNELS,
            "dtype": "float32",
            "blocksize": 1600,
            "device": device_id,
        }
        if kind == "input":
            with sd.InputStream(**kwargs) as s:
                s.start()
                s.stop()
        else:
            with sd.OutputStream(**kwargs) as s:
                s.start()
                s.stop()
        return True
    except Exception as e:
        log.debug("Device %s %s no abrió: %s", kind, device_id, e)
        return False


def _pick_devices():
    """Elige (idx_in, idx_out) validados realmente. Para cada candidato
    intenta abrirlo; así WDM-KS roto (Blocking API) se descarta. Devuelve
    (-1, out_dev) si solo hay salida válida (modo output-only)."""
    if not _HAS_SD:
        return (-1, -1)
    try:
        devs = sd.query_devices()
    except Exception as e:
        log.warning("query_devices falló: %s", e)
        return (-1, -1)
    ins, outs = [], []
    for i, d in enumerate(devs):
        # El stream usa mono: un dispositivo de un solo canal es válido. El
        # filtro anterior descartaba micrófonos/altavoces mono (canales impares).
        if d["max_input_channels"] > 0:
            ins.append(i)
        if d["max_output_channels"] > 0:
            outs.append(i)
    default_in, default_out = sd.default.device
    if default_in in ins:
        ins.remove(default_in)
        ins.insert(0, default_in)
    if default_out in outs:
        outs.remove(default_out)
        outs.insert(0, default_out)
    # Validar cada candidato abriendo y cerrando el stream.
    in_dev = next((i for i in ins if _try_open(i, "input")), -1)
    out_dev = next((i for i in outs if _try_open(i, "output")), -1)
    return in_dev, out_dev


class AudioEngine:
    def __init__(
        self,
        on_mic_chunk: Callable[[np.ndarray], None] | None = None,
        on_barge_in: Callable[[], None] | None = None,
        on_output_level: Callable[[float], None] | None = None,
        playback_rate: int = RATE,
    ):
        """on_mic_chunk(frame16k mono float32) → para wake word / STT.
        on_barge_in() → se llama cuando el usuario interrumpe la voz.
        on_output_level(rms 0..1) → para animar la línea de voz en el HUD."""
        self.on_mic_chunk = on_mic_chunk
        self.on_barge_in = on_barge_in
        self.on_output_level = on_output_level
        self.playback_rate = playback_rate

        self._out = queue.Queue()  # bytes/chunks de audio float32
        self._playing = threading.Event()
        self._istream: sd.InputStream | None = None
        self._ostream: sd.OutputStream | None = None
        self._recording = threading.Event()
        self._record_buf: list[np.ndarray] = []
        self._barrier_thread: threading.Thread | None = None
        self._barge_threshold = 0.012
        self._lock = threading.Lock()
        self._gain = 1.0
        self._music_active = False
        self._music_volume = 0.4
        self._ww_history: list[np.ndarray] = []
        self._mic_preroll = deque(maxlen=12)
        self._rms_buffer: list[float] = []
        self._latest_mic_rms = 0.0
        self._latest_mic_ts = 0.0
        self._mic_revision = 0
        self._barge_revision = 0
        self._barge_high_chunks = 0
        self._barge_cooldown_until = 0.0
        self._has_input = False
        self._has_output = False

    # ---------------- stream ----------------
    def start(self) -> bool:
        if not _HAS_SD:
            log.error("No hay sounddevice: el audio no está disponible.")
            return False
        if self._istream is not None or self._ostream is not None:
            return True
        in_dev, out_dev = _pick_devices()
        import sounddevice as sd

        # Un dispositivo puede desaparecer o quedar ocupado entre la prueba y
        # la apertura real. Conserva el lado que sí funcione: la salida TTS no
        # debe perderse porque haya fallado el micrófono.
        if in_dev >= 0:
            try:
                self._istream = sd.InputStream(
                    samplerate=RATE,
                    channels=CHANNELS,
                    device=in_dev,
                    callback=self._in_callback,
                    blocksize=1600,
                    dtype="float32",
                )
                self._istream.start()
                self._has_input = True
            except Exception as e:
                log.warning(
                    "No pude abrir el micrófono %s; sigo solo con salida: %s", in_dev, e
                )
                if self._istream is not None:
                    try:
                        self._istream.close()
                    except Exception as _exc:
                        from errores import silenciado

                        silenciado(_exc, "voice/audio.py.modulo")
                self._istream = None
        if out_dev >= 0:
            try:
                self._ostream = sd.OutputStream(
                    samplerate=RATE,
                    channels=CHANNELS,
                    device=out_dev,
                    callback=self._out_callback,
                    blocksize=1600,
                    dtype="float32",
                )
                self._ostream.start()
                self._has_output = True
            except Exception as e:
                log.warning("No pude abrir el altavoz %s: %s", out_dev, e)
                if self._ostream is not None:
                    try:
                        self._ostream.close()
                    except Exception as _exc:
                        from errores import silenciado

                        silenciado(_exc, "voice/audio.py.modulo")
                self._ostream = None
        if not self._has_input and not self._has_output:
            log.error("No pude abrir ningún stream de audio.")
            return False
        if self._barrier_thread is None:
            self._barrier_thread = threading.Thread(
                target=self._playback_worker, daemon=True, name="audio-worker"
            )
            self._barrier_thread.start()
        mode = (
            "input+output"
            if self._has_input and self._has_output
            else "input-only"
            if self._has_input
            else "output-only"
        )
        log.info("Audio activo [%s]: micro=%s altavoz=%s", mode, in_dev, out_dev)
        return self._has_input or self._has_output

    def stop(self):
        for s in (self._istream, self._ostream):
            if s is not None:
                try:
                    s.stop()
                    s.close()
                except Exception as _exc:
                    from errores import silenciado

                    silenciado(_exc, "voice/audio.py.modulo")
        self._istream = self._ostream = None
        self._has_input = self._has_output = False

    def reabrir(self) -> bool:
        """Relee los dispositivos y vuelve a abrir el audio."""
        self.stop()
        self.stop_playback(emit=False)
        if _HAS_SD:
            sd._terminate()
            sd._initialize()
        return self.start()

    # ---------- capability ----------
    @property
    def has_input(self) -> bool:
        return self._has_input

    @property
    def has_output(self) -> bool:
        return self._has_output

    @property
    def is_active(self) -> bool:
        """True si al menos la salida funciona."""
        return self._has_output

    def _in_callback(self, indata, frames, time_info, status):
        mic = indata[:, 0].copy()
        self._latest_mic_rms = float(np.sqrt(np.mean(mic * mic))) if len(mic) else 0.0
        self._latest_mic_ts = time.monotonic()
        self._mic_revision += 1
        # Wake word siempre escuchando: se acumula y el worker lo procesa fuera
        # del callback de audio (tiempo real) para no bloquear el stream.
        self._mic_preroll.append(mic)
        if self.on_mic_chunk:
            self._ww_history.append(mic)
            if len(self._ww_history) > 40:  # ~4 s de contexto máximo
                self._ww_history.pop(0)
        # para STT se graba aquí:
        if self._recording.is_set():
            self._record_buf.append(mic)

    def _out_callback(self, outdata, frames, time_info, status):
        out = np.zeros(frames, dtype="float32")
        try:
            if not self._out.empty():
                src = self._out.get_nowait()
                n = min(len(src), frames)
                out[:n] = src[:n]
                if len(src) > frames:
                    self._out.put_nowait(src[frames:])
                self._playing.set()
            elif self._playing.is_set() and self._out.empty():
                self._playing.clear()
        except Exception as _exc:
            from errores import silenciado

            silenciado(_exc, "voice/audio.py.modulo")
        out *= float(self._gain)
        out = np.clip(out, -1.0, 1.0)
        rms = float((np.abs(out) ** 2).mean() ** 0.5) if len(out) else 0.0
        if self.on_output_level:
            self.on_output_level(min(1.0, float(rms)))
        outdata[:] = out.reshape(-1, 1)

    # ---------------- reproducción ----------------
    def _playback_worker(self):
        # Espera adaptativa. El bucle daba 50 vueltas por segundo las 24 horas
        # del dia aunque no hubiera micro ni sonido: trabajo de CPU para nada.
        # Ahora va a 100 ms cuando no hay nada que mirar y vuelve a 20 ms en
        # cuanto hay algo. Con el micro ABIERTO se mantiene el ritmo corto
        # siempre (no solo cuando hay muestras pendientes): si se dependiera
        # de `_ww_history`, justo despues de vaciarlo el bucle se frenaria y
        # la palabra clave responderia hasta 100 ms mas tarde.
        while True:
            micro_o_sonido = self._istream is not None or self._playing.is_set()
            if micro_o_sonido or self._ww_history:
                time.sleep(0.02)
            else:
                time.sleep(0.1)
            # Wake word: alimentar el detector con el audio acumulado.
            try:
                if self.on_mic_chunk and self._ww_history:
                    batch = []
                    ww_len = 0
                    while self._ww_history:
                        batch.append(self._ww_history[0])
                        self._ww_history.pop(0)
                        ww_len += len(batch[-1])
                    self.on_mic_chunk(np.concatenate(batch))
            except Exception as e:
                log.debug("ww worker: %s", e)
            # barge-in: mientras haya salida, vigilar mic
            if (
                self._playing.is_set()
                and self.on_barge_in
                and time.monotonic() >= self._barge_cooldown_until
            ):
                try:
                    # Solo juzgar muestras nuevas; repetir el RMS de una frase
                    # recién grabada provocaba cortes falsos al empezar el TTS.
                    if self._mic_revision != self._barge_revision:
                        self._barge_revision = self._mic_revision
                        if self.last_mic_rms() > self._barge_threshold:
                            self._barge_high_chunks += 1
                        else:
                            self._barge_high_chunks = 0
                        if self._barge_high_chunks >= 2:
                            self._barge_high_chunks = 0
                            self._onsetting_barge_in()
                except Exception as _exc:
                    from errores import silenciado

                    silenciado(_exc, "voice/audio.py.modulo")

    def _onsetting_barge_in(self):
        log.info("Barge-in: usuario interrumpiendo.")
        self._barge_cooldown_until = time.monotonic() + 1.0
        self._barge_high_chunks = 0
        self.stop_playback(emit=False)
        if self.on_barge_in:
            try:
                self.on_barge_in()
            except Exception as _exc:
                from errores import silenciado

                silenciado(_exc, "voice/audio.py.modulo")

    def play_data(self, data: np.ndarray) -> None:
        """data float32 mono a playback_rate → se convierte a 16k y se encola."""
        arr = np.asarray(data, dtype="float32").reshape(-1)
        if self.playback_rate != RATE:
            arr = _resample_linear(arr, self.playback_rate, RATE)
        self._out.put_nowait(arr.astype("float32"))
        self._playing.set()

    def play_wav_file(self, path: str) -> bool:
        import wave

        try:
            with wave.open(path, "rb") as wf:
                sr = wf.getframerate()
                data = (
                    np.frombuffer(
                        wf.readframes(wf.getnframes()), dtype=np.int16
                    ).astype("float32")
                    / 32768.0
                )
            self.play_data(data if sr == RATE else _resample_linear(data, sr, RATE))
            return True
        except Exception as e:
            log.warning("No pude reproducir %s: %s", path, e)
            return False

    def play_mp3_file(self, path: str, volume: float = 1.0) -> bool:
        """Decodifica mp3 (miniaudio) y encola con volumen (para ducking)."""
        try:
            import miniaudio

            decoded = miniaudio.decode_file(path)
            if decoded.sample_width == 2:
                data = (
                    np.frombuffer(decoded.samples, dtype=np.int16).astype("float32")
                    / 32768.0
                )
            else:
                data = np.frombuffer(decoded.samples, dtype=np.float32)
            if decoded.nchannels > 1:
                data = data.reshape(-1, decoded.nchannels).mean(axis=1)
            data = data * float(volume)
            self.play_data(data)
            return True
        except Exception as e:
            log.warning("mp3 play falló (%s); intento wav", e)
            return False

    def stop_playback(self, emit: bool = True) -> None:
        self._playing.clear()
        while not self._out.empty():
            try:
                self._out.get_nowait()
            except Exception:
                break
        if emit and self.on_output_level:
            self.on_output_level(0.0)

    def set_music_volume(self, volume: float) -> None:
        """Ducking: ajusta el gain del audio en curso cuando hay música de fondo."""
        self._music_volume = max(0.0, min(1.0, volume))
        if self._music_active:
            self._gain = self._music_volume

    def set_gain(self, gain: float) -> None:
        """Gain global aplicado a la salida. Si la música está activa, el gain
        real se compone con el nivel de la música (ducking)."""
        self._gain = float(gain)
        self._apply_music_gain()

    def music_active(self) -> bool:
        return self._music_active

    def set_music_active(self, active: bool) -> None:
        self._music_active = bool(active)
        self._apply_music_gain()

    def _apply_music_gain(self) -> None:
        """Componer gain: cuando hay música de fondo, todo el stream pasa por
        el nivel de la música salvo que JARVIS esté hablando (ducking)."""
        if self._music_active and not self._playing.is_set():
            self._gain = self._music_volume

    def speaking(self) -> bool:
        return self._playing.is_set()

    # ---------------- micrófono ----------------
    def last_mic_rms(self) -> float:
        # No usar _record_buf: contiene la última frase completa y su último
        # fragmento podía interrumpir el audio recién encolado como si fuera voz.
        if time.monotonic() - self._latest_mic_ts > 0.5:
            return 0.0
        return self._latest_mic_rms

    def begin_recording(self, preroll: bool = False) -> None:
        self._record_buf = list(self._mic_preroll.copy()) if preroll else []
        self._recording.set()

    def end_recording(self) -> np.ndarray:
        self._recording.clear()
        if not self._record_buf:
            return np.zeros(0, dtype="float32")
        return np.concatenate(self._record_buf).astype("float32")

    def is_recording(self) -> bool:
        return self._recording.is_set()


def _resample_linear(data: np.ndarray, from_rate: int, to_rate: int) -> np.ndarray:
    if from_rate == to_rate or len(data) == 0:
        return data.astype("float32")
    n_out = int(len(data) * to_rate / from_rate)
    x = np.linspace(0, len(data) - 1, n_out)
    return np.interp(x, np.arange(len(data)), data).astype("float32")


_engine: AudioEngine | None = None


def get_engine(**kwargs) -> AudioEngine:
    global _engine
    if _engine is None:
        _engine = AudioEngine(**kwargs)
    return _engine
