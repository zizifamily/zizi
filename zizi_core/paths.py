"""Where Zizi keeps things on this machine, in one place so an installation can move them.

ZIZI_DATA: the family's own data (database, credentials, photos, certificates, voices);
never in git, never sent anywhere. Defaults to data/ beside the code.
HERMES_HOME: Hermes' home (config, persona, sessions). ZIZI_TOOLS: helper programs
installed beside the code (lego for certificates).
"""

from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("ZIZI_DATA") or REPO / "data")
HERMES_HOME = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")
TOOLS = Path(os.environ.get("ZIZI_TOOLS") or Path.home() / "opt")
