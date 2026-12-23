"""Reconocimiento español local para activación y respaldo de dictado."""

import json
import re
import shutil
import threading
import time
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from config import DATA_DIR

MODEL_NAME = "vosk-model-small-es-0.42"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
WAKE_VARIANTS = ("jarvis", "jar vis", "jar bis", "jar jarvis")
_WAKE_CONFUSIONS = ("javier", "ya ves", "llaves")
_WAKE_PREFIX = re.compile(
    r"^\s*(?:(?:hey|oye)[\s,]+)?(?:jar jarvis|[jy][aá]r[ -]?[vbd]is)\b[\s,.:;!?¿¡-]*",
    re.IGNORECASE,
)
_lock = threading.Lock()
_model = None
_retry_after = 0.0


def pcm(audio):
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


def strip_wake_prefix(text):
    return _WAKE_PREFIX.sub("", text, count=1).strip()


def model():
    global _model, _retry_after
    with _lock:
        if _model is not None:
            return _model
        if time.monotonic() < _retry_after:
            raise RuntimeError("Modelo de voz local pendiente de reintento.")
        try:
            from vosk import Model, SetLogLevel

            SetLogLevel(-1)
            cache = DATA_DIR / "models"
            target = cache / MODEL_NAME
            if not (target / "am" / "final.mdl").is_file():
                cache.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=cache) as staging:
                    staging = Path(staging)
                    archive = staging / "model.zip"
                    with (
                        urllib.request.urlopen(MODEL_URL, timeout=30) as source,
                        archive.open("wb") as output,
                    ):
                        shutil.copyfileobj(source, output)
                    with ZipFile(archive) as zipped:
                        for member in zipped.namelist():
                            path = (staging / member).resolve()
                            if not path.is_relative_to(
                                staging
                            ) or not path.is_relative_to(staging / MODEL_NAME):
                                raise ValueError("Ruta inesperada en el modelo Vosk.")
                        zipped.extractall(staging)
                    if not (staging / MODEL_NAME / "am" / "final.mdl").is_file():
                        raise ValueError("El modelo Vosk está incompleto.")
                    (staging / MODEL_NAME).rename(target)
            _model = Model(str(target))
        except Exception:
            _retry_after = time.monotonic() + 60
            raise
        return _model


class JarvisDetector:
    def __init__(self):
        from vosk import KaldiRecognizer

        self.recognizer = KaldiRecognizer(
            model(), 16000, json.dumps([*WAKE_VARIANTS, *_WAKE_CONFUSIONS, "[unk]"])
        )
        self._partial_samples = 0

    def reset(self):
        self.recognizer.Reset()
        self._partial_samples = 0

    def feed(self, audio):
        finished = self.recognizer.AcceptWaveform(pcm(audio))
        result = (
            self.recognizer.Result() if finished else self.recognizer.PartialResult()
        )
        phrase = json.loads(result).get("text" if finished else "partial", "")
        wake = any(
            phrase == alias or phrase.startswith(alias + " ") for alias in WAKE_VARIANTS
        )
        if finished or not wake:
            self._partial_samples = 0
            return finished and wake
        self._partial_samples += min(len(audio), 1600)
        return self._partial_samples >= 2400


def transcribe(audio):
    from vosk import KaldiRecognizer

    recognizer = KaldiRecognizer(model(), 16000)
    recognizer.AcceptWaveform(pcm(audio))
    return json.loads(recognizer.FinalResult()).get("text", "").strip()
