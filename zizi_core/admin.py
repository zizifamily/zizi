"""Admin CLI: python -m zizi_core.admin <command> ...

  members                                  list members and their identities
  add-member NAME parent|child [--display NAME]
  link NAME SOURCE EXTERNAL_ID [--assurance high|medium]   e.g. link Peter cli peter
  facts [--all]                            list live facts (--all: include deleted)
  pair NAME [--room]                       one-time code to pair an app device (--room: shared speaker, medium)
  devices                                  list paired app devices
  revoke PUBLIC_ID                         log a device out for good
  birthdate NAME YYYY-MM-DD                set a birth date (a child's age decides web access)
  home PLACE                               set the home town for the weather (looked up on Open-Meteo)
"""

from __future__ import annotations

import argparse
import getpass
from datetime import date

from . import ZiziError, add_member, connect, link_identity, resolve
from .db import now
from .devices import CODE_TTL, create_pairing_code, revoke_device
from .weather import WeatherError, geocode, set_home


def _member_id(conn, name: str) -> int:
    row = conn.execute("SELECT id FROM members WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise SystemExit(f"Člen '{name}' neexistuje.")
    return row["id"]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="zizi_core.admin")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("members")
    p = sub.add_parser("add-member")
    p.add_argument("name")
    p.add_argument("role", choices=["parent", "child"])
    p.add_argument("--display")
    p = sub.add_parser("link")
    p.add_argument("name")
    p.add_argument("source")
    p.add_argument("external_id")
    p.add_argument("--assurance", choices=["high", "medium"], default="high")
    p = sub.add_parser("facts")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("pair")
    p.add_argument("name")
    p.add_argument("--room", action="store_true")
    sub.add_parser("devices")
    p = sub.add_parser("revoke")
    p.add_argument("public_id")
    p = sub.add_parser("birthdate")
    p.add_argument("name")
    p.add_argument("birth_date", type=date.fromisoformat)
    p = sub.add_parser("home")
    p.add_argument("place")
    args = parser.parse_args(argv)

    conn = connect()
    if args.cmd == "add-member":
        print(f"Pridaný člen #{add_member(conn, args.name, args.role, args.display)} {args.name}")
    elif args.cmd == "link":
        link_identity(conn, _member_id(conn, args.name), args.source, args.external_id, args.assurance)
        print(f"{args.name} ← {args.source}:{args.external_id} ({args.assurance})")
    elif args.cmd == "members":
        for m in conn.execute("SELECT id, name, role FROM members ORDER BY id"):
            ids = conn.execute("SELECT source, external_id, assurance FROM identities WHERE member_id = ?", (m["id"],))
            links = ", ".join(f"{i['source']}:{i['external_id']} ({i['assurance']})" for i in ids)
            print(f"#{m['id']} {m['name']} [{m['role']}] {links}")
    elif args.cmd == "facts":
        where = "" if args.all else "WHERE f.deleted_at IS NULL"
        for f in conn.execute(f"SELECT f.id, f.text, f.scope, f.deleted_at FROM facts f {where} ORDER BY f.id"):
            print(f"#{f['id']} [{f['scope']}{', zmazané' if f['deleted_at'] else ''}] {f['text']}")
    elif args.cmd == "pair":
        # The parent creating the code is whoever runs this on the Mac: their CLI identity.
        by = resolve(conn, "cli", getpass.getuser())
        if by is None:
            raise SystemExit(f"Používateľ {getpass.getuser()} nie je prepojený s členom rodiny.")
        try:
            code = create_pairing_code(conn, by, args.name, "medium" if args.room else "high")
        except ZiziError as exc:
            raise SystemExit(str(exc))
        print(f"Kód pre {args.name}: {code} (platí {CODE_TTL.seconds // 60} minút, iba raz)")
    elif args.cmd == "devices":
        for d in conn.execute(
                """SELECT d.public_id, d.name, m.name AS member, i.assurance, d.created_at, d.last_seen_at,
                          d.revoked_at FROM devices d JOIN members m ON m.id = d.member_id
                   LEFT JOIN identities i ON i.source = 'app' AND i.external_id = d.public_id ORDER BY d.id"""):
            state = f"odhlásené {d['revoked_at'][:10]}" if d["revoked_at"] else \
                f"{d['assurance']}, naposledy {(d['last_seen_at'] or '-')[:16]}"
            print(f"{d['public_id']} {d['member']}: {d['name']} ({state})")
    elif args.cmd == "revoke":
        try:
            revoke_device(conn, args.public_id)
        except ZiziError as exc:
            raise SystemExit(str(exc))
        print(f"Zariadenie {args.public_id} je odhlásené.")
    elif args.cmd == "birthdate":
        member = _member_id(conn, args.name)
        conn.execute("UPDATE members SET birth_date = ? WHERE id = ?", (args.birth_date.isoformat(), member))
        conn.execute("INSERT INTO audit_log (ts, member_id, action, detail) VALUES (?, NULL, 'birth_date', ?)",
                     (now(), f"member #{member} = {args.birth_date.isoformat()} (admin {getpass.getuser()})"))
        print(f"{args.name}: narodený/á {args.birth_date:%d.%m.%Y}")
    elif args.cmd == "home":
        try:
            place, lat, lon = geocode(args.place)
        except WeatherError as exc:
            raise SystemExit(str(exc))
        set_home(conn, place, lat, lon)
        print(f"Domov pre počasie: {place} ({lat:.3f}, {lon:.3f})")


if __name__ == "__main__":
    main()
