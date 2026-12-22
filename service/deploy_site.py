"""Publish the public web page (site/) at https://zizifamily.com and www.zizifamily.com.

    .venv/bin/python service/deploy_site.py

The page is served by a small Cloudflare Worker (zizi-web) with the files built in, on the
routes zizifamily.com/* and www.zizifamily.com/*; the DNS records stay as they are, and the
family addresses (<name>.zizifamily.com) and api.zizifamily.com are not touched.
Parts marked data-draft (the forum until it exists) are left out of what is published.
Uses the Cloudflare tokens stored on this Mac: cloudflare.deploy_token for the Worker and
its routes, cloudflare.dns_token to look up the zone.
"""

from __future__ import annotations

import base64
import json
import re
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from zizi_core import credentials  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import site_languages  # noqa: E402
import site_seo  # noqa: E402

API = "https://api.cloudflare.com/client/v4"
SITE = Path(__file__).resolve().parent.parent / "site"
SCRIPT, ZONE = "zizi-web", "zizifamily.com"
ROUTES = ("zizifamily.com/*", "www.zizifamily.com/*")
TYPES = {".html": "text/html; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
         ".txt": "text/plain; charset=utf-8", ".xml": "application/xml; charset=utf-8"}


DISCORD = "https://discord.gg/Mp9Ykz7vPv"   # the community invite; zizifamily.com/discord points here

def call(method: str, path: str, token: str, body: bytes | None = None, content_type: str = "application/json"):
    req = urllib.request.Request(API + path, data=body, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": content_type, "User-Agent": "zizi-deploy"})
    try:
        answer = json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as exc:
        answer = json.load(exc)
    if not answer.get("success"):
        raise SystemExit(f"{method} {path}: {answer.get('errors')}")
    return answer["result"]


def published_html(text: str) -> str:
    """The page without its drafts: elements carrying data-draft, with everything inside."""
    return re.sub(r'<(\w+)[^>]*\bdata-draft\b[^>]*>.*?</\1>\n?', "", text, flags=re.S)


def worker_source() -> str:
    files = {}
    for path in sorted(SITE.iterdir()):
        if path.suffix not in TYPES:
            continue
        data = path.read_bytes()
        if path.suffix == ".html":
            data = published_html(data.decode()).encode()
        files["/" + path.name] = {"type": TYPES[path.suffix], "body": base64.b64encode(data).decode()}
    for name, text in (("robots.txt", site_seo.robots()), ("sitemap.xml", site_seo.sitemap())):
        files["/" + name] = {"type": TYPES[Path(name).suffix], "body": base64.b64encode(text.encode()).decode()}
    return """const FILES = %s;
const bytes = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
export default {
  async fetch(request) {
    const url = new URL(request.url);
    if (url.hostname === "www.zizifamily.com") {
      url.hostname = "zizifamily.com";
      return Response.redirect(url.toString(), 301);
    }
    if (url.pathname === "/discord") return Response.redirect("%s", 302);
    if (url.pathname === "/install.sh" || url.pathname === "/uninstall.sh")
      return Response.redirect("https://raw.githubusercontent.com/zizifamily/zizi/main" + url.pathname, 302);
    const path = %s[url.pathname] || url.pathname;
    const file = FILES[path];
    if (!file) return Response.redirect("https://zizifamily.com/", 302);
    return new Response(bytes(file.body), { headers: {
      "content-type": file.type,
      "cache-control": "public, max-age=300",
      "x-content-type-options": "nosniff",
      "referrer-policy": "strict-origin-when-cross-origin",
    } });
  },
};
""" % (json.dumps(files), DISCORD, json.dumps(site_languages.pages()))


def main() -> None:
    token, dns_token = credentials.get("cloudflare.deploy_token"), credentials.get("cloudflare.dns_token")
    if not (token and dns_token):
        raise SystemExit("Chýbajú tokeny: python -m zizi_core.credentials cloudflare.deploy_token cloudflare.dns_token")
    account = call("GET", "/accounts", token)[0]["id"]
    zone = call("GET", f"/zones?name={ZONE}", dns_token)[0]["id"]

    boundary = uuid.uuid4().hex
    metadata = {"main_module": "worker.js", "compatibility_date": "2026-11-01"}
    parts = [
        (f'Content-Disposition: form-data; name="metadata"\r\nContent-Type: application/json\r\n\r\n'
         f"{json.dumps(metadata)}"),
        (f'Content-Disposition: form-data; name="worker.js"; filename="worker.js"\r\n'
         f"Content-Type: application/javascript+module\r\n\r\n{worker_source()}"),
    ]
    body = "".join(f"--{boundary}\r\n{part}\r\n" for part in parts) + f"--{boundary}--\r\n"
    call("PUT", f"/accounts/{account}/workers/scripts/{SCRIPT}", token, body.encode(),
         f"multipart/form-data; boundary={boundary}")

    existing = {r["pattern"]: r for r in call("GET", f"/zones/{zone}/workers/routes", token)}
    for pattern in ROUTES:
        route = existing.get(pattern)
        if route is None:
            call("POST", f"/zones/{zone}/workers/routes", token,
                 json.dumps({"pattern": pattern, "script": SCRIPT}).encode())
        elif route.get("script") != SCRIPT:
            raise SystemExit(f"Cesta {pattern} už patrí inému Workeru ({route.get('script')}).")
    print("Zverejnené: https://zizifamily.com")


if __name__ == "__main__":
    main()
