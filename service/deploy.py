"""Deploy the family-address Worker (service/worker.js) to api.zizifamily.com.

    .venv/bin/python service/deploy.py

Uses the Cloudflare tokens stored on this Mac (credentials cloudflare.deploy_token for the
upload, cloudflare.dns_token handed to the Worker as its only DNS key); creates the KV
store and our admin token (credentials zizifamily.admin_token) the first time.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from zizi_core import credentials  # noqa: E402

API = "https://api.cloudflare.com/client/v4"
ZONE, SCRIPT, HOST, KV_TITLE = "zizifamily.com", "zizi-family", "api.zizifamily.com", "zizi-family"


def call(method: str, path: str, token: str, body: bytes | None = None, content_type: str = "application/json"):
    req = urllib.request.Request(API + path, data=body, method=method,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": content_type})
    try:
        answer = json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as exc:
        answer = json.load(exc)
    if not answer.get("success"):
        raise SystemExit(f"{method} {path}: {answer.get('errors')}")
    return answer["result"]


def main() -> None:
    token, dns_token = credentials.get("cloudflare.deploy_token"), credentials.get("cloudflare.dns_token")
    if not (token and dns_token):
        raise SystemExit("Chýbajú tokeny: python -m zizi_core.credentials cloudflare.deploy_token cloudflare.dns_token")
    account = call("GET", "/accounts", token)[0]["id"]
    zone = call("GET", f"/zones?name={ZONE}", token)[0]["id"]

    spaces = call("GET", f"/accounts/{account}/storage/kv/namespaces?per_page=100", token)
    space = next((s["id"] for s in spaces if s["title"] == KV_TITLE), None) or call(
        "POST", f"/accounts/{account}/storage/kv/namespaces", token, json.dumps({"title": KV_TITLE}).encode())["id"]

    admin = credentials.get("zizifamily.admin_token")
    if not admin:
        admin = secrets.token_urlsafe(32)
        credentials.put({"zizifamily.admin_token": admin})

    metadata = {"main_module": "worker.js", "compatibility_date": "2026-11-01", "bindings": [
        {"type": "kv_namespace", "name": "FAMILIES", "namespace_id": space},
        {"type": "plain_text", "name": "ZONE_ID", "text": zone},
        {"type": "secret_text", "name": "CF_DNS_TOKEN", "text": dns_token},
        {"type": "secret_text", "name": "ADMIN_TOKEN_HASH", "text": hashlib.sha256(admin.encode()).hexdigest()}]}
    # Sharing changes (POST /v1/share): a GitHub token allowed only to write issues on
    # zizifamily/zizi, and a Discord channel webhook; without them sharing answers "not set up".
    for key, name in (("github.share_token", "GITHUB_SHARE_TOKEN"), ("discord.share_webhook", "DISCORD_SHARE_WEBHOOK")):
        if credentials.get(key):
            metadata["bindings"].append({"type": "secret_text", "name": name, "text": credentials.get(key)})
    boundary = uuid.uuid4().hex
    code = (Path(__file__).resolve().parent / "worker.js").read_bytes()
    body = b"".join([
        f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\nContent-Type: application/json\r\n\r\n'.encode(),
        json.dumps(metadata).encode(),
        f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="worker.js"; filename="worker.js"\r\n'
        f'Content-Type: application/javascript+module\r\n\r\n'.encode(),
        code, f"\r\n--{boundary}--\r\n".encode()])
    call("PUT", f"/accounts/{account}/workers/scripts/{SCRIPT}", token, body, f"multipart/form-data; boundary={boundary}")
    call("PUT", f"/accounts/{account}/workers/domains", token,
         json.dumps({"hostname": HOST, "service": SCRIPT, "zone_id": zone, "environment": "production"}).encode())
    print(f"Nasadené: https://{HOST}")


if __name__ == "__main__":
    main()
