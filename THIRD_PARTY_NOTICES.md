# Third-party software, models and data

Zizi itself is free software under the GNU GPL v3 (see LICENSE). It builds on the work below.
Nothing here is bundled in this repository: the installer downloads each part from its
own source onto the family's Mac, under that part's own licence.

## Programs

| Part | Licence | Source |
|---|---|---|
| Hermes Agent (Nous Research) | MIT | https://github.com/NousResearch/hermes-agent |
| Ollama | MIT | https://github.com/ollama/ollama |
| uv (Astral) | MIT or Apache-2.0 | https://github.com/astral-sh/uv |
| Python | PSF License | https://www.python.org |
| frp (access from outside, optional) | Apache-2.0 | https://github.com/fatedier/frp |
| lego (https certificates) | MIT | https://github.com/go-acme/lego |
| Home Assistant (optional) | Apache-2.0 | https://www.home-assistant.io |
| FFmpeg (Hermes' copy, voice) | LGPL-2.1+ / GPL-2+ | https://ffmpeg.org |

## Python libraries (requirements.txt)

| Library | Licence |
|---|---|
| aiohttp | Apache-2.0 AND MIT |
| PyYAML | MIT |
| numpy | BSD-3-Clause (and bundled 0BSD, MIT, Zlib parts) |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| pywebpush | MPL-2.0 |
| pypdf | BSD-3-Clause |
| libzim (openZIM) | GPL-3.0-or-later |
| edupage-api (unofficial EduPage client) | GPL-3.0-or-later |
| tinytuya | MIT |
| mlx-whisper (Apple MLX examples) | MIT |
| piper-tts | GPL-3.0-or-later |

## Models

| Model | Licence | Source |
|---|---|---|
| Qwen4 35B-A3B (main model) | Apache-2.0 | Ollama library `qwen4` |
| Qwen3.5 4B (side jobs) | Apache-2.0 | Ollama library `qwen3.5` |
| Whisper large-v3 (speech recognition) | MIT | OpenAI, via mlx-community/whisper-large-v3-mlx |
| whisper-large-v3-sk (Slovak speech, NaiveNeuron) | MIT | https://huggingface.co/NaiveNeuron/whisper-large-v3-sk |
| Piper voice sk_SK-lili-medium | model MIT; dataset CC0 | https://huggingface.co/rhasspy/piper-voices |
| Piper voice cs_CZ-jirka-medium | model MIT; dataset CC0 | https://huggingface.co/rhasspy/piper-voices |
| Piper voice en_US-lessac-medium | model MIT; dataset Blizzard 2013 Lessac licence (non-commercial research) | https://huggingface.co/rhasspy/piper-voices |
| WeSpeaker ResNet34 VoxCeleb (speaker check, ONNX, 26 MB) | WeSpeaker Apache-2.0; pretrained VoxCeleb model CC BY 4.0 | WeSpeaker, ONNX export from the k2-fsa/sherpa-onnx `speaker-recongition-models` release |

The English voice's training data is licensed for non-commercial use. Families use Zizi
privately; anyone redistributing Zizi commercially should choose another English voice.

## Data and services

| Data | Licence / terms | Source |
|---|---|---|
| Wikipedia (offline, Kiwix ZIM files) | CC BY-SA 4.0 | https://download.kiwix.org |
| Health and home collections (mdwiki, WikEM, MedlinePlus, CDC, Appropedia, Energypedia, iFixit, Stack Exchange sites, …) | each collection's own licence, mostly CC BY-SA; iFixit CC BY-NC-SA; US government works public domain | https://library.kiwix.org |
| Weather and place search | Open-Meteo, CC BY 4.0 ("Weather data by Open-Meteo.com") | https://open-meteo.com |
| School holidays and public holidays | OpenHolidays API, ODbL | https://www.openholidaysapi.org |
| Live Wikipedia lookups | CC BY-SA 4.0 | https://www.wikipedia.org |

EduPage is a service of the family's school (asc Applied Software Consultants); Zizi reads
it with the parent's own login through the unofficial edupage-api library and is not
affiliated with or endorsed by EduPage.
