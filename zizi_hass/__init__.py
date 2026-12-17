"""The home's thermostats through Home Assistant, with the same results as zizi_tuya.

Home Assistant runs in a virtual machine on this Mac and talks to the devices (for Tuya
thermostats over the home network, Tuya Local); Zizi talks only to Home Assistant, since
these thermostats take one local connection at a time. Which thermostat is which comes
from $ZIZI_DATA/homeassistant/thermostats.json ({room name: climate entity}). Modes:
Home Assistant's "heat" is the thermostat's manual mode, "auto" its own program.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from zizi_core import credentials
from zizi_core.paths import DATA

FOLDER = DATA / "homeassistant"
THERMOSTATS = FOLDER / "thermostats.json"
CONNECTION = FOLDER / "connection.json"   # {"url": …}; the token is in credentials
URL = "http://homeassistant.local"
TOKEN = "homeassistant.token"
TIMEOUT = 15


class HassError(Exception):
    """Home Assistant could not be reached or refused; the message is safe to show a parent."""


def thermostats(path: Path = THERMOSTATS) -> dict[str, str]:
    return json.loads(path.read_text()) if path.exists() else {}


def url(path: Path = CONNECTION) -> str:
    try:
        return json.loads(path.read_text()).get("url") or URL
    except (OSError, ValueError):
        return URL


def _call(path: str, data: dict | None = None, method: str | None = None, base: str | None = None,
          token: str | None = None):
    request = urllib.request.Request((base or url()) + path,
                                     data=json.dumps(data).encode() if data is not None else None,
                                     method=method or ("POST" if data is not None else "GET"),
                                     headers={"Authorization": f"Bearer {token or credentials.get(TOKEN)}",
                                              "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read() or b"null")


def _clean_url(address: str) -> str:
    """"homeassistant.local:8123" → "http://homeassistant.local:8123" (no path, no trailing slash)."""
    address = (address or "").strip().rstrip("/") or URL
    if "://" not in address:
        address = "http://" + address
    parsed = urllib.parse.urlsplit(address)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HassError("Adresa Home Assistantu má tvar napríklad http://homeassistant.local:8123.")
    return f"{parsed.scheme}://{parsed.netloc}"


def discover(address: str, token: str | None = None) -> list[dict]:
    """The thermostats (climate entities) Home Assistant knows: [{"entity", "name", "current"}].
    *token* None: the one already saved."""
    base, token = _clean_url(address), token or credentials.get(TOKEN)
    if not token:
        raise HassError("Chýba prístupový token z Home Assistantu.")
    try:
        states = _call("/api/states", base=base, token=token)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise HassError("Home Assistant token neprijal. Vytvorte nový v profile → Zabezpečenie → "
                            "Dlhodobé prístupové tokeny.") from exc
        raise HassError(f"Home Assistant odpovedal chybou {exc.code}.") from exc
    except (OSError, ValueError) as exc:
        raise HassError(f"Home Assistant na adrese {base} neodpovedá. Beží a je to správna adresa?") from exc
    return sorted(({"entity": s["entity_id"], "name": s["attributes"].get("friendly_name") or s["entity_id"],
                    "current": s["attributes"].get("current_temperature")}
                   for s in states if s["entity_id"].startswith("climate.")), key=lambda t: t["name"])


def connect(address: str, token: str | None, rooms: dict[str, str]) -> None:
    """Save the address, the token and {room name: entity}; checks them against Home Assistant first.
    No rooms: Zizi stops using Home Assistant for heating."""
    base = _clean_url(address)
    known = {t["entity"] for t in discover(base, token)}
    rooms = {" ".join(str(name).split()): entity for name, entity in rooms.items() if str(name).strip()}
    unknown = [entity for entity in rooms.values() if entity not in known]
    if unknown:
        raise HassError(f"Home Assistant nepozná: {', '.join(unknown)}.")
    FOLDER.mkdir(parents=True, exist_ok=True)
    if token:
        credentials.put({TOKEN: token})
    CONNECTION.write_text(json.dumps({"url": base}))
    if rooms:
        THERMOSTATS.write_text(json.dumps(rooms, ensure_ascii=False, indent=2))
    elif THERMOSTATS.exists():   # kept aside, not deleted: choosing the rooms again restores it
        THERMOSTATS.replace(THERMOSTATS.with_suffix(".json.off"))


def _state(name: str, entity: str) -> dict:
    try:
        found = _call(f"/api/states/{entity}")
    except Exception as exc:   # Home Assistant down or the entity gone
        return {"name": name, "ok": False, "error": type(exc).__name__}
    if found["state"] in ("unavailable", "unknown"):
        return {"name": name, "ok": False, "error": found["state"]}
    a = found["attributes"]
    return {"name": name, "ok": True, "current": a.get("current_temperature"), "target": a.get("temperature"),
            "on": found["state"] != "off", "mode": "program" if found["state"] == "auto" else "manual"}


def status() -> list[dict]:
    return [_state(name, entity) for name, entity in thermostats().items()]


def change(name: str, target: int | None = None, on: bool | None = None, mode: str | None = None) -> dict:
    """Set what is given on the thermostat named *name*; returns its state afterwards."""
    entity = thermostats().get(name)
    if entity is None:
        return {"name": name, "ok": False, "error": "unknown thermostat"}
    try:
        if on is False:
            _call("/api/services/climate/set_hvac_mode", {"entity_id": entity, "hvac_mode": "off"})
        elif target is not None or mode is not None or on:
            # A program would overwrite a new temperature at its next step: a set temperature means
            # manual. Only switching on keeps the mode it had.
            before = _state(name, entity)
            kept = before["mode"] if before.get("ok") and before.get("on") else "manual"
            wanted = mode or ("manual" if target is not None else kept)
            _call("/api/services/climate/set_hvac_mode",
                  {"entity_id": entity, "hvac_mode": "auto" if wanted == "program" else "heat"})
            if target is not None:
                _call("/api/services/climate/set_temperature", {"entity_id": entity, "temperature": int(target)})
    except Exception as exc:
        return {"name": name, "ok": False, "error": type(exc).__name__}
    # The thermostat answers in a moment: read until it shows the change.
    for wait in (1, 1, 2, 2):
        time.sleep(wait)
        state = _state(name, entity)
        if state["ok"] and (target is None or state["target"] == target) and (on is None or state["on"] == on) \
                and (mode is None or state["mode"] == mode):
            break
    return state


def _scan() -> dict[str, str]:
    """{device id: address} of the Tuya devices announcing themselves on the home network. Only
    listens, so it never takes the one connection a thermostat allows away from Home Assistant."""
    import tinytuya
    found = tinytuya.deviceScan(False, maxretry=8, color=False, poll=False, byID=True)
    return {device: info["ip"] for device, info in found.items() if info.get("ip")}


def readdress(scan=_scan, keys: Path = DATA / "tuya" / "devices.json") -> list[str]:
    """After a power cut the router may hand the thermostats new addresses, and Tuya Local keeps
    looking at the old ones. Finds them again and gives Home Assistant the new addresses; returns
    the rooms that moved. The device behind an entry is known by its local key (tinytuya wizard)."""
    entries = [e for e in _call("/api/config/config_entries/entry") if e["domain"] == "tuya_local"]
    rooms = thermostats()
    lost = [e for e in entries if e["state"] != "loaded"
            or (e["title"] in rooms and not _state(e["title"], rooms[e["title"]])["ok"])]
    if not lost or not keys.exists():
        return []
    device_of = {d["key"]: d["id"] for d in json.loads(keys.read_text())}
    found = scan()
    moved = []
    for entry in lost:
        flow = _call("/api/config/config_entries/options/flow", {"handler": entry["entry_id"]})
        answers = {field["name"]: field.get("default") for field in flow.get("data_schema", [])}
        address = found.get(device_of.get(answers.get("local_key")))
        if not address or address == answers.get("host"):
            _call(f"/api/config/config_entries/options/flow/{flow['flow_id']}", method="DELETE")
            continue
        done = _call(f"/api/config/config_entries/options/flow/{flow['flow_id']}", {**answers, "host": address})
        if (done or {}).get("type") != "create_entry":   # Tuya Local tries the address first and may refuse it
            _call(f"/api/config/config_entries/options/flow/{flow['flow_id']}", method="DELETE")
            continue
        _call(f"/api/config/config_entries/entry/{entry['entry_id']}/reload", {})
        moved.append(entry["title"])
    return moved
