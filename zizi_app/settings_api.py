"""Settings for parents: family, devices, EduPage, home, children's web access, knowledge, system.

Only a parent on their own (high assurance) device gets here. Stored passwords are never
sent back, only whether they are set.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

import aiohttp
from aiohttp import web

from zizi_core import (ZiziError, backup, contacts, credentials, emergency, holidays, llm, locale, notify, policy,
                       school_accounts, settings, weather)
from zizi_core.devices import revoke_device
from zizi_core.paths import DATA

from . import family_address, tls, updates
from .common import body, db, device, error

log = logging.getLogger("zizi_app.settings")
REPO = Path(__file__).resolve().parent.parent
WIKI = DATA / "wiki"
_SERVICES = {"hermes": "http://127.0.0.1:8642/health", "ollama": "http://127.0.0.1:11434/api/version",
             "wikipedia": "http://127.0.0.1:8771/health"}


def _parent(request: web.Request):
    _, who = device(request)
    if who.role != "parent" or who.assurance != "high":
        raise web.HTTPForbidden(text=json.dumps({"error": "Nastavenia sú len pre rodičov."}),
                                content_type="application/json")
    return who


def _masked(email: str | None) -> str | None:
    if not email:
        return None
    name, _, domain = email.partition("@")
    return f"{name[:2]}…@{domain}" if domain else f"{name[:2]}…"


def _knowledge() -> dict:
    current = json.loads((WIKI / "current.json").read_text()) if (WIKI / "current.json").exists() else {}
    collections = WIKI / "collections"
    ready = sorted(p.name for p in collections.glob("*.zim")) if collections.exists() else []
    loading = sorted(p.name.removesuffix(".part") for p in collections.glob("*.zim.part")) if collections.exists() else []
    free = shutil.disk_usage(REPO).free
    return {"wikipedia": current, "collections": ready, "downloading": loading, "free_gb": round(free / 1024**3)}


async def _services(http: aiohttp.ClientSession) -> dict:
    async def up(url: str) -> bool:
        try:
            async with http.get(url, timeout=aiohttp.ClientTimeout(total=3)) as resp:
                return resp.status == 200
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return False
    names = list(_SERVICES)
    return dict(zip(names, await asyncio.gather(*(up(_SERVICES[n]) for n in names))))


def _version() -> str:
    found = subprocess.run(["git", "-C", str(REPO), "log", "-1", "--format=%h %cs"], capture_output=True, text=True)
    return found.stdout.strip() or "?"


def conversation_key(member_id: int) -> str:
    return f"voice.conversation.{member_id}"


def conversation_on(conn, member_id: int) -> bool:
    """Whether this member's app offers the spoken conversation; off by default, only dictation then."""
    return settings.get(conn, conversation_key(member_id), "0") == "1"


async def overview(request: web.Request) -> web.Response:
    _parent(request)
    secrets = request.app["credentials_path"]
    conn = db(request)
    try:
        members = [dict(m) for m in conn.execute(
            "SELECT id, name, display_name, role, relation, birth_date FROM members ORDER BY id")]
        by_member = contacts.of_members(conn)
        for m in members:
            m["contacts"] = by_member.get(m["id"], [])
            m["conversation"] = conversation_on(conn, m["id"])
            m["lang"] = locale.own_lang(conn, m["id"])
        devices = [dict(d) for d in conn.execute(
            """SELECT d.public_id, d.name, COALESCE(m.display_name, m.name) AS member, i.assurance,
                      d.created_at, d.last_seen_at FROM devices d JOIN members m ON m.id = d.member_id
               LEFT JOIN identities i ON i.source = 'app' AND i.external_id = d.public_id
               WHERE d.revoked_at IS NULL ORDER BY d.last_seen_at DESC""")]
        links = [dict(l) for l in conn.execute(
            """SELECT l.school, COALESCE(m.display_name, m.name) AS child, l.class_name FROM school_links l
               JOIN members m ON m.id = l.member_id ORDER BY m.birth_date""")]
        place, _, _ = weather.home(conn)
        from_age, pages_from_age = policy.age_limits(conn)
        status = settings.get(conn, "edupage.last_sync")
        family_lang = locale.family_lang(conn)
        voices_state = [{"lang": lang, "name": locale.LANGS[lang]["name"], "chosen": locale.voice_for(conn, lang),
                         "options": [{"id": v, "gender": g, "accent": v.split("-")[0].split("_")[1]}
                                     for v, g in locale.VOICE_CHOICES[lang]]}
                        for lang in locale.langs_in_use(conn)]
        voice_engine = settings.get(conn, "voice.engine", "piper")
        if voice_engine not in VOICE_ENGINES:   # "dictation" from before both were offered side by side
            voice_engine = "piper"
        holiday_state = {"country": settings.get(conn, holidays.COUNTRY) or "",
                         "region": settings.get(conn, holidays.REGION) or "",
                         "synced": settings.get(conn, holidays.SYNCED),
                         "count": conn.execute("SELECT count(*) FROM calendar_events WHERE source LIKE ? "
                                               "AND deleted_at IS NULL", (holidays.SOURCE + "%",)).fetchone()[0]}
        backup_state = await asyncio.to_thread(_backup_state, backup.config(conn))
        country = emergency.country(conn)   # chosen for the holidays, else from the family's language
        school_accounts_state = _school_accounts_state(conn)
        rules = [{"rule": r, "label": label, "time": notify.rule_time(conn, r)}
                 for r, (_, _, label) in notify.RULES.items()]
        subscribed = {r["member_id"]: r["n"] for r in conn.execute(
            "SELECT member_id, count(*) AS n FROM push_subscriptions WHERE removed_at IS NULL GROUP BY member_id")}
    finally:
        conn.close()
    from zizi_edupage import DISCLAIMER
    return web.json_response({
        "members": members, "devices": devices,
        "edupage": {"disclaimer": DISCLAIMER, "username": _masked(credentials.get("edupage.username", secrets)),
                    "password_set": credentials.is_set("edupage.password", secrets), "status": status, "links": links},
        "home": place, "web": {"from_age": from_age, "pages_from_age": pages_from_age},
        "wiki": await asyncio.to_thread(_wiki_state),
        "voice": voice_engine, "voices": voices_state, "notify": rules, "push_devices": subscribed,
        "language": {"family": family_lang, "options": {k: v["name"] for k, v in locale.LANGS.items()}},
        "holidays": holiday_state,
        "backup": backup_state,
        "school_accounts": school_accounts_state,
        "country": country,
        "access": {"address": tls.domain(), "zizifamily": family_address.family() is not None,
                   **family_address.STATE},
        "knowledge": await asyncio.to_thread(_knowledge),
        "system": {"version": await asyncio.to_thread(_version), "update": dict(updates.STATE),
                   "services": await _services(request.app["http"])},
    })


async def add_member(request: web.Request) -> web.Response:
    """{"name", "role": "parent" | "child", "birth_date"}: a new member of the family."""
    _parent(request)
    from zizi_core.identity import add_member as add
    data = await body(request)
    name = " ".join(str(data.get("name") or "").split())[:40]
    role = data.get("role")
    if not name or role not in ("parent", "child"):
        return error(400, "Meno a rola (rodič alebo dieťa) sú povinné.")
    born = data.get("birth_date") or None
    try:
        born = date.fromisoformat(born).isoformat() if born else None
    except ValueError:
        return error(400, "Dátum narodenia má tvar RRRR-MM-DD.")
    conn = db(request)
    try:
        if conn.execute("SELECT 1 FROM members WHERE name = ?", (name,)).fetchone():
            return error(400, "Člen s týmto menom už v rodine je.")
        member_id = add(conn, name, role)
        if born:
            conn.execute("UPDATE members SET birth_date = ? WHERE id = ?", (born, member_id))
    finally:
        conn.close()
    return web.json_response({"ok": True, "id": member_id})


async def save_member(request: web.Request) -> web.Response:
    _parent(request)
    data = await body(request)
    born = data.get("birth_date") or None
    try:
        born = date.fromisoformat(born).isoformat() if born else None
    except ValueError:
        return error(400, "Dátum narodenia má tvar RRRR-MM-DD.")
    display = " ".join(str(data.get("display_name") or "").split())[:40] or None
    conn = db(request)
    try:
        if "display_name" in data or "birth_date" in data:
            found = conn.execute("UPDATE members SET display_name = ?, birth_date = ? WHERE id = ?",
                                 (display, born, data.get("id"))).rowcount
        else:   # only the conversation switch
            found = conn.execute("SELECT count(*) FROM members WHERE id = ?", (data.get("id"),)).fetchone()[0]
        if found and "conversation" in data:
            settings.put(conn, {conversation_key(int(data["id"])): "1" if data["conversation"] else "0"})
    finally:
        conn.close()
    return web.json_response({"ok": True}) if found else error(404, "Neznámy člen rodiny.")


async def own_claude_state(request: web.Request) -> web.Response:
    """Whether Claude Code is installed and signed in here, the switch, and the changes waiting."""
    _parent(request)
    from . import own_claude
    conn = db(request)
    try:
        enabled = settings.get(conn, own_claude.ENABLED) == "1"
    finally:
        conn.close()
    runner = request.app.get("own_claude")
    return web.json_response({
        "installed": own_claude.installed(), "signed_in": await asyncio.to_thread(own_claude.signed_in),
        "enabled": enabled, "running": bool(runner and runner.running), "folder": str(own_claude.REPO),
        "changes": await asyncio.to_thread(own_claude.changes), "applied": await asyncio.to_thread(_applied, request)})


def _applied(request: web.Request) -> list[dict]:
    """Applied changes from own Claude, each with its GitHub link once shared."""
    from . import share
    conn = db(request)
    try:
        return [{**c, "shared": settings.get(conn, share.SHARED + c["commit"]) or ""} for c in share.applied()]
    finally:
        conn.close()


async def share_preview(request: web.Request) -> web.Response:
    """{"commit"} → what sharing it would send, and what of the family's is in it."""
    _parent(request)
    from . import share
    commit = str((await body(request)).get("commit") or "")
    conn = db(request)
    try:
        return web.json_response(await asyncio.to_thread(share.prepare, commit, conn))
    except share.ShareError as exc:
        return error(400, str(exc))
    finally:
        conn.close()


async def share_send(request: web.Request) -> web.Response:
    """{"commit", "title", "description", "consent": true} → shared; {"url"} of it on GitHub."""
    who = _parent(request)
    from . import share
    data = await body(request)
    if data.get("consent") is not True:
        return error(400, "Najprv potvrďte súhlas so zdieľaním.")
    conn = db(request)
    try:
        url = await asyncio.to_thread(share.send, str(data.get("commit") or ""), str(data.get("title") or ""),
                                      str(data.get("description") or ""), conn, locale.member_lang(conn, who.member_id))
    except share.ShareError as exc:
        return error(400, str(exc))
    finally:
        conn.close()
    return web.json_response({"ok": True, "url": url})


async def own_claude_switch(request: web.Request) -> web.Response:
    _parent(request)
    from . import own_claude
    data = await body(request)
    conn = db(request)
    try:
        settings.put(conn, {own_claude.ENABLED: "1" if data.get("enabled") else "0"})
    finally:
        conn.close()
    return web.json_response({"ok": True})


async def own_claude_change(request: web.Request) -> web.Response:
    """{"branch", "action": "apply" | "set_aside"}. An applied change restarts Zizi."""
    _parent(request)
    from . import own_claude
    data = await body(request)
    action = own_claude.apply if data.get("action") == "apply" else own_claude.set_aside
    try:
        done = await asyncio.to_thread(action, str(data.get("branch") or ""))
    except ValueError as exc:
        return error(400, str(exc))
    if action is own_claude.apply:
        request.app.loop.call_later(2, _restart_zizi)
    return web.json_response({"ok": True, "message": done})


async def hass_state(request: web.Request) -> web.Response:
    """The Home Assistant connection: address, whether a token is saved, the chosen rooms."""
    _parent(request)
    import zizi_hass
    return web.json_response({"url": zizi_hass.url(), "token_set": credentials.is_set(zizi_hass.TOKEN),
                              "rooms": zizi_hass.thermostats()})


async def hass_discover(request: web.Request) -> web.Response:
    """{"url", "token" (empty: the saved one)} → the thermostats Home Assistant knows."""
    _parent(request)
    import zizi_hass
    data = await body(request)
    try:
        found = await asyncio.to_thread(zizi_hass.discover, str(data.get("url") or ""), str(data.get("token") or "") or None)
    except zizi_hass.HassError as exc:
        return error(400, str(exc))
    return web.json_response({"thermostats": found})


async def hass_save(request: web.Request) -> web.Response:
    """{"url", "token" (empty: keep the saved one), "rooms": {room name: entity}}."""
    _parent(request)
    import zizi_hass
    from zizi_core import heating
    data = await body(request)
    rooms = data.get("rooms") if isinstance(data.get("rooms"), dict) else {}
    try:
        await asyncio.to_thread(zizi_hass.connect, str(data.get("url") or ""), str(data.get("token") or "") or None,
                                {str(k): str(v) for k, v in rooms.items()})
    except zizi_hass.HassError as exc:
        return error(400, str(exc))
    heating._STATUS = None   # the next question reads the newly chosen thermostats
    return web.json_response({"ok": True})


async def update_check(request: web.Request) -> web.Response:
    _parent(request)
    return web.json_response({"ok": True, **await asyncio.to_thread(updates.check)})


async def update_apply(request: web.Request) -> web.Response:
    """Update Zizi from GitHub (tested first); Zizi restarts when it worked."""
    _parent(request)
    try:
        done = await asyncio.to_thread(updates.apply)
    except updates.UpdateError as exc:
        return error(400, str(exc))
    request.app.loop.call_later(2, _restart_zizi)
    return web.json_response({"ok": True, "message": done})


def _restart_zizi() -> None:
    """New code takes effect: Hermes reloads the plugin and the app exits; launchd starts both again."""
    found = subprocess.run(["pgrep", "-f", "gateway run"], capture_output=True, text=True).stdout.split()
    for pid in found[:1]:
        os.kill(int(pid), signal.SIGTERM)
    os._exit(0)


async def save_language(request: web.Request) -> web.Response:
    """{"family": "en"} sets the family's language; {"member_id": 3, "lang": "hu"} one member's
    own ("" or null: the member follows the family again)."""
    _parent(request)
    data = await body(request)
    conn = db(request)
    try:
        if "family" in data:
            locale.set_family(conn, str(data["family"]))
        else:
            member = int(data.get("member_id") or 0)
            if not conn.execute("SELECT 1 FROM members WHERE id = ?", (member,)).fetchone():
                return error(404, "Neznámy člen rodiny.")
            locale.set_member(conn, member, data.get("lang") or None)
    except ValueError:
        return error(400, "Tento jazyk Zizi nepozná.")
    finally:
        conn.close()
    # The voice for a new language is downloaded now, so the first spoken answer is not slow.
    lang = data.get("family") or data.get("lang")
    if lang and lang != locale.DEFAULT:
        conn = db(request)
        try:
            chosen = locale.voice_for(conn, lang)
        finally:
            conn.close()
        request.app.loop.run_in_executor(None, _fetch_voice, lang, chosen)
    return web.json_response({"ok": True})


def _fetch_voice(lang: str, voice: str | None = None) -> None:
    from .voice import ensure_voice
    try:
        ensure_voice(lang, voice)
    except OSError as exc:
        log.warning("voice for %s: %s", lang, type(exc).__name__)


async def save_contact(request: web.Request) -> web.Response:
    _parent(request)
    data = await body(request)
    conn = db(request)
    try:
        contact_id = contacts.save(conn, int(data.get("member_id") or 0), str(data.get("kind") or ""),
                                   data.get("label"), data.get("value"), int(data.get("id") or 0) or None)
    except (contacts.ContactError, ValueError) as exc:
        return error(400, str(exc) if isinstance(exc, contacts.ContactError) else "Zlé údaje kontaktu.")
    finally:
        conn.close()
    return web.json_response({"ok": True, "id": contact_id})


async def archive_contact(request: web.Request) -> web.Response:
    _parent(request)
    data = await body(request)
    conn = db(request)
    try:
        done = contacts.archive(conn, int(data.get("id") or 0))
    finally:
        conn.close()
    return web.json_response({"ok": True}) if done else error(404, "Taký kontakt neexistuje.")


async def revoke(request: web.Request) -> web.Response:
    _parent(request)
    conn = db(request)
    try:
        revoke_device(conn, str((await body(request)).get("public_id")))
    except ZiziError as exc:
        return error(400, str(exc))
    finally:
        conn.close()
    return web.json_response({"ok": True})


def _school_systems() -> dict:
    """Schools with a login per child: the module of each (add, remove, accounts, STATUS, sync)."""
    import zizi_adservio
    import zizi_bakalari
    import zizi_bakalari.sync
    import zizi_classeviva
    import zizi_didup
    import zizi_easistent
    import zizi_ipasen
    import zizi_kreta
    import zizi_librus
    import zizi_lopolis
    import zizi_magister
    import zizi_nzua
    import zizi_parro
    import zizi_roble
    import zizi_somtoday
    import zizi_webuntis
    return {"bakalari": (zizi_bakalari, zizi_bakalari.sync.sync), "librus": (zizi_librus, zizi_librus.sync),
            "webuntis": (zizi_webuntis, zizi_webuntis.sync), "kreta": (zizi_kreta, zizi_kreta.sync),
            "ipasen": (zizi_ipasen, zizi_ipasen.sync),
            "adservio": (zizi_adservio, zizi_adservio.sync),
            "roble": (zizi_roble, zizi_roble.sync),
            "didup": (zizi_didup, zizi_didup.sync),
            "classeviva": (zizi_classeviva, zizi_classeviva.sync),
            "somtoday": (zizi_somtoday, zizi_somtoday.sync),
            "magister": (zizi_magister, zizi_magister.sync),
            "parro": (zizi_parro, zizi_parro.sync),
            "nzua": (zizi_nzua, zizi_nzua.sync),
            "lopolis": (zizi_lopolis, zizi_lopolis.sync),
            "easistent": (zizi_easistent, zizi_easistent.sync)}


def _school_accounts_state(conn) -> dict:
    names = {r["id"]: r["who"] for r in conn.execute("SELECT id, COALESCE(display_name, name) AS who FROM members")}
    return {system: {"status": settings.get(conn, module.STATUS),
                     "accounts": [{"id": a["id"], "url": a.get("url") or "", "school": a.get("school") or "",
                                   "class": a.get("class") or "", "child": names.get(a["member_id"], "?"),
                                   "username": _masked(a["username"])} for a in module.accounts(conn)]}
            for system, (module, _) in _school_systems().items()}


def _system(request: web.Request):
    found = _school_systems().get(request.match_info["system"])
    if found is None:
        raise web.HTTPNotFound()
    return found


async def school_account_add(request: web.Request) -> web.Response:
    """A child's school login: tried first, kept only when it works."""
    _parent(request)
    module, _ = _system(request)
    data = await body(request)
    fields = {"username": str(data.get("username") or ""), "password": str(data.get("password") or ""),
              "member_id": int(data.get("member_id") or 0)}
    if request.match_info["system"] in ("bakalari", "webuntis", "kreta", "didup", "somtoday", "magister"):   # the school's address; Librus has one for all
        fields["url"] = str(data.get("url") or "")
    if getattr(module, "SECOND_CODE", False):   # a code from SMS or e-mail, asked once; then the device is remembered
        fields["code"] = str(data.get("code") or "").strip()
        fields["pending"] = str(data.get("pending") or "")

    def add() -> None:   # the login waits on the school's server: its own thread, its own connection
        conn = db(request)
        try:
            module.add(conn, secrets=request.app["credentials_path"], **fields)
        finally:
            conn.close()
    try:
        await asyncio.to_thread(add)
    except school_accounts.CodeNeeded as exc:
        return web.json_response({"ok": False, "code_needed": True, "pending": exc.pending, "message": str(exc)})
    except (module.SetupError, school_accounts.AccountError) as exc:
        return error(400, str(exc))
    return web.json_response({"ok": True})


async def school_account_remove(request: web.Request) -> web.Response:
    _parent(request)
    module, _ = _system(request)
    data = await body(request)
    conn = db(request)
    try:
        module.remove(conn, str(data.get("id") or ""), request.app["credentials_path"])
    finally:
        conn.close()
    return web.json_response({"ok": True})


async def school_account_sync(request: web.Request) -> web.Response:
    _parent(request)
    _, sync = _system(request)
    return web.json_response(await asyncio.to_thread(sync, request.app["credentials_path"]))


async def edupage_login(request: web.Request) -> web.Response:
    """New EduPage login: tried first, stored only when it works."""
    _parent(request)
    data = await body(request)
    from zizi_edupage import PASSWORD, USERNAME, EdupageSetupError, login
    secrets = request.app["credentials_path"]
    username = str(data.get("username") or "").strip() or credentials.get(USERNAME, secrets)
    password = str(data.get("password") or "") or credentials.get(PASSWORD, secrets)
    try:
        await asyncio.to_thread(login, username, password)
    except EdupageSetupError as exc:
        return error(400, str(exc))
    credentials.put({USERNAME: username, PASSWORD: password}, secrets)
    return web.json_response({"ok": True})


async def edupage_forget(request: web.Request) -> web.Response:
    _parent(request)
    credentials.put({"edupage.username": None, "edupage.password": None}, request.app["credentials_path"])
    return web.json_response({"ok": True})


async def edupage_sync(request: web.Request) -> web.Response:
    _parent(request)
    from zizi_edupage.sync import sync
    try:
        result = await asyncio.to_thread(sync)
    except Exception as exc:   # sync() records the reason in the status line shown in settings
        return error(502, f"Synchronizácia zlyhala: {type(exc).__name__}.")
    return web.json_response(result)


async def save_home(request: web.Request) -> web.Response:
    _parent(request)
    place = str((await body(request)).get("place") or "").strip()
    try:
        label, lat, lon = await asyncio.to_thread(weather.geocode, place)
    except weather.WeatherError as exc:
        return error(400, str(exc))
    conn = db(request)
    try:
        weather.set_home(conn, label, lat, lon)
    finally:
        conn.close()
    return web.json_response({"home": label})


async def holiday_countries(request: web.Request) -> web.Response:
    _parent(request)
    try:
        return web.json_response({"countries": await asyncio.to_thread(holidays.countries)})
    except (OSError, ValueError):
        return error(502, "Zoznam krajín sa teraz nedá načítať. Skús to o chvíľu.")


async def holiday_regions(request: web.Request) -> web.Response:
    _parent(request)
    country = request.query.get("country", "")
    if not re.fullmatch(r"[A-Z]{2}", country):
        return error(400, "Neznáma krajina.")
    try:
        return web.json_response({"regions": await asyncio.to_thread(holidays.regions, country)})
    except (OSError, ValueError):
        return error(502, "Kraje sa teraz nedajú načítať. Skús to o chvíľu.")


async def save_holidays(request: web.Request) -> web.Response:
    """{"country": "SK", "region": "SK-BL"} (country "" switches it off); the calendar is updated at once."""
    _parent(request)
    data = await body(request)
    country, region = str(data.get("country") or ""), str(data.get("region") or "")
    if (country and not re.fullmatch(r"[A-Z]{2}", country)) or (region and not region.startswith(f"{country}-")):
        return error(400, "Neznáma krajina alebo kraj.")

    def apply() -> int:
        conn = db(request)
        try:
            settings.put(conn, {holidays.COUNTRY: country, holidays.REGION: region})
            return holidays.sync(conn, date.today())
        finally:
            conn.close()
    try:
        count = await asyncio.to_thread(apply)
    except (OSError, ValueError):
        return error(502, "Uložené, ale prázdniny sa teraz nedali stiahnuť. Zizi to skúsi znova sama.")
    return web.json_response({"count": count})


VOICE_ENGINES = ("piper", "chatterbox")


def _backup_state(c: dict) -> dict:
    """The backup settings, how many backups the disk has, and the external disks to suggest."""
    try:
        disks = sorted(f"/Volumes/{v.name}/Zizi" for v in Path("/Volumes").iterdir()
                       if v.is_dir() and not v.is_symlink() and v.name != "Recovery")
    except OSError:
        disks = []
    return {**c, "count": len(backup.backups(c["target"])) if c["target"] else 0, "disks": disks}


async def save_backup(request: web.Request) -> web.Response:
    """{"target": folder or "" (off), "keep": copies, "hour": 0–23}."""
    _parent(request)
    data = await body(request)
    conn = db(request)
    try:
        backup.set_config(conn, str(data.get("target") or ""), int(data.get("keep") or backup.DEFAULT_KEEP),
                          int(data.get("hour") if data.get("hour") not in (None, "") else backup.DEFAULT_HOUR))
    except (TypeError, ValueError):
        return error(400, "Počet záloh a hodina sú čísla.")
    except backup.BackupError as exc:
        return error(400, str(exc))
    finally:
        conn.close()
    return web.json_response({"ok": True})


async def backup_now(request: web.Request) -> web.Response:
    _parent(request)
    conn = db(request)
    try:
        c = backup.config(conn)
    finally:
        conn.close()
    if not c["target"]:
        return error(400, "Najprv vyberte priečinok na zálohy.")
    try:
        folder = await asyncio.to_thread(backup.run, c["target"], c["keep"])
    except backup.BackupError as exc:
        return error(400, str(exc))
    conn = db(request)
    try:
        settings.put(conn, {backup.LAST: f"ok {datetime.now():%Y-%m-%d %H:%M} {folder.name}"})
    finally:
        conn.close()
    return web.json_response({"ok": True})


async def save_notify(request: web.Request) -> web.Response:
    """{"rule": "HH:MM" or ""} per rule; an empty time switches the rule off."""
    _parent(request)
    data = await body(request)
    values = {}
    for rule, (key, _, _) in notify.RULES.items():
        if rule not in data:
            continue
        at = str(data[rule] or "")
        if at and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
            return error(400, "Čas musí byť v tvare HH:MM.")
        values[key] = at
    conn = db(request)
    try:
        settings.put(conn, values)
    finally:
        conn.close()
    return web.json_response({"ok": True})


async def save_voice(request: web.Request) -> web.Response:
    """{"engine": "piper"|"chatterbox", "voices": {lang: Piper voice}}; either may be left out."""
    _parent(request)
    data = await body(request)
    engine = str(data.get("engine") or "")
    if engine and engine not in VOICE_ENGINES:
        return error(400, "Neznámy hlas.")
    voices = data.get("voices") or {}
    conn = db(request)
    try:
        for lang, voice in voices.items():
            locale.set_voice(conn, str(lang), str(voice))
        if engine:
            settings.put(conn, {"voice.engine": engine})
    except ValueError:
        return error(400, "Neznámy hlas.")
    finally:
        conn.close()
    for lang, voice in voices.items():   # downloaded now, so the first spoken answer is not slow
        request.app.loop.run_in_executor(None, _fetch_voice, str(lang), str(voice))
    return web.json_response({"engine": engine, "voices": voices})


# ---------- offline Wikipedia: any language Kiwix publishes, as many as the disk holds ----------

def _wiki_state() -> dict:
    from zizi_wiki import update
    return update.state(update.WIKI_DIR)


_wiki_listing: dict = {}   # {"at": monotonic time, "languages": {lang: {flavour: size}}}


async def wiki_available(request: web.Request) -> web.Response:
    """Every Wikipedia language on Kiwix and its sizes (the listing is read at most once an hour)."""
    _parent(request)
    from zizi_wiki import update
    if not _wiki_listing or time.monotonic() - _wiki_listing["at"] > 3600:
        try:
            listing = await asyncio.to_thread(lambda: update._get(update.BASE, timeout=30).decode())
        except OSError:
            return error(502, "Zoznam Wikipédií sa teraz nedal načítať. Skúste to o chvíľu.")
        _wiki_listing.update(at=time.monotonic(), languages=update.available(listing))
    return web.json_response({"languages": _wiki_listing["languages"]})


def _start_wiki_update() -> None:
    """The same update the night runs, now and in the background (it locks against itself)."""
    subprocess.Popen([sys.executable, "-m", "zizi_wiki.update"], cwd=Path(__file__).resolve().parent.parent,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


async def wiki_add(request: web.Request) -> web.Response:
    """{"lang": "de", "size": "maxi"|"nopic"|"mini"}: download it now (or switch its size)."""
    _parent(request)
    from zizi_wiki import update
    data = await body(request)
    lang, size = str(data.get("lang") or ""), str(data.get("size") or "")
    known = _wiki_listing.get("languages")
    if known is not None and size not in known.get(lang, {}):
        return error(400, "Túto Wikipédiu Kiwix neponúka.")
    try:
        await asyncio.to_thread(update.add_language, update.WIKI_DIR, lang, size)
    except ValueError:
        return error(400, "Túto Wikipédiu Kiwix neponúka.")
    _start_wiki_update()
    return web.json_response(await asyncio.to_thread(_wiki_state))


async def wiki_remove(request: web.Request) -> web.Response:
    """{"lang": "de"}: no longer kept; its file is deleted to free the disk."""
    _parent(request)
    from zizi_wiki import update
    lang = str((await body(request)).get("lang") or "")
    if not update.LANG_RE.fullmatch(lang):
        return error(400, "Neznámy jazyk.")
    await asyncio.to_thread(update.remove_language, update.WIKI_DIR, lang)
    return web.json_response(await asyncio.to_thread(_wiki_state))


# What a voice says when a parent listens to it in Settings.
VOICE_SAMPLES = {
    "sk": "Ahoj, ja som Zizi. Takto budem znieť, keď sa spolu porozprávame.",
    "cs": "Ahoj, já jsem Zizi. Takhle budu znít, když si spolu popovídáme.",
    "pl": "Cześć, jestem Zizi. Tak będę brzmieć, kiedy będziemy rozmawiać.",
    "hu": "Szia, Zizi vagyok. Így fogok szólni, amikor beszélgetünk.",
    "de": "Hallo, ich bin Zizi. So klinge ich, wenn wir miteinander sprechen.",
    "en": "Hi, I'm Zizi. This is how I will sound when we talk.",
    "ro": "Bună, eu sunt Zizi. Așa voi suna când vorbim împreună.",
    "es": "Hola, soy Zizi. Así sonaré cuando hablemos.",
    "nl": "Hoi, ik ben Zizi. Zo klink ik als we samen praten.",
    "pt": "Oi, eu sou a Zizi. É assim que eu vou soar quando a gente conversar.",
    "it": "Ciao, sono Zizi. Questa è la mia voce quando parliamo insieme.",
    "uk": "Привіт, я Зізі. Ось так я звучатиму, коли ми розмовлятимемо.",
    "sl": "Živjo, jaz sem Zizi. Takole bom zvenela, ko se bova pogovarjala.",
}


async def voice_preview(request: web.Request) -> web.Response:
    """{"lang", "voice"}: a short sentence in that voice (downloaded first if new)."""
    _parent(request)
    data = await body(request)
    lang, voice = str(data.get("lang") or ""), str(data.get("voice") or "")
    if voice not in dict(locale.VOICE_CHOICES.get(lang, ())):
        return error(400, "Neznámy hlas.")
    try:
        audio = await asyncio.to_thread(request.app["voice"].speak, VOICE_SAMPLES[lang], lang, voice)
    except OSError:
        return error(502, "Hlas sa nepodarilo stiahnuť, skúste to neskôr.")
    return web.Response(body=audio, content_type="audio/wav")


def voice_model_for() -> None:
    """Keep the voice-mode model in memory when it is not the main model itself."""
    model = llm.voice_model()
    if not model or model == llm.main_model():
        return
    try:
        llm.keep_loaded(model, True)
    except OSError as exc:
        log.warning("voice model load: %s", type(exc).__name__)


async def save_web(request: web.Request) -> web.Response:
    _parent(request)
    data = await body(request)
    try:
        from_age, pages_from_age = int(data["from_age"]), int(data["pages_from_age"])
    except (KeyError, TypeError, ValueError):
        return error(400, "Vek musí byť číslo.")
    if not 0 <= from_age <= pages_from_age <= 18:
        return error(400, "Hranice musia byť 0 až 18 rokov a prvá nesmie byť vyššia ako druhá.")
    conn = db(request)
    try:
        settings.put(conn, {"web.from_age": from_age, "web.pages_from_age": pages_from_age})
    finally:
        conn.close()
    return web.json_response({"ok": True})


def register(app: web.Application) -> None:
    app.router.add_get("/api/settings", overview)
    app.router.add_post("/api/settings/member", save_member)
    app.router.add_post("/api/settings/language", save_language)
    app.router.add_post("/api/settings/member/add", add_member)
    app.router.add_get("/api/settings/claude", own_claude_state)
    app.router.add_post("/api/settings/claude", own_claude_switch)
    app.router.add_post("/api/settings/claude/change", own_claude_change)
    app.router.add_post("/api/settings/claude/share/preview", share_preview)
    app.router.add_post("/api/settings/claude/share", share_send)
    app.router.add_post("/api/settings/contact", save_contact)
    app.router.add_post("/api/settings/contact/archive", archive_contact)
    app.router.add_post("/api/settings/device/revoke", revoke)
    app.router.add_post("/api/settings/school/{system}", school_account_add)
    app.router.add_post("/api/settings/school/{system}/remove", school_account_remove)
    app.router.add_post("/api/settings/school/{system}/sync", school_account_sync)
    app.router.add_post("/api/settings/edupage", edupage_login)
    app.router.add_post("/api/settings/edupage/forget", edupage_forget)
    app.router.add_post("/api/settings/edupage/sync", edupage_sync)
    app.router.add_post("/api/settings/home", save_home)
    app.router.add_post("/api/settings/web", save_web)
    app.router.add_post("/api/settings/voice", save_voice)
    app.router.add_post("/api/settings/voice/preview", voice_preview)
    app.router.add_get("/api/settings/wiki/available", wiki_available)
    app.router.add_post("/api/settings/wiki", wiki_add)
    app.router.add_post("/api/settings/wiki/remove", wiki_remove)
    app.router.add_post("/api/settings/notify", save_notify)
    app.router.add_post("/api/settings/backup", save_backup)
    app.router.add_post("/api/settings/update/check", update_check)
    app.router.add_get("/api/settings/hass", hass_state)
    app.router.add_post("/api/settings/hass/discover", hass_discover)
    app.router.add_post("/api/settings/hass", hass_save)
    app.router.add_post("/api/settings/update/apply", update_apply)
    app.router.add_post("/api/settings/backup/now", backup_now)
    app.router.add_get("/api/settings/holidays/countries", holiday_countries)
    app.router.add_get("/api/settings/holidays/regions", holiday_regions)
    app.router.add_post("/api/settings/holidays", save_holidays)
