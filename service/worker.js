// Zizi family addresses (Cloudflare Worker at https://api.zizifamily.com).
//
// Each family's Mac gets a name under zizifamily.com that points to its home address, so
// phones at home reach Zizi over https (browsers allow the microphone only there). The
// Worker holds the only DNS key; a Mac may change only its own name:
//   POST /v1/address  {"ip"}            its A records (private home addresses only): the name
//                                       and doma.<name>, which the app uses to go direct at home
//   POST /acme/present, /acme/cleanup   its _acme-challenge TXT records, in the request
//                                       format of lego's "httpreq" DNS provider, so the
//                                       certificate is made on the Mac and its key stays there
//   GET  /v1/family                     whether access from outside is on, and the relay to use
// Families authenticate with HTTP Basic: their name and the token given at registration.
// Registering is ours alone (Bearer admin token): POST /v1/families, GET /v1/families,
// POST /v1/families/<name> {"outside"} (access from outside on or off),
// DELETE /v1/families/<name> (the family's token and DNS records go with it),
// POST /v1/relay {"ip", "port", "token", "ca", "plugin_hash"} (the relay's details).
//
// Access from outside goes through the relay (service/relay.py): the Mac keeps a connection
// to it and the relay forwards each visitor's still-encrypted connection by the name it asks
// for, so the relay never sees what is said. The relay asks here (POST /frp/<secret>) before
// a Mac may log in and before it may take a name: only its own, only when outside is on.
// No family data is kept here: a name, a hash of its token and when it was made.
//
// POST /v1/share {"title", "description", "diff", "base", "lang", "consent"}: a change a family
// made with its own Claude and chose to share (zizi_app/share.py checked it for the family's
// data first). It becomes a GitHub issue on zizifamily/zizi for the Zizi team to review, and a
// note on Discord. No account is needed; a few shares a day per address, nothing else kept.

const ZONE = "zizifamily.com";
const NAME_RE = /^[a-z0-9]{6,12}$/;
const API = "https://api.cloudflare.com/client/v4";

export default {
  async fetch(request, env) {
    try {
      return await route(request, env);
    } catch (err) {
      return json({ error: "internal" }, 500);
    }
  },
};

async function route(request, env) {
  const url = new URL(request.url);
  if (request.method === "GET" && url.pathname === "/") return json({ service: "zizi-family", ok: true });
  if (url.pathname === "/v1/families" || url.pathname.startsWith("/v1/families/") || url.pathname === "/v1/relay") {
    return admin(request, env, url);
  }
  if (url.pathname.startsWith("/frp/") && request.method === "POST") return relayAsks(request, env, url);
  if (url.pathname === "/v1/share" && request.method === "POST") return share(request, env);
  const family = await authenticate(request, env);
  if (!family) return json({ error: "unauthorized" }, 401);
  if (url.pathname === "/v1/family" && request.method === "GET") return familyStatus(env, family);
  if (request.method !== "POST") return json({ error: "method" }, 405);
  const body = await request.json().catch(() => ({}));
  if (url.pathname === "/v1/address") return address(env, family, body);
  if (url.pathname === "/acme/present") return challenge(env, family, body, true);
  if (url.pathname === "/acme/cleanup") return challenge(env, family, body, false);
  return json({ error: "not found" }, 404);
}

const SHARE_REPO = "zizifamily/zizi";
const SHARES_PER_DAY = 3, SHARES_PER_DAY_ALL = 50;

async function share(request, env) {
  if (!env.GITHUB_SHARE_TOKEN) return json({ error: "not set up" }, 503);
  const b = await request.json().catch(() => null);
  const ok = b && typeof b.title === "string" && b.title.trim().length >= 3 && b.title.length <= 120
    && typeof b.description === "string" && b.description.length <= 4000
    && typeof b.diff === "string" && b.diff.startsWith("diff --git") && b.diff.length <= 60000
    && /^[0-9a-f]{40}$/.test(b.base || "") && b.consent === "GPL-3.0-or-later" && /^[a-z]{2}$/.test(b.lang || "");
  if (!ok) return json({ error: "invalid" }, 400);
  const day = new Date().toISOString().slice(0, 10);
  const who = `share:${day}:${await sha256((request.headers.get("cf-connecting-ip") || "") + day)}`;
  const all = `share:${day}:all`;
  const mine = Number((await env.FAMILIES.get(who)) || 0), total = Number((await env.FAMILIES.get(all)) || 0);
  if (mine >= SHARES_PER_DAY || total >= SHARES_PER_DAY_ALL) return json({ error: "too many" }, 429);
  await env.FAMILIES.put(who, String(mine + 1), { expirationTtl: 172800 });
  await env.FAMILIES.put(all, String(total + 1), { expirationTtl: 172800 });
  const quiet = (text) => text.replace(/@/g, "@\u200b");   // no GitHub mentions from shared text
  const fence = b.diff.includes("```") ? "`````" : "```";
  const body = `**Návrh od komunity**, zdieľaný zo Zizi v Nastaveniach → Vlastný Claude ` +
    `(licencia GPL-3.0-or-later, jazyk ${b.lang}).\n\nZáklad: \`${b.base}\`\n\n### Popis\n\n` +
    `${quiet(b.description.trim()) || "(bez popisu)"}\n\n### Zmena\n\n${fence}diff\n${b.diff}\n${fence}\n`;
  const issue = await fetch(`https://api.github.com/repos/${SHARE_REPO}/issues`, {
    method: "POST",
    headers: { authorization: `Bearer ${env.GITHUB_SHARE_TOKEN}`, accept: "application/vnd.github+json",
      "user-agent": "zizi-share", "content-type": "application/json" },
    body: JSON.stringify({ title: `[Komunita] ${quiet(b.title.trim())}`, body, labels: ["community-change"] }),
  });
  if (!issue.ok) return json({ error: "github" }, 502);
  const link = (await issue.json()).html_url;
  if (env.DISCORD_SHARE_WEBHOOK) {
    await fetch(env.DISCORD_SHARE_WEBHOOK, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ content: `Nový návrh od komunity: **${b.title.trim()}**\n${link}`, allowed_mentions: { parse: [] } }),
    }).catch(() => null);
  }
  return json({ url: link });
}

function json(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "content-type": "application/json" } });
}

async function sha256(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function random(length, alphabet) {
  const bytes = crypto.getRandomValues(new Uint8Array(length));
  return [...bytes].map((b) => alphabet[b % alphabet.length]).join("");
}

async function check(name, token, env) {
  if (!NAME_RE.test(name || "") || !token) return null;
  const stored = await env.FAMILIES.get(`family:${name}`, "json");
  return stored && stored.hash === (await sha256(token)) ? stored : null;
}

async function authenticate(request, env) {
  const header = request.headers.get("authorization") || "";
  if (!header.startsWith("Basic ")) return null;
  const [name, token] = atob(header.slice(6)).split(":");
  return (await check(name, token, env)) ? name : null;
}

async function relayConfig(env) {
  return (await env.FAMILIES.get("config:relay", "json")) || null;
}

async function familyStatus(env, family) {
  const stored = await env.FAMILIES.get(`family:${family}`, "json");
  const relay = await relayConfig(env);
  const outside = Boolean(stored.outside && relay);
  return json({
    name: family, outside,
    relay: outside ? { host: `relay.${ZONE}`, port: relay.port, token: relay.token, ca: relay.ca } : null,
  });
}

// frps server plugin: https://github.com/fatedier/frp/blob/dev/doc/server_plugin.md
async function relayAsks(request, env, url) {
  const relay = await relayConfig(env);
  if (!relay || (await sha256(url.pathname.slice(5))) !== relay.plugin_hash) return json({ error: "unauthorized" }, 401);
  const { op, content = {} } = await request.json().catch(() => ({}));
  const reject = (reason) => json({ reject: true, reject_reason: reason });
  if (op === "Login") {
    const stored = await check(content.user, (content.metas || {}).token, env);
    if (!stored) return reject("unknown family");
    if (!stored.outside) return reject("access from outside is off");
    return json({ reject: false, unchange: true });
  }
  if (op === "NewProxy") {
    const family = (content.user || {}).user;
    const stored = await env.FAMILIES.get(`family:${family}`, "json");
    const domains = content.custom_domains || [];
    if (!stored || !stored.outside || content.proxy_type !== "https" || content.subdomain
        || domains.length !== 1 || domains[0] !== `${family}.${ZONE}`) {
      return reject("only the family's own name");
    }
    return json({ reject: false, unchange: true });
  }
  return reject("not allowed");
}

async function admin(request, env, url) {
  const header = request.headers.get("authorization") || "";
  if (!header.startsWith("Bearer ") || (await sha256(header.slice(7))) !== env.ADMIN_TOKEN_HASH) {
    return json({ error: "unauthorized" }, 401);
  }
  if (url.pathname === "/v1/relay" && request.method === "POST") {
    const relay = await request.json();
    await env.FAMILIES.put("config:relay", JSON.stringify(relay));
    return json({ relay: relay.ip });
  }
  const named = url.pathname.slice("/v1/families/".length);
  if (request.method === "DELETE" && NAME_RE.test(named)) return removeFamily(env, named);
  if (request.method === "POST" && NAME_RE.test(named)) {
    const stored = await env.FAMILIES.get(`family:${named}`, "json");
    if (!stored) return json({ error: "not found" }, 404);
    stored.outside = Boolean((await request.json().catch(() => ({}))).outside);
    await env.FAMILIES.put(`family:${named}`, JSON.stringify(stored));
    return json({ name: named, outside: stored.outside });
  }
  if (url.pathname !== "/v1/families") return json({ error: "not found" }, 404);
  if (request.method === "GET") {
    const list = await env.FAMILIES.list({ prefix: "family:" });
    return json({ families: list.keys.map((k) => k.name.slice(7)) });
  }
  if (request.method !== "POST") return json({ error: "method" }, 405);
  let name;
  do { name = random(6, "abcdefghijkmnpqrstuvwxyz23456789"); }
  while (await env.FAMILIES.get(`family:${name}`));
  const token = random(40, "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789");
  await env.FAMILIES.put(`family:${name}`, JSON.stringify({ hash: await sha256(token), created: new Date().toISOString() }));
  return json({ name, host: `${name}.${ZONE}`, token });
}

async function removeFamily(env, name) {
  for (const host of [`${name}.${ZONE}`, `doma.${name}.${ZONE}`,
                      `_acme-challenge.${name}.${ZONE}`, `_acme-challenge.doma.${name}.${ZONE}`]) {
    const found = await cf(env, `/dns_records?name=${encodeURIComponent(host)}`);
    for (const record of found.result || []) await cf(env, `/dns_records/${record.id}`, { method: "DELETE" });
  }
  await env.FAMILIES.delete(`family:${name}`);
  return json({ removed: name });
}

// Home networks only: a name here must never send people to a site on the internet.
function isPrivate(ip) {
  const p = (ip || "").split(".").map(Number);
  if (p.length !== 4 || p.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) return false;
  return p[0] === 10 || (p[0] === 172 && p[1] >= 16 && p[1] <= 31) || (p[0] === 192 && p[1] === 168);
}

async function cf(env, path, init = {}) {
  const response = await fetch(`${API}/zones/${env.ZONE_ID}${path}`, {
    ...init, headers: { authorization: `Bearer ${env.CF_DNS_TOKEN}`, "content-type": "application/json" },
  });
  return response.json();
}

async function upsert(env, type, name, content, replace) {
  const found = await cf(env, `/dns_records?type=${type}&name=${encodeURIComponent(name)}`);
  const existing = (found.result || []).filter((r) => !replace || r.content !== content);
  const record = { type, name, content, ttl: 60, proxied: false };
  if (replace && existing.length) {
    return cf(env, `/dns_records/${existing[0].id}`, { method: "PUT", body: JSON.stringify(record) });
  }
  if ((found.result || []).some((r) => r.content === content)) return { success: true };
  return cf(env, "/dns_records", { method: "POST", body: JSON.stringify(record) });
}

async function address(env, family, body) {
  if (!isPrivate(body.ip)) return json({ error: "only a private home address (10.x, 172.16-31.x, 192.168.x)" }, 400);
  // The main name goes to the relay only while outside access is on and the Mac says it is
  // connected there; otherwise straight home. doma.<name> is always home.
  const stored = await env.FAMILIES.get(`family:${family}`, "json");
  const relay = await relayConfig(env);
  const main = body.via === "relay" && stored.outside && relay ? relay.ip : body.ip;
  for (const [host, ip] of [[`${family}.${ZONE}`, main], [`doma.${family}.${ZONE}`, body.ip]]) {
    if (!(await upsert(env, "A", host, ip, true)).success) return json({ error: "dns" }, 502);
  }
  return json({ host: `${family}.${ZONE}`, home: `doma.${family}.${ZONE}`, ip: body.ip, main });
}

async function challenge(env, family, body, present) {
  const fqdn = String(body.fqdn || "").replace(/\.$/, "");
  const value = String(body.value || "");
  const own = [`_acme-challenge.${family}.${ZONE}`, `_acme-challenge.doma.${family}.${ZONE}`];
  if (!own.includes(fqdn) || !/^[A-Za-z0-9_-]{20,100}$/.test(value)) {
    return json({ error: "only the family's own challenge" }, 403);
  }
  if (present) {
    const result = await upsert(env, "TXT", fqdn, `"${value}"`, false);
    return result.success ? json({ ok: true }) : json({ error: "dns" }, 502);
  }
  const found = await cf(env, `/dns_records?type=TXT&name=${encodeURIComponent(fqdn)}`);
  for (const record of found.result || []) {
    if (record.content.replace(/"/g, "") === value) await cf(env, `/dns_records/${record.id}`, { method: "DELETE" });
  }
  return json({ ok: true });
}
