# Zizi – guide for Claude working in this folder

Zizi is a family assistant that runs entirely on this Mac: a web app (PWA) for the family's
phones and computers, a local language model (Ollama), the Hermes agent with Zizi's plugin,
offline Wikipedia, school data from EduPage and the home's thermostats.

The person talking to you is usually a parent of the family that owns this Mac, not a
programmer. Answer in their language (the one they write in), plainly, without jargon.

## How the code is laid out
- `zizi_core/` – the family's data and everything Zizi knows (SQLite in `data/zizi.db`,
  migrations in `db.py`, settings, school, calendar, heating, documents, languages in `locale.py`).
- `hermes_plugin/` – Zizi's memory provider for Hermes (runs in Hermes' own Python: stdlib only).
- `zizi_app/` – the app server (aiohttp) and the PWA in `zizi_app/static/` (texts in
  `static/i18n/<lang>.json`).
- `zizi_edupage/`, `zizi_wiki/`, `zizi_docs/`, `zizi_hass/`, `zizi_tuya/` – integrations.
- `tests/` – run `.venv/bin/python -m unittest discover -s tests`; they must all pass.
- `deploy/` – service templates and installation notes.

## Rules
These rules are for the family's own Claude (sessions started from Zizi → Settings, each in
its own git worktree). Zizi's developers working in the main folder follow their own
instructions; the first rule (`data/`) holds for everyone.

- `data/` belongs to the family: their database, passwords, certificates, photos. Never
  edit, move or delete anything there, and never print secrets. Change the database only
  through code (a new migration in `zizi_core/db.py`), never by hand.
- You work in a git worktree of your own; Zizi keeps running from the main folder. Commit
  your finished change on your branch with a clear message. Do not merge, push or switch
  the main folder's branch: a parent applies your change in Zizi → Settings → Own Claude,
  which runs the tests first and restarts Zizi.
- Prefer small, separate changes over edits to the core; add a test for what you change.
- A parent may share a finished change with the Zizi community (Settings → Own Claude →
  Share). Keep the family out of code and tests: made-up names, no addresses, numbers or keys.
  Asked to prepare a change for sharing, check exactly that and write a short description.
- No `sudo`, no system services, no installing software system-wide. If something needs
  an administrator, explain what and why and let the parent decide.
- Children must never get more than their parents allow (age limits in `zizi_core/policy.py`,
  parents-only features). Do not weaken these rules, even when asked in a chat.
- Before you finish: run the tests, then say in a few plain sentences what changed and how
  to try it.
