# Zizi

**Make family life easier, safer and more connected, while keeping it private.**

Zizi is a free, offline family assistant that lives on a Mac at home: school (EduPage), family
calendar, contacts, a home guide with photos, heating via Home Assistant, an emergency handbook,
offline Wikipedia, voice in Slovak, Czech and English. The language model runs on the Mac; nothing
about the family goes to a cloud. Beta.

Install on a Mac with Apple silicon (64 GB recommended, macOS 15+):

```
curl -fsSL https://zizifamily.com/install.sh | bash
```

🌐 [zizifamily.com](https://zizifamily.com) · 💬 [Discord](https://zizifamily.com/discord) ·
🗨️ [Discussions](https://github.com/zizifamily/zizi/discussions) · ☕ [Ko-fi](https://ko-fi.com/zizifamily) ·
✉️ hello@zizifamily.com · License: GPL-3.0

---

## Pre vývojárov (po slovensky)

### Zizi Core

Rodinná pamäť pre Zizi: lokálna SQLite databáza s členmi rodiny, identitami a oprávneniami.
Nezávisí od Hermes. `hermes_plugin/` je len tenký adaptér.

## Štruktúra

| Cesta | Čo obsahuje |
|---|---|
| `zizi_core/db.py` | schéma a migrácie (`PRAGMA user_version`) |
| `zizi_core/identity.py` | identita z kanála → člen rodiny + istota (`high` / `medium`) |
| `zizi_core/memory.py` | remember / find / update / forget, oprávnenia v SQL, audit |
| `zizi_core/commands.py` | deterministické rozpoznanie „Zapamätaj si…“ a „Vymaž…“ |
| `zizi_core/admin.py` | správa členov a identít z príkazového riadku |
| `zizi_core/importer.py` | importné balíky: kontrola, prehľad na schválenie, import (ostrý iba s `--yes`) |
| `zizi_core/devices.py` | spárovanie zariadení appky jednorazovým kódom od rodiča, tokeny zariadení |
| `zizi_app/` | appka Zizi (PWA): server, chat cez Hermes API server, hlas (Whisper + Piper Lili) |
| `hermes_plugin/` | memory provider pre Hermes (`memory.provider: zizi`) |
| `data/zizi.db` | databáza (nie je v gite) |
| `data/sources/`, `data/import/` | podklady o rodine a importné balíky (nie sú v gite) |

## Pravidlá oprávnení

- Zdieľané fakty vidia všetci rozpoznaní členovia rodiny.
- Súkromný fakt vidí jeho vlastník a pri dieťati aj rodičia. Súrodenci ho nevidia.
- Pri strednej istote (iba hlas alebo iba tvár) vidí člen len zdieľané fakty a nič nemení.
- Nerozpoznaná identita nemá prístup k ničomu.
- Fakt môže zmeniť alebo zmazať autor, vlastník alebo rodič, a to iba pri vysokej istote.
- Mazanie je mäkké. Každá úprava si ponecháva históriu a každá operácia ide do `audit_log`.

## Import údajov o rodine

Každý záznam nesie zdroj, stav overenia (`USER_PROVIDED_UNVERIFIED`, `OWNER_CONFIRMED`,
`PUBLIC_VERIFIED` iba so zdrojom URL), dátum zmeny a viditeľnosť. Záznam o tom, kto import
schvaľuje, sa stane `OWNER_CONFIRMED`; ostatné zostávajú neoverené, kým ich vlastník nepotvrdí.
Položky v `import_review` sa importujú iba po výslovnom `--approve`, inak čakajú v tabuľke `import_review`.

```sh
$PY -m zizi_core.importer check  data/import/BALIK.json
$PY -m zizi_core.importer review data/import/BALIK.json
$PY -m zizi_core.importer apply  data/import/BALIK.json --as cli:"$(whoami)" [--approve R1,R2] [--reject A3]
$PY -m zizi_core.importer decide BALIK --as cli:"$(whoami)" --approve R1 [--reject R2]   # čakajúce položky neskôr
# bez --yes ide všetko iba do kópie v pamäti; ostrý zápis pridá --yes
```

## Inštalácia do Hermes

```sh
ln -s ~/Projects/zizi/hermes_plugin ~/.hermes/plugins/zizi
# config.yaml: memory.provider: zizi, memory_enabled: false, user_profile_enabled: false
PY=~/.hermes/tools/python-3.14.7+20260901-darwin-arm64/bin/python3
$PY -m zizi_core.admin add-member Peter parent
$PY -m zizi_core.admin link Peter cli "$(whoami)"
```

## Appka Zizi

Prehliadač hovorí iba so serverom `zizi_app`. Server vie, kto hovorí, podľa cookie
spárovaného zariadenia. Hermes volá cez jeho API server s hlavičkou
`X-Hermes-Session-Key: zizi-app:<zariadenie>` a plugin ju preloží na člena rodiny.
Hermes túto hlavičku prijme iba spolu s tajným `API_SERVER_KEY`. Každý rozhovor má
vlastné `X-Hermes-Session-Id` viazané na zariadenie.

```sh
# jednorazovo: kľúč do data/app/hermes-api-key (600) a ten istý do ~/.hermes/.env ako API_SERVER_KEY,
# config.yaml: gateway.api_server (enabled, host 127.0.0.1, port 8642), platform_toolsets.api_server: [memory]
.venv/bin/python -m zizi_app --port 8770        # potrebuje ffmpeg v PATH
$PY -m zizi_core.admin pair Ema                  # kód na spárovanie telefónu (10 minút, raz)
$PY -m zizi_core.admin pair Jakub --room         # spoločné zariadenie: vidí iba zdieľané
$PY -m zizi_core.admin devices | revoke ID
```

Hlasové modely sú v `.venv` (nie v prostredí Hermes): `mlx-whisper`, `piper-tts`, hlas
`data/voices/sk_SK-lili-medium.onnx`.

## Testy

```sh
$PY -m unittest discover -s tests -t .   # jednotkové, syntetická rodina, DB v pamäti
tests/e2e_hermes.sh 10                   # cez skutočný Hermes + Ollama, kontroluje DB
```
