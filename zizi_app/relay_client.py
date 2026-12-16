"""This Mac's connection to the relay, for families with access from outside on.

frpc keeps a connection to relay.zizifamily.com (service/relay.py) and receives each
visitor's still-encrypted connection to the family's main name, handing it to the app's
https port here: the certificate and its key never leave this Mac. The relay's own
certificate is pinned (it comes from the zizifamily.com service over verified https).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import secrets
import signal
import subprocess
import urllib.request
from pathlib import Path

from zizi_core.paths import DATA, TOOLS

from . import tls

log = logging.getLogger("zizi_app.relay")

FRPC = TOOLS / "frp" / "current" / "frpc"
FOLDER = DATA / "relay-client"
ADMIN_PORT = 7402          # frpc's status page, on this Mac only


class RelayClient:
    def __init__(self, folder: Path = FOLDER, frpc: Path = FRPC):
        self.folder, self.frpc = folder, frpc
        self.process: subprocess.Popen | None = None
        self.config = ""
        self.password = secrets.token_urlsafe(16)

    def _write(self, name: str, token: str, relay: dict) -> str:
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        ca = self.folder / "relay.crt"
        ca.write_text(relay["ca"])
        return f"""serverAddr = "{relay['host']}"
serverPort = {int(relay['port'])}
user = "{name}"
metadatas.token = "{token}"
auth.token = "{relay['token']}"
transport.tls.trustedCaFile = "{ca}"
transport.tls.serverName = "{relay['host']}"
webServer.addr = "127.0.0.1"
webServer.port = {ADMIN_PORT}
webServer.user = "zizi"
webServer.password = "{self.password}"
log.to = "console"
log.level = "warn"

[[proxies]]
name = "zizi"
type = "https"
customDomains = ["{name}.zizifamily.com"]
localIP = "127.0.0.1"
localPort = {tls.HTTPS_PORTS[0]}
"""

    def _kill_leftover(self) -> None:
        """An frpc left running by an earlier start of the app (it outlives a crash)."""
        pid_file = self.folder / "frpc.pid"
        try:
            pid = int(pid_file.read_text())
            if "frpc" in subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True).stdout:
                os.kill(pid, signal.SIGTERM)
        except (OSError, ValueError):
            pass
        pid_file.unlink(missing_ok=True)

    def run(self, name: str, token: str, relay: dict) -> None:
        """Keep frpc running with this configuration (restarted when it changed or died)."""
        config = self._write(name, token, relay)
        if self.process and self.process.poll() is None and config == self.config:
            return
        self.stop()
        path = self.folder / "frpc.toml"
        path.touch(mode=0o600)
        path.write_text(config)
        log_file = open(self.folder / "frpc.log", "ab")
        self.process = subprocess.Popen([str(self.frpc), "-c", str(path)], stdout=log_file, stderr=log_file)
        (self.folder / "frpc.pid").write_text(str(self.process.pid))
        self.config = config
        log.info("relay: connecting")

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process, self.config = None, ""
        self._kill_leftover()

    def connected(self) -> bool:
        """Whether the relay has taken the family's name (frpc's own status)."""
        if not self.process or self.process.poll() is not None:
            return False
        request = urllib.request.Request(f"http://127.0.0.1:{ADMIN_PORT}/api/status")
        request.add_header("Authorization", "Basic " + base64.b64encode(f"zizi:{self.password}".encode()).decode())
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                proxies = json.loads(response.read()).get("https") or []
        except Exception:
            return False
        return any(p.get("status") == "running" for p in proxies)
