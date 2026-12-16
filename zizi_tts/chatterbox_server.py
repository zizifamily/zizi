"""Chatterbox Slovak as a local speech service for the Zizi app (trial voice).

Runs in its own environment (~/opt/tts-trials/.venv: torch, chatterbox-tts), keeps the
model loaded and the voice prepared once, and answers POST /speak {"text": …} with WAV.
One sentence at a time: the GPU does one well, several at once only slower.

    PYTORCH_ENABLE_MPS_FALLBACK=1 ~/opt/tts-trials/.venv/bin/python -m zizi_tts.chatterbox_server
"""

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import perth
import torch
import torchaudio

if perth.PerthImplicitWatermarker is None:   # its optional dependency is missing; skip the watermark
    perth.PerthImplicitWatermarker = perth.DummyWatermarker

from chatterbox import mtl_tts  # noqa: E402
from chatterbox.mtl_tts import ChatterboxMultilingualTTS  # noqa: E402
from huggingface_hub import hf_hub_download  # noqa: E402
from safetensors.torch import load_file  # noqa: E402

PORT = 8772
REFERENCE = Path.home() / "opt" / "tts-trials" / "ref-lili.wav"   # Lili reading two sentences
MAX_CHARS = 400

mtl_tts.SUPPORTED_LANGUAGES.setdefault("sk", "Slovak")
_lock = threading.Lock()


def load() -> ChatterboxMultilingualTTS:
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model = ChatterboxMultilingualTTS.from_pretrained(device=device)
    state = load_file(hf_hub_download("pekiskol/chatterbox-tts-slovak", "t3_sk_v2.2.safetensors"), device="cpu")
    model.t3.load_state_dict(state, strict=True)
    model.t3.to(device).eval()
    model.prepare_conditionals(str(REFERENCE))
    model.generate("Ahoj.", language_id="sk")   # the first sentence is slow; get it over with
    return model


MODEL = load()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/speak":
            return self.send_error(404)
        try:
            text = str(json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))["text"])[:MAX_CHARS]
        except (ValueError, KeyError, TypeError):
            return self.send_error(400)
        started = time.monotonic()
        with _lock:
            wav = MODEL.generate(text.strip() or "…", language_id="sk")
        buf = io.BytesIO()
        torchaudio.save(buf, wav.cpu(), MODEL.sr, format="wav")
        body = buf.getvalue()
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        print(f"{time.monotonic() - started:.1f}s {len(text)} chars", flush=True)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"Chatterbox ready on 127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
