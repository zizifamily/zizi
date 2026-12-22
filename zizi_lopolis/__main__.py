"""What a LoPolis account sees, for the family's own Claude to finish the reading of grades,
homework and the timetable (their calls are not known yet):

    .venv/bin/python -m zizi_lopolis

Prints, for each LoPolis account in Settings, the answers Zizi reads and the pages of the
parents' app with the server actions they name. Nothing leaves the Mac; no password or cookie
is printed.
"""

from __future__ import annotations

import json
import re
from datetime import date

from zizi_core import connect, school_accounts

from . import SYSTEM, LopolisError, Session, accounts

PAGES = ("/", "/timetable", "/evaluations", "/grades", "/homework", "/absences")


def main() -> None:
    conn = connect()
    try:
        found = accounts(conn)
    finally:
        conn.close()
    if not found:
        print("V Nastaveniach nie je žiadny účet LoPolis.")
        return
    for account in found:
        print(f"== {account['username']}")
        try:
            session = Session(account["username"], school_accounts.password(SYSTEM, account),
                              device=school_accounts.device(SYSTEM, account))
        except LopolisError as exc:
            print("prihlásenie:", exc)
            continue
        for path in PAGES:
            try:
                html = session._call("GET", path)
            except LopolisError as exc:
                print(path, "→", exc)
                continue
            names = sorted(set(re.findall(r'"(get[A-Z]\w+)"', html)))
            links = sorted(set(re.findall(r'href="(/[a-z][\w/-]*)"', html)))
            print(path, "→ akcie:", ", ".join(names) or "–", "| odkazy:", ", ".join(links[:30]) or "–")
        for what, call in (("absences", lambda: session.get_json("/api/absences")),
                           ("evaluations", lambda: session.action("/evaluations", "getEvaluations", [])),
                           ("timetable", lambda: session.action("/timetable", "getWeekTimetable",
                                                                [date.today().isoformat()]))):
            try:
                print(f"-- {what}:", json.dumps(call(), ensure_ascii=False, indent=1)[:4000])
            except LopolisError as exc:
                print(f"-- {what}:", exc)


if __name__ == "__main__":
    main()
