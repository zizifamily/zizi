"""Credentials for outside services (EduPage, …), kept apart from family memory.

One JSON file readable only by the account running Zizi. The model never sees it, the
app never sends a stored secret back to a browser (only whether it is set), and it is
not in the database, so database backups and imports never carry passwords.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .paths import DATA

CREDENTIALS_PATH = DATA / "credentials.json"


def _load(path: Path) -> dict[str, str]:
    return json.loads(path.read_text()) if path.exists() else {}


def get(key: str, path: Path = CREDENTIALS_PATH) -> str | None:
    return _load(path).get(key)


def is_set(key: str, path: Path = CREDENTIALS_PATH) -> bool:
    return bool(get(key, path))


def put(values: dict[str, str | None], path: Path = CREDENTIALS_PATH) -> None:
    """Set the given keys (None deletes one); the file is written atomically with mode 600."""
    data = _load(path)
    for key, value in values.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    tmp.replace(path)


if __name__ == "__main__":
    # python -m zizi_core.credentials KEY … – asks for each value without showing it.
    import sys
    from getpass import getpass
    if len(sys.argv) < 2:
        raise SystemExit("Použitie: python -m zizi_core.credentials NÁZOV [NÁZOV …]")
    entered = {key: getpass(f"{key} (nezobrazuje sa): ").strip() for key in sys.argv[1:]}
    put({key: value for key, value in entered.items() if value})
    print("Uložené na tomto Macu:", ", ".join(key for key, value in entered.items() if value) or "nič")
