"""Import packages: structured family data reviewed by a parent before it reaches memory.

python -m zizi_core.importer check   PACKAGE.json
python -m zizi_core.importer review  PACKAGE.json            Markdown overview for approval
python -m zizi_core.importer apply   PACKAGE.json --as cli:peter [--approve R1,R2] [--reject R3] [--yes]
python -m zizi_core.importer decide  BATCH --as cli:peter [--approve R1] [--reject R2] [--yes]

Only apply --yes opens the real database; everything else works on a migrated in-memory
copy, so checking or reviewing a package never writes (not even a schema migration).
Records in the package sections are imported unless rejected; ``import_review`` records
reach their target table only when approved, otherwise they stay pending in the
``import_review`` table. A record about the approver themself becomes OWNER_CONFIRMED;
everything else keeps the verification status it has in the package.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .db import DEFAULT_DB_PATH, connect, now, snapshot
from .identity import Identity, resolve
from .memory import ZiziError

VERIFICATION = ("USER_PROVIDED_UNVERIFIED", "OWNER_CONFIRMED", "PUBLIC_VERIFIED")

# Package section -> (table, required fields, optional fields). 'member' and 'owner' are
# member names resolved to ids; family_members is handled separately.
SECTIONS = {
    "family_facts": ("facts", ("text",), ("kind", "valid_until")),
    "family_profiles": ("family_profiles", ("member", "attribute", "value"), ("kind", "valid_until")),
    "family_preferences": ("family_preferences", ("topic", "value"), ("member",)),
    "family_interests": ("family_interests", ("member", "interest", "category"), ()),
    "household_assets": ("household_assets", ("name", "category"),
                         ("model", "room", "manual", "service_info", "allowed_operations", "notes")),
    "family_events": ("family_events", ("title", "date"), ("recurrence", "notes")),
}
_PROVENANCE = ("source", "verification", "updated_at", "scope")
_MEMBER_FIELDS = ("name", "role", "display_name", "full_name", "relation")


def load(path: Path | str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _records(package: dict):
    """(section, record) for every record, import_review ones under their target section."""
    for rec in package.get("family_members", []):
        yield "family_members", rec
    for section in SECTIONS:
        for rec in package.get(section, []):
            yield section, rec
    for item in package.get("import_review", []):
        yield item.get("target"), {**item.get("record", {}), "id": item.get("id")}


def validate(package: dict, conn: sqlite3.Connection | None = None) -> list[str]:
    """Every problem that would stop an import; empty when the package is sound."""
    errors = []
    known = set(SECTIONS) | {"family_members", "import_review", "package", "source_doc", "created_at", "notes"}
    errors += [f"neznáma sekcia '{key}'" for key in package if key not in known]
    if not package.get("package"):
        errors.append("chýba názov balíka ('package')")
    names = {m.get("name") for m in package.get("family_members", [])}
    if conn is not None:
        names |= {r[0] for r in conn.execute("SELECT name FROM members")}
    seen = set()
    for section, rec in _records(package):
        rid = rec.get("id") or "?"
        if rid in seen:
            errors.append(f"{rid}: duplicitné id")
        seen.add(rid)
        if section == "family_members":
            required = ("name", "role", *_PROVENANCE)
        elif section in SECTIONS:
            required = (*SECTIONS[section][1], *_PROVENANCE)
        else:
            errors.append(f"{rid}: neznámy cieľ '{section}'")
            continue
        errors += [f"{rid}: chýba '{f}'" for f in required if rec.get(f) in (None, "")]
        if rec.get("verification") not in VERIFICATION:
            errors.append(f"{rid}: neplatný stav overenia '{rec.get('verification')}'")
        if rec.get("verification") == "PUBLIC_VERIFIED" and not str(rec.get("source", "")).startswith("http"):
            errors.append(f"{rid}: PUBLIC_VERIFIED vyžaduje konkrétny zdroj (URL)")
        if rec.get("scope") not in ("shared", "private"):
            errors.append(f"{rid}: viditeľnosť musí byť 'shared' alebo 'private'")
        if (rec.get("scope") == "private") != bool(rec.get("owner")):
            errors.append(f"{rid}: súkromný záznam potrebuje vlastníka a zdieľaný ho nemá mať")
        if section == "family_members" and rec.get("role") not in ("parent", "child"):
            errors.append(f"{rid}: rola musí byť 'parent' alebo 'child'")
        errors += [f"{rid}: neznámy člen '{rec[f]}'" for f in ("member", "owner")
                   if rec.get(f) and rec[f] not in names]
    return errors


def review(package: dict) -> str:
    """Markdown overview of everything the package would store, for parental approval."""
    def row(rec: dict, what: str) -> str:
        who = "celá rodina" if rec["scope"] == "shared" else f"súkromné: {rec['owner']}"
        return f"| {rec['id']} | {what} | {who} | {rec['verification']} | {rec['source']} |"

    head = "| ID | Záznam | Viditeľnosť | Overenie | Zdroj |\n|---|---|---|---|---|"
    out = [f"# Importný balík {package['package']}", ""]
    members = package.get("family_members", [])
    if members:
        out += ["## family_members", "", head]
        out += [row(m, f"{m.get('full_name') or m['name']} ({m.get('relation') or m['role']}), "
                       f"oslovenie {m.get('display_name') or m['name']}") for m in members]
        out.append("")
    for section, (_, required, optional) in SECTIONS.items():
        recs = package.get(section, [])
        if recs:
            out += [f"## {section}", "", head, *(row(r, _summary(r, required, optional)) for r in recs), ""]
    items = package.get("import_review", [])
    if items:
        out += ["## import_review (neimportuje sa bez výslovného schválenia)", "",
                "| ID | Cieľ | Záznam | Prečo čaká |", "|---|---|---|---|"]
        for item in items:
            _, required, optional = SECTIONS[item["target"]]
            out.append(f"| {item['id']} | {item['target']} | {_summary(item['record'], required, optional)} "
                       f"| {item['reason']} |")
        out.append("")
    return "\n".join(out)


def _summary(rec: dict, required: tuple, optional: tuple) -> str:
    parts = [str(rec[f]) for f in required if rec.get(f)]
    parts += [f"{f}: {rec[f]}" for f in optional if rec.get(f) not in (None, "", [])]
    return " · ".join(parts).replace("|", "/")


def apply(conn: sqlite3.Connection, package: dict, approver: Identity,
          approve: set[str] = frozenset(), reject: set[str] = frozenset()) -> dict[str, int]:
    """Import the package in one transaction; returns how many records went where."""
    if approver.role != "parent" or approver.assurance != "high":
        raise ZiziError("Import môže schváliť iba rodič so spoľahlivým overením.")
    errors = validate(package, conn)
    if errors:
        raise ZiziError("Balík nie je v poriadku:\n" + "\n".join(errors))
    batch = package["package"]
    if conn.execute("SELECT 1 FROM audit_log WHERE action = 'import' AND detail LIKE ?",
                    (f"{batch}#%",)).fetchone():
        raise ZiziError(f"Balík {batch} už bol importovaný.")
    review_ids = {item["id"] for item in package.get("import_review", [])}
    unknown = (approve | reject) - {rec["id"] for _, rec in _records(package)}
    if unknown:
        raise ZiziError(f"Neznáme id: {', '.join(sorted(unknown))}")

    counts: dict[str, int] = {}
    conn.execute("BEGIN IMMEDIATE")
    try:
        for rec in package.get("family_members", []):
            if rec["id"] not in reject:
                _import_member(conn, batch, rec, approver)
                counts["family_members"] = counts.get("family_members", 0) + 1
        for section, rec in _records(package):
            if section == "family_members" or rec["id"] in reject:
                continue
            if rec["id"] in review_ids and rec["id"] not in approve:
                continue
            _import_record(conn, batch, section, rec, approver)
            counts[section] = counts.get(section, 0) + 1
        for item in package.get("import_review", []):
            status = "approved" if item["id"] in approve else "rejected" if item["id"] in reject else "pending"
            decided = (approver.member_id, now()) if status != "pending" else (None, None)
            conn.execute(
                """INSERT INTO import_review (batch, record_ref, target, payload, reason, status,
                                              created_at, decided_by, decided_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (batch, item["id"], item["target"], json.dumps(item["record"], ensure_ascii=False),
                 item["reason"], status, now(), *decided))
            counts[f"import_review:{status}"] = counts.get(f"import_review:{status}", 0) + 1
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return counts


def decide(conn: sqlite3.Connection, batch: str, approver: Identity,
           approve: set[str] = frozenset(), reject: set[str] = frozenset()) -> dict[str, int]:
    """Settle pending import_review items of an already imported batch."""
    if approver.role != "parent" or approver.assurance != "high":
        raise ZiziError("Import môže schváliť iba rodič so spoľahlivým overením.")
    pending = {row["record_ref"]: row for row in conn.execute(
        "SELECT * FROM import_review WHERE batch = ? AND status = 'pending'", (batch,))}
    unknown = (approve | reject) - set(pending)
    if unknown:
        raise ZiziError(f"Medzi čakajúcimi položkami nie je: {', '.join(sorted(unknown))}")
    counts: dict[str, int] = {}
    conn.execute("BEGIN IMMEDIATE")
    try:
        for ref in sorted(approve | reject):
            row = pending[ref]
            status = "approved" if ref in approve else "rejected"
            if status == "approved":
                _import_record(conn, batch, row["target"], {**json.loads(row["payload"]), "id": ref}, approver)
            conn.execute("UPDATE import_review SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?",
                         (status, approver.member_id, now(), row["id"]))
            counts[f"import_review:{status}"] = counts.get(f"import_review:{status}", 0) + 1
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return counts


def _member_id(conn: sqlite3.Connection, name: str | None) -> int | None:
    row = conn.execute("SELECT id FROM members WHERE name = ?", (name,)).fetchone() if name else None
    return row[0] if row else None


def _verification(rec: dict, subject_id: int | None, approver: Identity) -> tuple[str, str | None]:
    if subject_id == approver.member_id and rec["verification"] == "USER_PROVIDED_UNVERIFIED":
        return "OWNER_CONFIRMED", now()
    return rec["verification"], rec.get("verified_at")


def _audit(conn: sqlite3.Connection, approver: Identity, batch: str, rec_id: str, table: str, row_id: int) -> None:
    conn.execute("INSERT INTO audit_log (ts, member_id, action, fact_id, detail) VALUES (?, ?, 'import', ?, ?)",
                 (now(), approver.member_id, row_id if table == "facts" else None,
                  f"{batch}#{rec_id} -> {table}#{row_id}"))


def _import_member(conn: sqlite3.Connection, batch: str, rec: dict, approver: Identity) -> None:
    member_id = _member_id(conn, rec["name"])
    verification, verified_at = _verification(rec, member_id, approver)
    values = {f: rec.get(f) for f in _MEMBER_FIELDS}
    values |= {"source": rec["source"], "verification": verification, "verified_at": verified_at,
               "updated_at": now()}
    if member_id is None:
        cols = ", ".join([*values, "created_at"])
        cur = conn.execute(f"INSERT INTO members ({cols}) VALUES ({', '.join('?' * (len(values) + 1))})",
                           [*values.values(), now()])
        member_id = cur.lastrowid
    else:
        if conn.execute("SELECT role FROM members WHERE id = ?", (member_id,)).fetchone()[0] != rec["role"]:
            raise ZiziError(f"{rec['id']}: rola člena {rec['name']} nesedí s databázou.")
        conn.execute(f"UPDATE members SET {', '.join(f'{c} = ?' for c in values)} WHERE id = ?",
                     [*values.values(), member_id])
    _audit(conn, approver, batch, rec["id"], "members", member_id)


def _import_record(conn: sqlite3.Connection, batch: str, section: str, rec: dict, approver: Identity) -> None:
    table, required, optional = SECTIONS[section]
    values = {f: rec.get(f) for f in (*required, *optional) if f != "member"}
    if "allowed_operations" in values:
        values["allowed_operations"] = json.dumps(values["allowed_operations"] or [], ensure_ascii=False)
    owner_id = _member_id(conn, rec.get("owner"))
    subject_id = _member_id(conn, rec.get("member")) or owner_id
    if "member" in (*required, *optional):
        values["member_id"] = _member_id(conn, rec.get("member"))
    verification, verified_at = _verification(rec, subject_id, approver)
    values |= {"source": rec["source"], "verification": verification, "verified_at": verified_at,
               "scope": rec["scope"], "owner_id": owner_id}
    if table == "facts":
        values |= {"author_id": approver.member_id, "created_at": now()}
    else:
        values["updated_at"] = now()
    values = {k: v for k, v in values.items() if v is not None}
    cur = conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                       list(values.values()))
    _audit(conn, approver, batch, rec["id"], table, cur.lastrowid)


def _ids(text: str | None) -> set[str]:
    return {part.strip() for part in (text or "").split(",") if part.strip()}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="zizi_core.importer")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("check", "review", "apply"):
        p = sub.add_parser(name)
        p.add_argument("package")
    d = sub.add_parser("decide", help="rozhodnúť o čakajúcich položkách už importovaného balíka")
    d.add_argument("batch")
    for p in (p, d):
        p.add_argument("--as", dest="identity", required=True, help="SOURCE:EXTERNAL_ID, napr. cli:peter")
        p.add_argument("--approve", help="čiarkou oddelené id z import_review, ktoré sa majú importovať")
        p.add_argument("--reject", help="čiarkou oddelené id, ktoré sa nemajú importovať")
        p.add_argument("--yes", action="store_true", help="naozaj zapísať do databázy")
    args = parser.parse_args(argv)

    conn = connect() if args.cmd in ("apply", "decide") and args.yes else snapshot()
    if args.cmd == "decide":
        _run(conn, args, lambda who: decide(conn, args.batch, who, _ids(args.approve), _ids(args.reject)))
        return
    package = load(args.package)
    errors = validate(package, conn)
    if args.cmd == "check" or errors:
        print("\n".join(errors) or "Balík je v poriadku.")
        sys.exit(1 if errors else 0)
    if args.cmd == "review":
        print(review(package))
        return
    _run(conn, args, lambda who: apply(conn, package, who, _ids(args.approve), _ids(args.reject)))


def _run(conn: sqlite3.Connection, args: argparse.Namespace, action) -> None:
    who = resolve(conn, *args.identity.split(":", 1))
    if who is None:
        raise SystemExit(f"Identita {args.identity} nie je priradená žiadnemu členovi.")
    try:
        counts = action(who)
    except ZiziError as exc:
        raise SystemExit(str(exc))
    target = DEFAULT_DB_PATH if args.yes else "kópia v pamäti (nič sa nezapísalo; ostrý zápis: --yes)"
    print(f"Import do: {target}")
    for key, n in sorted(counts.items()):
        print(f"  {key}: {n}")


if __name__ == "__main__":
    main()
