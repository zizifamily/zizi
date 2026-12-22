"""Speech in and out, entirely on this Mac: Whisper listens, Piper speaks (Lili in Slovak)."""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import threading
import urllib.request
import wave
from pathlib import Path

import numpy as np

from zizi_core.locale import DEFAULT, LANGS
from zizi_core.paths import DATA, TOOLS

# Slovak fine-tune of the full large-v3 (NaiveNeuron/whisper-large-v3-sk, MIT, trained on
# Slovak parliament speech), converted to MLX with mlx-examples whisper/convert.py and the
# weights file named weights.safetensors. On the family's own recordings it got all ten right
# where stock large-v3 heard "Nazetra", "Kým máš model?" and "Röpschovskej kúpalni"; same speed.
# Without it, stock large-v3 (not turbo: its pruned decoder misheard short phone sentences).
WHISPER_SK = TOOLS / "whisper" / "large-v3-sk"
WHISPER_STOCK = "mlx-community/whisper-large-v3-mlx"
VOICES = DATA / "voices"
VOICE_PATH = VOICES / "sk_SK-lili-medium.onnx"
PIPER_VOICES = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
RATE = 16000
MAX_SECONDS = 60
MIN_SECONDS = 0.4

# Markdown and emoji the model may still produce would be read out literally.
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MARKUP_RE = re.compile(r"[*_#`>|~]+")
# Photo and attachment links the app shows as pictures or buttons: never read them aloud.
# Their label in any language ("Fotky:", "Photos:", "Фото:") goes with them: one word and a colon.
_PATH_RE = re.compile(r"(?:\b[^\W\d_]{2,20}\s*:\s*)?/(?:dom/foto|pr[ií]loha)/\d+[,;]?\s*", re.IGNORECASE)
_BULLET_RE = re.compile(r"^\s*(?:[-•]|\d+\.)\s+", re.MULTILINE)
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿️]")
_SENTENCE_RE = re.compile(r"(?<=[.!?…“\"])\s+")
_WORD_RE = re.compile(r"\w+")
_TAIL_RE = re.compile(r"(?<=[.!?…])[.“\"„]+$")   # '.“.“.' after a sentence


def whisper_model(lang: str = DEFAULT) -> str:
    """The Slovak fine-tune for Slovak; stock large-v3 knows every other language."""
    return str(WHISPER_SK) if lang == "sk" and (WHISPER_SK / "weights.safetensors").exists() else WHISPER_STOCK


def voice_path(lang: str, voice: str | None = None) -> Path:
    """*voice* (a Piper voice name) or else the language's default voice."""
    return VOICES / f"{voice or LANGS.get(lang, LANGS[DEFAULT])['voice']}.onnx"


def ensure_voice(lang: str, voice: str | None = None) -> Path:
    """The Piper voice, downloaded from the Piper voices collection the first time."""
    path = voice_path(lang, voice)
    if path.exists() and path.with_suffix(".onnx.json").exists():
        return path
    name = path.name.removesuffix(".onnx")             # sk_SK-lili-medium
    locale, speaker, quality = name.split("-")
    base = f"{PIPER_VOICES}/{locale.split('_')[0]}/{locale}/{speaker}/{quality}/{name}"
    VOICES.mkdir(parents=True, exist_ok=True)
    for suffix in (".onnx.json", ".onnx"):
        part = path.with_name(name + suffix + ".part")
        request = urllib.request.Request(base + suffix, headers={"User-Agent": "zizi"})
        with urllib.request.urlopen(request, timeout=300) as resp, open(part, "wb") as out:
            shutil.copyfileobj(resp, out)
        part.replace(path.with_name(name + suffix))
    return path


def without_repeats(text: str) -> str:
    """Whisper sometimes loops on a short recording and writes the same sentence again and
    again, with small changes in case, quotes or a dropped first word; keep it once."""
    kept: list[tuple[str, str]] = []
    for sentence in _SENTENCE_RE.split(text):
        words = " ".join(_WORD_RE.findall(sentence.casefold()))
        if not words:
            continue   # stray quotes and dots left by the loop
        if any(words == seen or (words.count(" ") >= 2 and f" {words} " in f" {seen} ") for _, seen in kept):
            continue
        kept.append((_TAIL_RE.sub("", sentence.strip()), words))
    # A loop stops where Whisper runs out of tokens, often mid-sentence.
    if (len(kept) > 1 and not kept[-1][0].endswith((".", "!", "?", "…"))
            and any(seen.startswith(kept[-1][1]) for _, seen in kept[:-1])):
        kept.pop()
    text = " ".join(sentence for sentence, _ in kept)
    return text[1:] if text.startswith("„") and "“" not in text else text


class VoiceError(Exception):
    """Speech could not be processed; the message is safe to show the user."""


def decode(audio: bytes, ffmpeg: str | None = None) -> np.ndarray:
    """16 kHz mono samples (-1…1) of a recording in any format the browser produces
    (webm/opus, mp4/aac, wav), at most MAX_SECONDS."""
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        raise VoiceError("Na Mac mini chýba ffmpeg, hlas zatiaľ nefunguje.")
    result = subprocess.run(
        [ffmpeg, "-nostdin", "-loglevel", "error", "-i", "pipe:0", "-t", str(MAX_SECONDS),
         "-f", "s16le", "-ac", "1", "-ar", str(RATE), "pipe:1"],
        input=audio, capture_output=True, timeout=30)
    if result.returncode != 0:
        raise VoiceError("Nahrávke som nerozumela, skús to prosím znova.")
    return np.frombuffer(result.stdout, np.int16).astype(np.float32) / 32768


class Voice:
    def __init__(self) -> None:
        # MLX and ONNX each want one caller at a time; a family produces little parallel speech.
        self._lock = threading.Lock()
        self._piper: dict[str, object] = {}   # voice name → loaded voice
        self._ffmpeg = shutil.which("ffmpeg")

    def warm_up(self) -> None:
        """Load both models now so the first question is not slow."""
        self.transcribe_pcm(np.zeros(RATE, dtype=np.float32))
        self.speak("Ahoj.")

    def transcribe(self, audio: bytes, names: list[str] = (), lang: str = DEFAULT) -> str:
        """Text of a recording in any format the browser produces (webm/opus, mp4/aac, wav).
        *names* (the family's) are given to Whisper as a hint: they spell names right and
        keep it from looping on short sentences."""
        pcm = decode(audio, self._ffmpeg)
        if len(pcm) < MIN_SECONDS * RATE:
            return ""
        return self.transcribe_pcm(pcm, names, lang)

    def transcribe_pcm(self, pcm: np.ndarray, names: list[str] = (), lang: str = DEFAULT) -> str:
        import mlx_whisper
        hint = ", ".join(["Zizi", *names]) + "." if names else None
        with self._lock:
            # Temperature 0 only: the fallback to higher temperatures took 15 s on a looping
            # recording and then wrote nonsense.
            result = mlx_whisper.transcribe(pcm, path_or_hf_repo=whisper_model(lang), language=lang,
                                            condition_on_previous_text=False, temperature=0.0,
                                            initial_prompt=hint)
        return without_repeats(result["text"].strip())

    def speak(self, text: str, lang: str = DEFAULT, voice: str | None = None) -> bytes:
        """WAV audio of *text* in *voice*, else the language's default voice (Lili in Slovak)."""
        text = speakable(text, lang)
        buf = io.BytesIO()
        path = VOICE_PATH if lang == DEFAULT and not voice else ensure_voice(lang, voice)
        name = path.name.removesuffix(".onnx")
        with self._lock:
            if name not in self._piper:
                from piper_tts import PiperVoice
                self._piper[name] = PiperVoice.load(str(path))
            with wave.open(buf, "wb") as out:
                self._piper[name].synthesize_wav(text or "…", out)
        return buf.getvalue()


# Piper reads "14.01." as two numbers and "°C" as letters: say them in words.
_MONTHS = {
    "sk": "januára februára marca apríla mája júna júla augusta septembra októbra novembra decembra",
    "cs": "ledna února března dubna května června července srpna září října listopadu prosince",
    "pl": "stycznia lutego marca kwietnia maja czerwca lipca sierpnia września października listopada grudnia",
    "hu": "január február március április május június július augusztus szeptember október november december",
    "de": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember",
    "en": "January February March April May June July August September October November December",
    "ro": "ianuarie februarie martie aprilie mai iunie iulie august septembrie octombrie noiembrie decembrie",
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre",
    "nl": "januari februari maart april mei juni juli augustus september oktober november december",
    "pt": "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro",
    "it": "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
    "uk": "січня лютого березня квітня травня червня липня серпня вересня жовтня листопада грудня",
    "sl": "januarja februarja marca aprila maja junija julija avgusta septembra oktobra novembra decembra",
}
_DEGREES = {"sk": "stupňov", "cs": "stupňů", "pl": "stopni", "hu": "fok", "de": "Grad", "en": "degrees",
            "ro": "grade", "es": "grados", "nl": "graden", "pt": "graus", "it": "gradi", "uk": "градусів",
            "sl": "stopinj"}
_DATE_RE = re.compile(r"(?<![\d.])(\d{1,2})\.\s?(\d{1,2})\.(?:\s?(\d{4})\b)?(?![\d.])")
_DEGREES_RE = re.compile(r"\s?°\s?C\b")


def _date(match: re.Match, lang: str) -> str:
    day, month, year = int(match[1]), int(match[2]), match[3]
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return match[0]
    name = _MONTHS[lang].split()[month - 1]
    if lang == "hu":
        said = f"{name} {day}."
        return f"{year}. {said}" if year else said
    said = {"sk": f"{day}. {name}", "cs": f"{day}. {name}", "de": f"{day}. {name}", "sl": f"{day}. {name}",
            "es": f"{day} de {name}", "pt": f"{day} de {name}"}.get(lang, f"{day} {name}")
    if year:
        said += f" de {year}" if lang in ("es", "pt") else f" {year}"
    return said


def spoken_numbers(text: str, lang: str) -> str:
    """Dates and temperatures as a voice says them in *lang* ("14.01." → "14. januára")."""
    if lang not in _MONTHS:
        return text
    text = _DATE_RE.sub(lambda m: _date(m, lang), text)
    return _DEGREES_RE.sub(f" {_DEGREES[lang]}", text)


def speakable(text: str, lang: str = "") -> str:
    text = spoken_numbers(text, lang) if lang else text
    text = _PATH_RE.sub(" ", _LINK_RE.sub(r"\1", text))
    text = _BULLET_RE.sub("", text)
    text = _EMOJI_RE.sub("", _MARKUP_RE.sub("", text))
    return " ".join(text.split())
