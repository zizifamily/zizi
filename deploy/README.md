# Installing Zizi on another Mac

Everything a family owns lives in one data folder (`ZIZI_DATA`, by default `data/` beside
the code): the database, credentials, photos, certificates, voices. The code, these
templates and the Ollama Modelfiles (`ollama/`) are the same for every family.

- `launchd/*.plist.in` – the five services (Ollama, Hermes gateway, the app, offline
  Wikipedia, its nightly update). `python deploy/render.py OUT_DIR` fills them for this
  machine; copy the results to `/Library/LaunchDaemons` (administrator) and load them.
- `hermes/zizi.yaml` – the keys Zizi needs in Hermes' `config.yaml`; `hermes/SOUL.md` – the
  persona (no family data in it).
- HTTPS for the microphone: put the address in `$ZIZI_DATA/tls/domain` and run
  `python -m zizi_app.tls`, which asks for the DNS provider (any lego knows) and its keys.
  Families without a domain get one on zizifamily.com instead: create the family
  (`POST https://api.zizifamily.com/v1/families`, our admin token) and run
  `python -m zizi_app.family_address` with its name and token. No DNS keys are needed.
- Access from outside (paid): frpc in `$ZIZI_TOOLS/frp/current/` (same release as the relay,
  `service/relay.py`), then `POST /v1/families/<name> {"outside": true}`. The app connects to
  the relay by itself and points the family's main name there; `doma.<name>` stays home.

Still to come: the installer that does these steps, and the setup wizard in the app.
