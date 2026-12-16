"""Fit Hermes for Zizi after Hermes' own installer ran: python deploy/configure_hermes.py

- merges deploy/hermes/zizi.yaml into ~/.hermes/config.yaml (a copy of the old file is kept),
- puts the persona deploy/hermes/SOUL.md in place,
- links the family memory plugin (hermes_plugin) into ~/.hermes/plugins/zizi,
- makes the shared secret the app and Hermes' API server use (data/app/hermes-api-key and
  API_SERVER_KEY in ~/.hermes/.env), unless both already exist.
Running it again changes nothing that is already right.
"""

from __future__ import annotations

import os
import secrets
import shutil
import sys
from datetime import datetime
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CODE = HERE.parent
sys.path.insert(0, str(CODE))
from zizi_core.paths import DATA, HERMES_HOME  # noqa: E402


def merged(base: dict, ours: dict) -> dict:
    out = dict(base)
    for key, value in ours.items():
        out[key] = merged(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def configure(hermes: Path = HERMES_HOME, data: Path = DATA) -> list[str]:
    done = []
    hermes.mkdir(parents=True, exist_ok=True)
    config = hermes / "config.yaml"
    current = yaml.safe_load(config.read_text()) if config.exists() else {}
    wanted = merged(current or {}, yaml.safe_load((HERE / "hermes" / "zizi.yaml").read_text()))
    if wanted != current:
        if config.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            (hermes / "backups").mkdir(parents=True, exist_ok=True)
            shutil.copy2(config, hermes / "backups" / f"config-pred-zizi-{stamp}.yaml")
        config.write_text(yaml.safe_dump(wanted, allow_unicode=True, sort_keys=False))
        done.append("config.yaml")

    soul = hermes / "SOUL.md"
    if not soul.exists() or soul.read_text() != (HERE / "hermes" / "SOUL.md").read_text():
        shutil.copy2(HERE / "hermes" / "SOUL.md", soul)
        done.append("SOUL.md")

    plugin = hermes / "plugins" / "zizi"
    plugin.parent.mkdir(parents=True, exist_ok=True)
    if not (plugin.is_symlink() and plugin.resolve() == (CODE / "hermes_plugin").resolve()):
        if plugin.is_symlink() or plugin.exists():
            raise SystemExit(f"{plugin} already exists and points elsewhere; leaving it alone.")
        plugin.symlink_to(CODE / "hermes_plugin")
        done.append("plugin")

    key_file, env_file = data / "app" / "hermes-api-key", hermes / ".env"
    env = env_file.read_text() if env_file.exists() else ""
    have = key_file.read_text().strip() if key_file.exists() else ""
    if not have or f"API_SERVER_KEY={have}" not in env:
        key = have or secrets.token_urlsafe(32)
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text(key)
        os.chmod(key_file, 0o600)
        lines = [line for line in env.splitlines() if not line.startswith("API_SERVER_KEY=")]
        env_file.write_text("\n".join(lines + [f"API_SERVER_KEY={key}"]) + "\n")
        os.chmod(env_file, 0o600)
        done.append("API key")
    return done


if __name__ == "__main__":
    changed = configure()
    print("Hermes: " + (", ".join(changed) if changed else "nothing to change"))
