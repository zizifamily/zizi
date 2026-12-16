"""Set up the relay for access from outside (frps on a small Hetzner server, relay.zizifamily.com).

    .venv/bin/python service/relay.py

The relay forwards each visitor's connection by the name it asks for (TLS SNI) to that
family's Mac without decrypting it; the certificate and its key stay on the Mac. Macs log
in over TLS with a certificate made here and pinned in the app; before a Mac may log in or
take a name, the relay asks the service at api.zizifamily.com (worker.js), which allows only
families with access from outside on, and only their own name.

Nothing on the server needs care: it is set up entirely from cloud-init, so a broken or
outdated relay is replaced by running this again with --replace. There is no SSH from the
internet; the firewall opens it only on request (--ssh-from <ip>) for a look inside.
Uses credentials hetzner.token (a project of its own, so it never sees other servers),
cloudflare.dns_token and zizifamily.admin_token; keeps its secrets in data/relay.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import secrets
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from zizi_core import credentials  # noqa: E402
from zizi_core.paths import DATA  # noqa: E402

HETZNER = "https://api.hetzner.cloud/v1"
CLOUDFLARE = "https://api.cloudflare.com/client/v4"
SERVICE = "https://api.zizifamily.com"
ZONE, HOST = "zizifamily.com", "relay.zizifamily.com"
NAME, SERVER_TYPE, LOCATION, IMAGE = "zizi-relay-1", "cpx02", "nbg1", "debian-13"
CONTROL_PORT = 7000          # Macs connect here; visitors come on 443
FRP_VERSION = "0.72.1"
FRP_SHA256 = "2cd1ea94ad059d457d52a74a5346fa7807ed196187405e834f5547df20ee4394"   # frp_0.72.1_linux_amd64.tar.gz
FOLDER = DATA / "relay"


def _request(method: str, url: str, token: str, body: dict | None = None, auth: str = "Bearer") -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Authorization": f"{auth} {token}", "Content-Type": "application/json",
                                          "User-Agent": "zizi"})
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            text = response.read()
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"{method} {url}: {exc.code} {exc.read()[:300]!r}")
    return json.loads(text) if text else {}


def hetzner(method: str, path: str, body: dict | None = None) -> dict:
    return _request(method, HETZNER + path, credentials.get("hetzner.token"), body)


def relay_secrets() -> dict:
    """The relay's certificate (pinned by the Macs), its login token and the service's secret path."""
    FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = FOLDER / "secrets.json"
    if path.exists():
        return json.loads(path.read_text())
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    ssh = ed25519.Ed25519PrivateKey.generate()
    found = {
        "cert": cert.public_bytes(serialization.Encoding.PEM).decode(),
        "key": key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode(),
        "token": secrets.token_urlsafe(24),
        "plugin": secrets.token_urlsafe(32),
        "ssh_private": ssh.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                         serialization.NoEncryption()).decode(),
        "ssh_public": ssh.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                                    serialization.PublicFormat.OpenSSH).decode(),
    }
    fd_path = FOLDER / "secrets.tmp"
    fd_path.touch(mode=0o600)
    fd_path.write_text(json.dumps(found))
    fd_path.replace(path)
    (FOLDER / "ssh_key").write_text(found["ssh_private"])
    (FOLDER / "ssh_key").chmod(0o600)
    return found


def frps_toml(found: dict, key_file: str, cert_file: str = "/etc/frp/relay.crt",
              control_port: int = CONTROL_PORT, visitor_port: int = 443) -> str:
    return f"""bindPort = {control_port}
vhostHTTPSPort = {visitor_port}
auth.method = "token"
auth.token = "{found['token']}"
transport.tls.force = true
transport.tls.certFile = "{cert_file}"
transport.tls.keyFile = "{key_file}"
log.to = "console"
log.level = "warn"

[[httpPlugins]]
name = "zizi"
addr = "{SERVICE}"
path = "/frp/{found['plugin']}"
ops = ["Login", "NewProxy"]
"""


def cloud_init(found: dict) -> str:
    """The whole server, written at its first start."""
    unit = """[Unit]
Description=Zizi relay (frps)
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/local/bin/frps -c /etc/frp/frps.toml
Restart=always
RestartSec=3
DynamicUser=yes
LoadCredential=relay.key:/etc/frp/relay.key
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
"""
    files = [
        # systemd hands the key to the service's throwaway user (DynamicUser) under /run/credentials.
        ("/etc/frp/frps.toml", frps_toml(found, "/run/credentials/frps.service/relay.key"), "0644"),
        ("/etc/frp/relay.crt", found["cert"], "0644"),
        ("/etc/frp/relay.key", found["key"], "0600"),
        ("/etc/systemd/system/frps.service", unit, "0644"),
        ("/etc/apt/apt.conf.d/52zizi-reboot", 'Unattended-Upgrade::Automatic-Reboot "true";\n'
                                              'Unattended-Upgrade::Automatic-Reboot-Time "04:30";\n', "0644"),
    ]
    tarball = f"frp_{FRP_VERSION}_linux_amd64"
    url = f"https://github.com/fatedier/frp/releases/download/v{FRP_VERSION}/{tarball}.tar.gz"
    lines = ["#cloud-config", "package_update: true", "package_upgrade: true",
             "packages: [unattended-upgrades]", "write_files:"]
    for path, content, mode in files:
        lines += [f"  - path: {path}", f"    permissions: '{mode}'", "    content: |"]
        lines += [f"      {line}" for line in content.splitlines()]
    lines += ["runcmd:",
              f"  - curl -fsSL -o /tmp/frp.tgz {url}",
              f"  - echo '{FRP_SHA256}  /tmp/frp.tgz' | sha256sum -c -",
              f"  - tar -xzf /tmp/frp.tgz -C /tmp && install -m 0755 /tmp/{tarball}/frps /usr/local/bin/frps",
              "  - systemctl daemon-reload && systemctl enable --now frps",
              "  - systemctl enable --now unattended-upgrades"]
    return "\n".join(lines) + "\n"


def firewall(ssh_from: str | None) -> int:
    rules = [{"direction": "in", "protocol": "tcp", "port": port, "source_ips": ["0.0.0.0/0", "::/0"]}
             for port in ("443", str(CONTROL_PORT))]
    rules.append({"direction": "in", "protocol": "icmp", "source_ips": ["0.0.0.0/0", "::/0"]})
    if ssh_from:
        rules.append({"direction": "in", "protocol": "tcp", "port": "22", "source_ips": [f"{ssh_from}/32"]})
    found = hetzner("GET", "/firewalls?name=zizi-relay")["firewalls"]
    if found:
        hetzner("POST", f"/firewalls/{found[0]['id']}/actions/set_rules", {"rules": rules})
        return found[0]["id"]
    return hetzner("POST", "/firewalls", {"name": "zizi-relay", "rules": rules})["firewall"]["id"]


def server(found: dict, firewall_id: int, replace: bool) -> str:
    """The relay's IPv4 address, creating the server when there is none."""
    existing = hetzner("GET", f"/servers?name={NAME}")["servers"]
    if existing and replace:
        hetzner("DELETE", f"/servers/{existing[0]['id']}")
        time.sleep(10)
        existing = []
    if existing:
        return existing[0]["public_net"]["ipv4"]["ip"]
    keys = hetzner("GET", "/ssh_keys?name=zizi-relay")["ssh_keys"]
    key_id = keys[0]["id"] if keys else hetzner(
        "POST", "/ssh_keys", {"name": "zizi-relay", "public_key": found["ssh_public"]})["ssh_key"]["id"]
    made = hetzner("POST", "/servers", {
        "name": NAME, "server_type": SERVER_TYPE, "location": LOCATION, "image": IMAGE,
        "ssh_keys": [key_id], "firewalls": [{"firewall": firewall_id}], "user_data": cloud_init(found),
        "labels": {"app": "zizi", "role": "relay"},
        "public_net": {"enable_ipv4": True, "enable_ipv6": True}})
    print("Server sa zakladá…")
    for _ in range(60):
        state = hetzner("GET", f"/servers/{made['server']['id']}")["server"]
        if state["status"] == "running":
            return state["public_net"]["ipv4"]["ip"]
        time.sleep(5)
    raise SystemExit("Server sa nespustil včas.")


def point_name(ip: str) -> None:
    token = credentials.get("cloudflare.dns_token")
    zone = _request("GET", f"{CLOUDFLARE}/zones?name={ZONE}", token)["result"][0]["id"]
    record = {"type": "A", "name": HOST, "content": ip, "ttl": 300, "proxied": False}
    found = _request("GET", f"{CLOUDFLARE}/zones/{zone}/dns_records?type=A&name={HOST}", token)["result"]
    if found:
        _request("PUT", f"{CLOUDFLARE}/zones/{zone}/dns_records/{found[0]['id']}", token, record)
    else:
        _request("POST", f"{CLOUDFLARE}/zones/{zone}/dns_records", token, record)


def tell_service(found: dict, ip: str) -> None:
    _request("POST", f"{SERVICE}/v1/relay", credentials.get("zizifamily.admin_token"), {
        "ip": ip, "port": CONTROL_PORT, "token": found["token"], "ca": found["cert"],
        "plugin_hash": hashlib.sha256(found["plugin"].encode()).hexdigest()})


def wait_ready(found: dict, ip: str) -> None:
    """Until the relay answers its control port with the pinned certificate."""
    context = ssl.create_default_context(cadata=found["cert"])
    for _ in range(90):
        try:
            with socket.create_connection((ip, CONTROL_PORT), timeout=5) as raw:
                # frp's TLS starts after one marker byte (0x17) from the client.
                raw.sendall(b"\x17")
                with context.wrap_socket(raw, server_hostname=HOST):
                    print(f"Relay beží: {HOST} ({ip})")
                    return
        except (OSError, ssl.SSLError):
            time.sleep(10)
    raise SystemExit("Relay neodpovedá – pozri sa dnu: service/relay.py --ssh-from <tvoja IP>")


def main() -> None:
    parser = argparse.ArgumentParser(prog="service/relay.py")
    parser.add_argument("--replace", action="store_true", help="zahodiť server a založiť nový")
    parser.add_argument("--ssh-from", help="dočasne povoliť SSH z tejto IP (bez nej SSH zavrieť)")
    args = parser.parse_args()
    for key in ("hetzner.token", "cloudflare.dns_token", "zizifamily.admin_token"):
        if not credentials.get(key):
            raise SystemExit(f"Chýba {key}: python -m zizi_core.credentials {key}")
    found = relay_secrets()
    ip = server(found, firewall(args.ssh_from), args.replace)
    point_name(ip)
    tell_service(found, ip)
    wait_ready(found, ip)


if __name__ == "__main__":
    main()
