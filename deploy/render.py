"""Fill the service templates for one machine: python deploy/render.py OUT_DIR [--user U] [...]

The defaults describe a standard installation: the code in ~/Projects/zizi, the family's
data in its data/ folder, helper programs in ~/opt, Hermes in ~/.hermes. The rendered
services go to /Library/LaunchDaemons (installing them needs an administrator); those in
OUT_DIR/agents (Home Assistant's virtual machine, which runs in the user's session) go to
~/Library/LaunchAgents.
"""

from __future__ import annotations

import argparse
import getpass
from pathlib import Path

HERE = Path(__file__).resolve().parent


def values(args) -> dict[str, str]:
    home = Path(args.home)
    tools = Path(args.hermes_home) / "tools"
    newest = lambda pattern: str(max(tools.glob(pattern), default=tools / pattern.replace("*", "")))   # noqa: E731
    return {"USER": args.user, "HOME": str(home), "ZIZI_CODE": args.code, "ZIZI_DATA": args.data,
            "ZIZI_TOOLS": args.tools, "FFMPEG_DIR": newest("ffmpeg-*"), "NODE_BIN": newest("node-*") + "/bin"}


def render(text: str, filled: dict[str, str]) -> str:
    for key, value in filled.items():
        text = text.replace("{{" + key + "}}", value)
    if "{{" in text:
        raise SystemExit(f"Nevyplnená hodnota v šablóne: {text[text.index('{{'):text.index('}}') + 2]}")
    return text


def main() -> None:
    user, home = getpass.getuser(), Path.home()
    parser = argparse.ArgumentParser(prog="render")
    parser.add_argument("out", type=Path)
    parser.add_argument("--user", default=user)
    parser.add_argument("--home", default=str(home))
    parser.add_argument("--code", default=str(HERE.parent))
    parser.add_argument("--data", default=str(HERE.parent / "data"))
    parser.add_argument("--tools", default=str(home / "opt"))
    parser.add_argument("--hermes-home", default=str(home / ".hermes"))
    args = parser.parse_args()
    filled = values(args)
    args.out.mkdir(parents=True, exist_ok=True)
    for folder, out in (("launchd", args.out), ("launch-agents", args.out / "agents")):
        out.mkdir(parents=True, exist_ok=True)
        for template in sorted((HERE / folder).glob("*.plist.in")):
            (out / template.name.removesuffix(".in")).write_text(render(template.read_text(), filled))
            print("vytvorené:", out / template.name.removesuffix(".in"))


if __name__ == "__main__":
    main()
