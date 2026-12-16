"""JSON on stdout for the Hermes plugin (zizi_core.heating), as zizi_tuya gives:

    python -m zizi_hass status
    python -m zizi_hass set NAME [--target 21] [--on|--off] [--mode manual|program]
"""

import argparse
import json

from . import change, status

parser = argparse.ArgumentParser(prog="zizi_hass")
commands = parser.add_subparsers(dest="command", required=True)
commands.add_parser("status")
setter = commands.add_parser("set")
setter.add_argument("name")
setter.add_argument("--target", type=int)
setter.add_argument("--on", dest="on", action="store_const", const=True)
setter.add_argument("--off", dest="on", action="store_const", const=False)
setter.add_argument("--mode", choices=("manual", "program"))
args = parser.parse_args()
result = status() if args.command == "status" else change(args.name, args.target, args.on, args.mode)
print(json.dumps(result, ensure_ascii=False))
