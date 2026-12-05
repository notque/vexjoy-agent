#!/usr/bin/env python3
"""Build a voice-training corpus from every post by one WordPress author.

Published posts come from the public REST API. Drafts come too when an
application password is set in the environment: {PREFIX}_USER and
{PREFIX}_APP_PASSWORD (prefix from --env-prefix, default WORDPRESS). Strips
markup, embeds, captions, and short posts. Writes one JSON line per post:
{id, date, status, title, words, text}. Stdlib only.

Usage:
  wp_author_corpus.py --site https://example.com --author 7 --out corpus.jsonl
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

DROP_BLOCKS = re.compile(
    r"<(script|style|figure|figcaption|iframe|noscript|svg|form|button)\b.*?</\1>",
    re.IGNORECASE | re.DOTALL,
)
EMBED_QUOTES = re.compile(
    r'<blockquote[^>]*class="[^"]*(twitter|instagram|tiktok|bluesky)[^"]*".*?</blockquote>',
    re.IGNORECASE | re.DOTALL,
)
BREAKS = re.compile(r"</(p|h[1-6]|li|blockquote|div)>|<br\s*/?>", re.IGNORECASE)


def env_creds(prefix: str) -> tuple[str, str] | None:
    user = os.environ.get(f"{prefix}_USER")
    password = os.environ.get(f"{prefix}_APP_PASSWORD")
    return (user, password) if user and password else None


def get(url: str, auth: str | None = None) -> tuple[list, dict]:
    headers = {"User-Agent": "wp-author-corpus"}
    if auth:
        headers["Authorization"] = auth
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
        return json.loads(r.read()), dict(r.headers)


def fetch(site: str, author: int, status: str, auth: str | None) -> list[dict]:
    posts, page = [], 1
    while True:
        q = {
            "author": author,
            "per_page": 100,
            "page": page,
            "status": status,
            "_fields": "id,date,status,link,title,content",
        }
        if auth:
            q["context"] = "edit"
        batch, headers = get(f"{site}/wp-json/wp/v2/posts?{urllib.parse.urlencode(q)}", auth)
        posts.extend(batch)
        if page >= int(headers.get("X-WP-TotalPages") or headers.get("x-wp-totalpages") or 1):
            return posts
        page += 1


def clean(markup: str) -> str:
    text = EMBED_QUOTES.sub(" ", markup)
    text = DROP_BLOCKS.sub(" ", text)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    text = BREAKS.sub("\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n\n".join(ln for ln in lines if ln)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--site", required=True, help="site root, e.g. https://example.com")
    ap.add_argument("--author", type=int, required=True, help="WordPress author id")
    ap.add_argument("--env-prefix", default="WORDPRESS", help="env var prefix for the drafts login")
    ap.add_argument("--min-words", type=int, default=50)
    args = ap.parse_args(argv)
    creds = env_creds(args.env_prefix)
    site = args.site.rstrip("/")
    rows = [("publish", p) for p in fetch(site, args.author, "publish", None)]
    if creds:
        auth = "Basic " + base64.b64encode(f"{creds[0]}:{creds[1]}".encode()).decode()
        rows += [("draft", p) for p in fetch(site, args.author, "draft", auth)]
    else:
        print(f"warning: {args.env_prefix}_USER / _APP_PASSWORD not set; drafts skipped", file=sys.stderr)
    out, skipped = [], []
    for status, p in rows:
        title = html.unescape(
            re.sub(
                r"<[^>]+>",
                "",
                p["title"].get("raw") or p["title"].get("rendered") or "",
            )
        ).strip()
        text = clean(p["content"].get("raw") or p["content"].get("rendered") or "")
        words = len(text.split())
        if words < args.min_words:
            skipped.append(f"{p['date'][:10]} {title or '(untitled)'} ({words} words)")
            continue
        out.append({"id": p["id"], "date": p["date"][:10], "status": status, "title": title or "(untitled)",
                    "words": words, "text": text})  # fmt: skip
    out.sort(key=lambda r: r["date"])
    dest = Path(os.path.expanduser(args.out))
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf-8")
    print(json.dumps({"articles": len(out), "words": sum(r["words"] for r in out),
                      "published": sum(r["status"] == "publish" for r in out),
                      "drafts": sum(r["status"] == "draft" for r in out), "skipped": skipped, "out": str(dest)}, indent=2))  # fmt: skip
    return 0 if out else 1


if __name__ == "__main__":
    sys.exit(main())
