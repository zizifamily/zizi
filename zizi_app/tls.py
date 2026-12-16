"""HTTPS for the app: browsers let a page use the microphone only over https.

The name (e.g. zizi.example.sk) points to this Mac's home address, so it works only at home.
Let's Encrypt checks a TXT record that lego writes through the DNS provider's API
(DNS-01, any provider lego knows: websupport, cloudflare, …), so nothing has to be
reachable from the internet. lego renews when a third
of the certificate's life is left; the app checks once a day and swaps in a new
certificate without a restart.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import ssl
import subprocess
from pathlib import Path

from aiohttp import web

from zizi_core import credentials
from zizi_core.paths import DATA, TOOLS

log = logging.getLogger("zizi_app.tls")

LEGO = TOOLS / "lego" / "current" / "lego"
TLS_DIR = DATA / "tls"
DOMAIN_PATH = TLS_DIR / "domain"
HOME_PATH = TLS_DIR / "home"   # a second name that always points to this Mac at home (zizifamily.com)
# 443 so the address needs no port (macOS lets any user listen there); 8443 kept for
# devices that bookmarked the first address. Cookies ignore the port, so pairing carries over.
HTTPS_PORTS = (443, 8443)
CHECK_HOURS = 24
PROVIDER_PATH = TLS_DIR / "provider"   # lego's name of the DNS provider; websupport when missing
DNS_ENV = "tls.dns_env"                # the provider's API keys (JSON of lego's variables) in credentials
MOVED_PATH = TLS_DIR / "moved_from"   # earlier addresses, one per line: they redirect to the current one
# Before providers were configurable the Websupport keys were stored under their own names.
_OLD_WEBSUPPORT = {"WEBSUPPORT_API_KEY": "websupport.api_key", "WEBSUPPORT_SECRET": "websupport.secret"}


def domain() -> str | None:
    return DOMAIN_PATH.read_text().strip() if DOMAIN_PATH.exists() else None


def home_name() -> str | None:
    """The name the app uses to reach this Mac directly while it is on the home network."""
    return HOME_PATH.read_text().strip() if HOME_PATH.exists() and domain() else None


def moved_from() -> list[str]:
    return MOVED_PATH.read_text().split() if MOVED_PATH.exists() else []


def move_to(name: str) -> None:
    """Make *name* the address; the old one keeps answering (with its certificate, while it
    lasts) by sending browsers to the new one, so bookmarks and the home-screen app still lead there."""
    old = domain()
    TLS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    if old and old != name:
        MOVED_PATH.write_text("".join(f"{n}\n" for n in dict.fromkeys([*moved_from(), old]) if n != name))
    DOMAIN_PATH.write_text(name + "\n")


def redirect_for(host: str) -> str | None:
    """The current address when *host* (from the Host header) is an earlier one."""
    bare = host.rsplit(":", 1)[0].lower() if not host.startswith("[") else host
    return domain() if bare in moved_from() else None


def provider() -> str:
    return PROVIDER_PATH.read_text().strip() if PROVIDER_PATH.exists() else "websupport"


def cert_files(name: str) -> tuple[Path, Path]:
    return TLS_DIR / "certificates" / f"{name}.crt", TLS_DIR / "certificates" / f"{name}.key"


def dns_env(name: str) -> dict[str, str]:
    """The provider's API keys as lego's environment variables."""
    env = json.loads(credentials.get(DNS_ENV) or "{}")
    if not env and name == "websupport":
        env = {var: credentials.get(key) for var, key in _OLD_WEBSUPPORT.items() if credentials.get(key)}
    return env


def renew(name: str) -> bool:
    """Get or renew the certificate; True when lego finished without an error."""
    dns = provider()
    keys = dns_env(dns)
    if not keys:
        log.warning("HTTPS: chýbajú API kľúče poskytovateľa domény (%s), certifikát sa nedá získať", dns)
        return False
    env = {**os.environ, **keys, f"{dns.upper().replace('-', '_')}_PROPAGATION_TIMEOUT": "300"}
    # Let's Encrypt asks the provider's own servers, so wait only for those; this Mac's
    # resolver (Tailscale's 100.100.100.100) keeps "no such record" cached for minutes.
    done = subprocess.run(
        [str(LEGO), "--log.format", "text", "run", "--accept-tos", "--dns", dns,
         "--dns.propagation.disable-rns", "--dns.resolvers", "1.1.1.1:53,8.8.8.8:53",
         *[arg for n in [name, *filter(None, [home_name()])] for arg in ("--domains", n)],
         "--account-id", "zizi", "--path", str(TLS_DIR)],
        env=env, capture_output=True, text=True, timeout=900)
    if done.returncode != 0:
        log.warning("HTTPS: lego failed: %s", done.stderr.strip()[-500:])
    return done.returncode == 0


_VAR_RE = re.compile(r'^\s*-\s*"([A-Z0-9_]+)":\s*(.+)$')


def provider_variables(name: str) -> list[tuple[str, str]]:
    """(variable, description) of the credentials lego asks for, aliases left out."""
    done = subprocess.run([str(LEGO), "dnshelp", "-c", name], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        raise SystemExit(f"Poskytovateľa „{name}“ lego nepozná. Zoznam: {LEGO} dnshelp")
    section, out = "", []
    for line in done.stdout.splitlines():
        if line.strip().endswith(":") and not line.startswith(" "):
            section = line.strip().rstrip(":")
        found = _VAR_RE.match(line)
        if section == "Credentials" and found and not found.group(2).startswith("Alias"):
            out.append((found.group(1), found.group(2).strip()))
    return out


def setup() -> None:
    """Run by a parent in a terminal on the Mac (secrets are never shown):

        .venv/bin/python -m zizi_app.tls
    """
    from getpass import getpass
    TLS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = domain() or input("Adresa Zizi (napr. zizi.vasadomena.sk): ").strip().lower()
    if not name:
        raise SystemExit("Bez adresy sa certifikát vydať nedá.")
    DOMAIN_PATH.write_text(name + "\n")
    dns = input(f"Poskytovateľ domény podľa lego (napr. websupport, cloudflare) [{provider()}]: ").strip() or provider()
    print("Vyplň, čo máš (prázdne preskočí); stačí to, čo poskytovateľ vyžaduje:")
    keys = {}
    for var, about in provider_variables(dns):
        value = getpass(f"  {var} – {about}: ").strip()
        if value:
            keys[var] = value
    if not keys:
        raise SystemExit("Bez API kľúčov poskytovateľa sa certifikát vydať nedá.")
    PROVIDER_PATH.write_text(dns + "\n")
    credentials.put({DNS_ENV: json.dumps(keys)})
    print(f"Kľúče sú uložené na tomto Macu. Žiadam o certifikát pre {name} (asi minútu)…")
    if not renew(name):
        raise SystemExit("Certifikát sa nepodaril – podrobnosti sú v logu appky.")
    print(f"Certifikát je hotový. Po reštarte appky pobeží Zizi na https://{name}")


async def keep_https(runner: web.AppRunner, hosts: list[str] | str) -> None:
    """Serve https once a certificate exists and keep it fresh."""
    name = domain()
    if not name:
        return
    crt, key = cert_files(name)
    context, stamp = None, None
    while True:
        await asyncio.to_thread(renew, name)
        if crt.exists() and key.exists() and crt.stat().st_mtime != stamp:
            if context is None:
                context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
                context.load_cert_chain(crt, key)
                _serve_moved(context)
                for host in hosts if isinstance(hosts, list) else [hosts]:
                    for port in HTTPS_PORTS:
                        await web.TCPSite(runner, host, port, ssl_context=context).start()
                log.info("HTTPS: https://%s", name)
            else:
                # New handshakes pick up the renewed certificate; open connections keep theirs.
                context.load_cert_chain(crt, key)
                log.info("HTTPS: certificate renewed")
            stamp = crt.stat().st_mtime
        await asyncio.sleep(CHECK_HOURS * 3600)


def _serve_moved(context: ssl.SSLContext) -> None:
    """Answer the earlier addresses with their own certificates (chosen by the name the browser asks for)."""
    others = {}
    for old in moved_from():
        crt, key = cert_files(old)
        if crt.exists() and key.exists():
            others[old] = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            others[old].load_cert_chain(crt, key)

    def pick(sock, server_name, _):
        if server_name in others:
            sock.context = others[server_name]
    if others:
        context.sni_callback = pick


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    setup()
