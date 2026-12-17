"""How full the zizifamily.com service is: families, DNS records, relay load and traffic.

    .venv/bin/python service/capacity.py

Limits, from the first to bite (December 2026, one relay cpx02 at 5.99 €/month):
- DNS records: each family has two (name, doma.name). Cloudflare's free plan allows about
  200 records in a zone created after September 2024 → about 90 families. Then: Cloudflare
  Pro (about 3,500 records), or the families' names in a subzone on a DNS service without
  such a limit.
- Worker requests: each Mac asks about 150 times a day (status every 10 minutes, its address
  every 6 hours); the free plan allows 100,000 a day → about 650 families. Workers Paid
  (5 $/month, 10 million a month) → about 2,000, then 0.30 $ per million.
- Relay: it only copies encrypted bytes. An active family outside home sends perhaps
  1–2 GB a month (voice answers are WAV); 22 TB included → over 10,000 families. Memory and
  CPU (1 vCPU, 1 GB) last into the high hundreds of connected Macs; a bigger server type is
  one line in relay.py and --replace.
"""

from __future__ import annotations

import datetime
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from zizi_core import credentials  # noqa: E402

DNS_LIMIT = 200          # Cloudflare free zone created after 2024-09-01
WORKER_FREE_PER_DAY = 100_000
CALLS_PER_FAMILY_PER_DAY = 150
RELAY = "zizi-relay-1"


def _get(base: str, path: str, token: str) -> dict:
    req = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def dns() -> tuple[int, int]:
    """(all records, families) in zizifamily.com; a family's records are <name> and doma.<name>."""
    token = credentials.get("cloudflare.dns_token")
    cf = "https://api.cloudflare.com/client/v4"
    zone = _get(cf, "/zones?name=zizifamily.com", token)["result"][0]
    records = _get(cf, f"/zones/{zone['id']}/dns_records?per_page=5000", token)["result"]
    names = {r["name"].removeprefix("doma.") for r in records if r["name"].startswith("doma.")}
    return len(records), len(names)


def relay() -> dict:
    token = credentials.get("hetzner.token")
    hz = "https://api.hetzner.cloud/v1"
    server = _get(hz, f"/servers?name={RELAY}", token)["servers"][0]
    end = datetime.datetime.now(datetime.timezone.utc)
    start = end - datetime.timedelta(days=7)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    series = _get(hz, f"/servers/{server['id']}/metrics?type=cpu,network&start={start:{fmt}}&end={end:{fmt}}&step=3600",
                  token)["metrics"]["time_series"]

    def peak(key: str) -> float:
        values = [float(v) for _, v in series.get(key, {}).get("values", []) if v not in (None, "NaN")]
        return max(values, default=0.0)

    return {"type": server["server_type"]["name"], "cpu_peak_percent": peak("cpu"),
            "out_peak_kbit": peak("network.0.bandwidth.out") * 8 / 1000,
            "traffic_gb": ((server.get("outgoing_traffic") or 0) + (server.get("ingoing_traffic") or 0)) / 1e9,
            "included_tb": int(server.get("included_traffic") or 0) / 1e12}


def main() -> None:
    records, families = dns()
    r = relay()
    calls = families * CALLS_PER_FAMILY_PER_DAY
    print(f"Families with an address: {families}")
    print(f"DNS records: {records} of about {DNS_LIMIT} ({records / DNS_LIMIT:.0%}); "
          f"room for about {(DNS_LIMIT - records) // 2} more families")
    print(f"Service requests: about {calls:,}/day of {WORKER_FREE_PER_DAY:,} free ({calls / WORKER_FREE_PER_DAY:.0%})")
    print(f"Relay {r['type']}: CPU peak {r['cpu_peak_percent']:.1f} % (7 days), outgoing peak {r['out_peak_kbit']:.0f} kbit/s, "
          f"traffic this month {r['traffic_gb']:.2f} GB of {r['included_tb']:.0f} TB")
    if records > DNS_LIMIT * 0.8:
        print("WARNING: DNS records above 80 % — move to Cloudflare Pro or a subzone soon.")
    if calls > WORKER_FREE_PER_DAY * 0.8:
        print("WARNING: service requests above 80 % of the free plan — switch to Workers Paid.")
    if r["cpu_peak_percent"] > 70:
        print("WARNING: relay CPU peaks above 70 % — choose a bigger server type in relay.py and --replace.")


if __name__ == "__main__":
    main()
