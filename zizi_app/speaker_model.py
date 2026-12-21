"""A voice fingerprint (speaker embedding) of a recording, computed on this Mac.

The model is WeSpeaker's ResNet34 trained on VoxCeleb (about 26 MB, ONNX, run by onnxruntime,
which Piper already brings). It sits beside Whisper in the tools folder, not in the family's
data: it is the same file for every family. install.sh downloads it; without it the speaker
check stays off (zizi_core.speaker).

Features are Kaldi-style log mel filterbanks (80 bins, 25 ms frames every 10 ms, Hamming
window), computed here with numpy, minus their mean over the recording, as WeSpeaker does.
"""

from __future__ import annotations

import hashlib
import shutil
import threading
import urllib.request
from pathlib import Path

import numpy as np

from zizi_core.paths import TOOLS

MODEL_NAME = "wespeaker_en_voxceleb_resnet34.onnx"
MODEL_PATH = TOOLS / "speaker" / MODEL_NAME
MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
             + MODEL_NAME)
MODEL_SHA256 = "6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8"

RATE = 16000
_FRAME, _SHIFT, _FFT, _MELS = 400, 160, 512, 80
_VOICED_DB = 30   # frames this far below the loudest one are pauses, not speech


def available(path: Path = MODEL_PATH) -> bool:
    return path.exists()


def download(path: Path = MODEL_PATH) -> Path:
    """The model, downloaded once and checked against its known checksum."""
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    request = urllib.request.Request(MODEL_URL, headers={"User-Agent": "zizi"})
    with urllib.request.urlopen(request, timeout=300) as resp, open(part, "wb") as out:
        shutil.copyfileobj(resp, out)
    digest = hashlib.sha256(part.read_bytes()).hexdigest()
    if digest != MODEL_SHA256:
        part.unlink()
        raise RuntimeError("speaker model: checksum mismatch")
    part.replace(path)
    return path


def _mel_banks() -> np.ndarray:
    """Kaldi's triangular mel filters (20 Hz up to Nyquist) over the FFT bins."""
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)   # noqa: E731
    low, high = mel(20.0), mel(RATE / 2)
    centers = np.linspace(low, high, _MELS + 2)
    bins = mel(np.arange(_FFT // 2) * RATE / _FFT)
    banks = np.zeros((_MELS, _FFT // 2 + 1), dtype=np.float32)
    for m in range(_MELS):
        left, center, right = centers[m], centers[m + 1], centers[m + 2]
        up = (bins - left) / (center - left)
        down = (right - bins) / (right - center)
        banks[m, :_FFT // 2] = np.maximum(0.0, np.minimum(up, down))
    return banks


_BANKS = _mel_banks()
_WINDOW = np.hamming(_FRAME).astype(np.float32)


def _frames(pcm: np.ndarray) -> np.ndarray:
    count = 1 + (len(pcm) - _FRAME) // _SHIFT
    index = np.arange(_FRAME)[None, :] + _SHIFT * np.arange(count)[:, None]
    return pcm[index]


def fbank(pcm: np.ndarray) -> np.ndarray:
    """(frames, 80) log mel energies of 16 kHz mono float samples in -1…1, mean removed."""
    frames = _frames(pcm.astype(np.float32) * 32768.0)   # Kaldi works on the 16-bit scale
    frames = frames - frames.mean(axis=1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * (1 - 0.97), frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1)
    spectrum = np.abs(np.fft.rfft(frames * _WINDOW, n=_FFT)) ** 2
    feats = np.log(np.maximum(spectrum @ _BANKS.T, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0, keepdims=True)).astype(np.float32)


def voiced(pcm: np.ndarray) -> np.ndarray:
    """The recording without its pauses: frames within _VOICED_DB of the loudest one."""
    if len(pcm) < _FRAME:
        return pcm[:0]
    frames = _frames(pcm)
    energy = 10 * np.log10(np.maximum((frames ** 2).mean(axis=1), 1e-10))
    keep = energy > max(energy.max() - _VOICED_DB, -60)   # -60 dB: digital silence is never speech
    if not keep.any():
        return pcm[:0]
    return np.concatenate([pcm[i * _SHIFT:i * _SHIFT + _SHIFT] for i in np.flatnonzero(keep)])


class SpeakerModel:
    """Loaded on first use; one caller at a time, like the other models."""

    def __init__(self, path: Path = MODEL_PATH) -> None:
        self.path = path
        self._session = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        return available(self.path)

    def embed(self, pcm: np.ndarray) -> list[float]:
        """The fingerprint of a recording's speech (16 kHz mono floats), unit length."""
        speech = voiced(pcm)
        if len(speech) < _FRAME * 2:
            raise ValueError("too little speech")
        feats = fbank(speech)[None, :, :]
        with self._lock:
            if self._session is None:
                import onnxruntime
                self._session = onnxruntime.InferenceSession(str(self.path), providers=["CPUExecutionProvider"])
            name = self._session.get_inputs()[0].name
            out = self._session.run(None, {name: feats})[0][0]
        out = np.asarray(out, dtype=np.float64)
        return (out / (np.linalg.norm(out) or 1.0)).tolist()

    @staticmethod
    def seconds(pcm: np.ndarray) -> float:
        """How much of a recording is speech."""
        return len(voiced(pcm)) / RATE
