"""The home's Tuya (Smart Life) thermostats, read and set over the home network.

Runs in the Zizi virtualenv, where tinytuya is; the Hermes plugin calls it as
``python -m zizi_tuya`` and gets JSON back. Local keys come from data/tuya/devices.json
(``tinytuya wizard``), addresses from snapshot.json (``tinytuya scan``). A thermostat
that got another address from the router is found again by its broadcast and the new
address is kept in addresses.json.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

import tinytuya

from zizi_core.db import DEFAULT_DB_PATH

DIR = DEFAULT_DB_PATH.parent / "tuya"
TIMEOUT = 3
# A thermostat takes only a few connections at once; the Smart Life app may hold one for a moment.
ATTEMPTS = 3
_ADDRESSES = DIR / "addresses.json"


def _load(name: str, default):
    path = DIR / name
    return json.loads(path.read_text()) if path.exists() else default


def name_of(device: dict) -> str:
    """"Obyvacka termostat" -> "Obyvacka": every one of them is a thermostat."""
    words = [w for w in device["name"].split() if w.lower() not in ("termostat", "thermostat")]
    return " ".join(words) or device["name"]


def devices() -> list[dict]:
    snapshot = {d["id"]: d for d in _load("snapshot.json", {}).get("devices", [])}
    moved = _load("addresses.json", {})
    out = []
    for d in _load("devices.json", []):
        seen = snapshot.get(d["id"], {})
        codes = {m["code"]: (dps, (m.get("values") or {}).get("scale", 0)) for dps, m in (d.get("mapping") or {}).items()}
        out.append({"id": d["id"], "key": d["key"], "name": name_of(d), "codes": codes,
                    "ip": moved.get(d["id"]) or seen.get("ip") or d.get("ip"),
                    "version": float(seen.get("ver") or d.get("version") or 3.4)})
    return out


def _device(d: dict, ip: str) -> tinytuya.Device:
    return tinytuya.Device(d["id"], ip, d["key"], version=d["version"], connection_timeout=TIMEOUT,
                           connection_retry_limit=1, connection_retry_delay=0)


def _talk(d: dict, ask):
    """ask(device) on the known address, a few times; once more on a rediscovered one if that fails."""
    reply = {"Error": "no address"}
    for attempt in range(ATTEMPTS if d["ip"] else 0):
        if attempt:
            time.sleep(attempt)
        reply = ask(_device(d, d["ip"])) or {}
        if "Error" not in reply:
            return reply
    found = tinytuya.find_device(d["id"])
    if not found or not found.get("ip") or found["ip"] == d["ip"]:
        return reply
    moved = _load("addresses.json", {})
    moved[d["id"]] = d["ip"] = found["ip"]
    _ADDRESSES.write_text(json.dumps(moved))
    return ask(_device(d, d["ip"]))


def _state(d: dict, reply: dict) -> dict:
    if "Error" in reply or "dps" not in reply:
        return {"name": d["name"], "ok": False, "error": str(reply.get("Error") or reply)}
    dps = reply["dps"]

    def value(code):
        key, scale = d["codes"].get(code, (None, 0))
        raw = dps.get(key)
        return raw / 10 ** scale if isinstance(raw, (int, float)) and not isinstance(raw, bool) and scale else raw

    return {"name": d["name"], "ok": True, "current": value("temp_current"), "target": value("temp_set"),
            "on": value("switch"), "mode": value("mode")}


def status() -> list[dict]:
    found = devices()
    with ThreadPoolExecutor(len(found) or 1) as pool:
        return list(pool.map(lambda d: _state(d, _talk(d, lambda dev: dev.status())), found))


def change(name: str, target: int | None = None, on: bool | None = None, mode: str | None = None) -> dict:
    """Set what is given on the thermostat named *name*; returns its state afterwards."""
    d = next((d for d in devices() if d["name"] == name), None)
    if d is None:
        return {"name": name, "ok": False, "error": "unknown thermostat"}
    data = {}
    if on is not None:
        data[d["codes"]["switch"][0]] = on
    if target is not None:
        # A program would overwrite the new temperature at its next step: a set temperature means manual.
        data[d["codes"]["mode"][0]] = mode or "manual"
        data[d["codes"]["temp_set"][0]] = int(target)
    elif mode is not None:
        data[d["codes"]["mode"][0]] = mode
    reply = _talk(d, lambda dev: dev.set_multiple_values(data))
    if "Error" in (reply or {}):
        return {"name": name, "ok": False, "error": str(reply["Error"])}
    # A thermostat may still report the old values for a moment: read until it shows the change.
    for wait in (0, 1, 2):
        time.sleep(wait)
        state = _state(d, _talk(d, lambda dev: dev.status()))
        if state["ok"] and (target is None or state["target"] == target) and (on is None or state["on"] == on):
            break
    return state
