"""The family's own address on zizifamily.com (e.g. k7f3qx.zizifamily.com), for families
without a domain of their own.

The zizifamily.com service (service/worker.js) gives each family a name and a token. With
them this Mac keeps the name pointed at its home address and gets the https certificate
through the service (lego's httpreq provider), so a family needs no DNS account or keys.
Only the private home address is published, so the name works at home; with access from
outside on, the main name goes to the relay instead (relay_client.py) while doma.<name>
stays home, and it falls back home within a minute or two when the relay is down.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import socket
import urllib.request

from zizi_core import credentials

from . import tls
from .relay_client import RelayClient

log = logging.getLogger("zizi_app.family_address")

SERVICE = "https://api.zizifamily.com"
ZONE = "zizifamily.com"
CHECK_SECONDS = 60       # the address and the relay connection
STATUS_MINUTES = 10      # whether access from outside is on (the service)
REFRESH_HOURS = 6        # sent again now and then, in case the record was changed by hand
USER_AGENT = "zizi"      # Cloudflare turns away Python's default one (error 1010)


def family() -> tuple[str, str] | None:
    """(name, token) when this Mac uses a zizifamily.com address."""
    env = tls.dns_env(tls.provider())
    if tls.provider() != "httpreq" or not env.get("HTTPREQ_ENDPOINT", "").startswith(SERVICE):
        return None
    return env["HTTPREQ_USERNAME"], env["HTTPREQ_PASSWORD"]


def join(name: str, token: str) -> str:
    """Use the family's zizifamily.com name for https; returns the address."""
    address = f"{name}.{ZONE}"
    tls.move_to(address)
    tls.HOME_PATH.write_text(f"doma.{address}\n")
    tls.PROVIDER_PATH.write_text("httpreq\n")
    credentials.put({tls.DNS_ENV: json.dumps({"HTTPREQ_ENDPOINT": f"{SERVICE}/acme",
                                              "HTTPREQ_USERNAME": name, "HTTPREQ_PASSWORD": token})})
    return address


def home_address() -> str | None:
    """This Mac's address on the home network (the one its default route uses)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("1.1.1.1", 53))   # picks the route only; nothing is sent
        except OSError:
            return None
        ip = s.getsockname()[0]
    return ip if ipaddress.ip_address(ip).is_private and not ip.startswith("100.") else None


def _call(name: str, token: str, path: str, data: dict | None, opener) -> dict:
    auth = base64.b64encode(f"{name}:{token}".encode()).decode()
    request = urllib.request.Request(f"{SERVICE}{path}", data=json.dumps(data).encode() if data is not None else None,
                                     method="POST" if data is not None else "GET",
                                     headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json",
                                              "User-Agent": USER_AGENT})
    with opener(request, timeout=20) as response:
        return json.loads(response.read())


def report(name: str, token: str, ip: str, via: str = "home", opener=urllib.request.urlopen) -> bool:
    """Point the names at this Mac; via "relay" sends the main name to the relay."""
    try:
        return _call(name, token, "/v1/address", {"ip": ip, "via": via}, opener).get("ip") == ip
    except Exception as exc:   # offline or the service is down: the next check tries again
        log.warning("zizifamily.com: address not updated: %s", type(exc).__name__)
        return False


def status(name: str, token: str, opener=urllib.request.urlopen) -> dict | None:
    """{"outside": bool, "relay": {...} or None} from the service; None when it cannot be asked."""
    try:
        return _call(name, token, "/v1/family", None, opener)
    except Exception as exc:
        log.warning("zizifamily.com: status unknown: %s", type(exc).__name__)
        return None


# What the settings show: whether access from outside is on and whether it works right now.
STATE = {"outside": False, "connected": False}


async def _connected(relay: RelayClient, wait: int = 15) -> bool:
    """Whether the relay carries the name, giving a fresh connection a few seconds."""
    for _ in range(wait):
        if await asyncio.to_thread(relay.connected):
            return True
        if not relay.process or relay.process.poll() is not None:
            return False
        await asyncio.sleep(1)
    return False


async def keep_address(relay: RelayClient | None = None) -> None:
    """Point the family's names at this Mac, and the main name at the relay while connected there."""
    relay = relay or RelayClient()
    sent, age, known, asked, misses = None, 0.0, None, 0.0, 0
    try:
        while True:
            joined = family()
            if joined and (known is None or asked >= STATUS_MINUTES * 60):
                known = await asyncio.to_thread(status, *joined) or known
                asked = 0.0
            outside = bool(joined and known and known.get("outside") and known.get("relay"))
            if outside:
                await asyncio.to_thread(relay.run, *joined, known["relay"])
            else:
                await asyncio.to_thread(relay.stop)
            connected = outside and await _connected(relay)
            misses = 0 if connected else misses + 1
            STATE.update(outside=outside, connected=connected)
            ip = home_address() if joined else None
            # One failed check (a reconnect, an app restart) does not send everyone home yet.
            via = "relay" if connected or (outside and sent and sent[1] == "relay" and misses < 2) else "home"
            want = (ip, via)
            if ip and (want != sent or age >= REFRESH_HOURS * 3600):
                if await asyncio.to_thread(report, *joined, *want):
                    log.info("zizifamily.com: %s.%s -> %s", joined[0], ZONE, "relay" if via == "relay" else ip)
                    sent, age = want, 0.0
            age += CHECK_SECONDS
            asked += CHECK_SECONDS
            await asyncio.sleep(CHECK_SECONDS)
    finally:
        await asyncio.to_thread(relay.stop)


def setup() -> None:
    """Run by a parent in a terminal on the Mac (the token is never shown):

        .venv/bin/python -m zizi_app.family_address
    """
    from getpass import getpass
    name = input(f"Meno rodiny na {ZONE} (napr. k7f3qx): ").strip().lower()
    token = getpass("Kľúč rodiny (nezobrazuje sa): ").strip()
    if not name or not token:
        raise SystemExit("Bez mena a kľúča rodiny sa adresa nastaviť nedá.")
    ip = home_address()
    if not ip or not report(name, token, ip):
        raise SystemExit("Služba zizifamily.com meno alebo kľúč neprijala (alebo Mac nie je na domácej sieti).")
    address = join(name, token)
    print(f"{address} ukazuje na {ip}. Žiadam o certifikát (asi minútu)…")
    if not tls.renew(address):
        raise SystemExit("Certifikát sa nepodaril – podrobnosti sú v logu appky.")
    print(f"Hotovo. Po reštarte appky pobeží Zizi na https://{address}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    setup()
