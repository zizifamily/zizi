"""What search engines and AI assistants read about the website: robots.txt, sitemap.xml and,
in every page's head, the canonical address, the share picture and structured data.

    .venv/bin/python service/site_seo.py      # rewrite the block in every page of site/

robots.txt and sitemap.xml are generated from the language table when the site is deployed,
so they never drift from the pages. llms.txt is a plain file in site/ (written by hand).
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

try:
    from service import site_languages
except ImportError:  # run as a script from service/
    import site_languages

SITE = site_languages.SITE
ORIGIN = site_languages.ORIGIN
IMAGE = ORIGIN + "/zizi-logo-1024.png"
UPDATED = "2026-12-22"
# Bing Webmaster Tools checks the home page for this to know the site is ours (not a secret)
BING_VERIFY = "7892D48B0AD780E36BE60322D41413EB"

_BLOCK_RE = re.compile(r"<!-- seo -->\n.*?<!-- /seo -->\n", re.S)
_FAQ_RE = re.compile(r'<section id="otazky">(.*?)</section>', re.S)
_QA_RE = re.compile(r"<details><summary>(.*?)</summary><p>(.*?)</p></details>", re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_META_RE = re.compile(r'<meta (?:name|property)="(description|og:title)" content="([^"]*)">')


def robots() -> str:
    # Every crawler is welcome, AI assistants included: being found is the point.
    return f"User-agent: *\nAllow: /\n\nSitemap: {ORIGIN}/sitemap.xml\n"


def sitemap() -> str:
    urls = []
    for kind in range(len(site_languages.KINDS)):
        links = "".join(f'    <xhtml:link rel="alternate" hreflang="{lang}" href="{ORIGIN}{entry[kind + 1][0]}"/>\n'
                        for lang, entry in site_languages.LANGUAGES.items())
        for entry in site_languages.LANGUAGES.values():
            address = entry[kind + 1][0]
            urls.append(f"  <url>\n    <loc>{ORIGIN}{address}</loc>\n    <lastmod>{UPDATED}</lastmod>\n"
                        f"    <priority>{'1.0' if kind == 0 else '0.6'}</priority>\n{links}  </url>\n")
    for _, address, _file in site_languages.COUNTRY_PAGES.values():
        urls.append(f"  <url>\n    <loc>{ORIGIN}{address}</loc>\n    <lastmod>{UPDATED}</lastmod>\n"
                    f"    <priority>0.8</priority>\n  </url>\n")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n' + "".join(urls) + "</urlset>\n")


def _plain(fragment: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", _TAG_RE.sub("", fragment))).strip()


def faq(text: str) -> list[tuple[str, str]]:
    section = _FAQ_RE.search(text)
    return [(_plain(q), _plain(a)) for q, a in _QA_RE.findall(section.group(1))] if section else []


def _json(data: dict) -> str:
    # "</" must not end the script element early
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def block(text: str, lang: str, kind: int, address: str) -> str:
    url = ORIGIN + address
    meta = dict(_META_RE.findall(text))
    lines = [f'<link rel="canonical" href="{url}">',
             f'<meta property="og:url" content="{url}">',
             '<meta property="og:type" content="website">',
             '<meta property="og:site_name" content="Zizi">',
             f'<meta property="og:image" content="{IMAGE}">',
             '<meta name="twitter:card" content="summary">']
    if address == "/":
        lines.append(f'<meta name="msvalidate.01" content="{BING_VERIFY}">')
    if kind in (0, "country"):
        description = html.unescape(meta.get("description", ""))
        app = {"@context": "https://schema.org", "@type": "SoftwareApplication", "name": "Zizi",
               "url": url, "inLanguage": lang, "image": IMAGE,
               "applicationCategory": "LifestyleApplication", "operatingSystem": "macOS 15+ (Apple silicon)",
               "description": description, "isAccessibleForFree": True,
               "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"},
               "downloadUrl": "https://github.com/zizifamily/zizi", "installUrl": ORIGIN + "/install.sh",
               "license": "https://github.com/zizifamily/zizi/blob/main/LICENSE",
               "sameAs": ["https://github.com/zizifamily/zizi", ORIGIN + "/discord"]}
        lines.append(f'<script type="application/ld+json">{_json(app)}</script>')
        questions = faq(text) if kind == 0 else []
        if questions:
            page = {"@context": "https://schema.org", "@type": "FAQPage", "inLanguage": lang,
                    "mainEntity": [{"@type": "Question", "name": q,
                                    "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in questions]}
            lines.append(f'<script type="application/ld+json">{_json(page)}</script>')
    return "<!-- seo -->\n" + "\n".join(lines) + "\n<!-- /seo -->\n"


def rewrite(site: Path = SITE) -> list[str]:
    done = []
    for lang, (_, *entries) in site_languages.LANGUAGES.items():
        for kind, (address, file) in enumerate(entries):
            path = site / file
            if not path.exists():
                continue
            text = path.read_text()
            new = block(text, lang, kind, address)
            if _BLOCK_RE.search(text):
                text = _BLOCK_RE.sub(lambda _: new, text, count=1)
            else:
                text = text.replace("</title>\n", "</title>\n" + new, 1)
            path.write_text(text)
            done.append(file)
    for lang, address, file in site_languages.COUNTRY_PAGES.values():
        path = site / file
        if path.exists():
            text = path.read_text()
            new = block(text, lang, "country", address)
            text = (_BLOCK_RE.sub(lambda _: new, text, count=1) if _BLOCK_RE.search(text)
                    else text.replace("</title>\n", "</title>\n" + new, 1))
            path.write_text(text)
            done.append(file)
    return done


if __name__ == "__main__":
    print(", ".join(rewrite()))
