#!/usr/bin/env python3
"""Repost new posts from source Telegram channels to your own channel.

Reads forward.json, fetches each source channel through RSSHub
(/telegram/channel/<name>), converts the post HTML to Telegram HTML,
swaps the source channel's footer for your own, and sends it with your bot.

State (last forwarded message id per source) lives in tg_state.json, which the
workflow keeps between runs with actions/cache. On the very first run for a
source nothing is sent; it only records the newest id, so only later posts
are forwarded.

Env:
  TELEGRAM_BOT_TOKEN  bot token (GitHub secret); if missing, the script exits 0
  RSSHUB_BASE         default http://localhost:1200
  DRY_RUN=1           print what would be sent, send nothing
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
CFG_PATH = ROOT / "forward.json"
STATE_PATH = ROOT / "tg_state.json"
RSSHUB_BASE = os.environ.get("RSSHUB_BASE", "http://localhost:1200").rstrip("/")
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
DRY_RUN = os.environ.get("DRY_RUN") == "1"
API = f"https://api.telegram.org/bot{TOKEN}"
MAX_PER_RUN = 20          # safety cap per source per run
CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096
MEDIA_LIMIT = 50 * 1024 * 1024
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

ITEM_RE = re.compile(r"<item>([\s\S]*?)</item>")
# RSSHub prepends the message being replied to as <div class="rsshub-quote">…</div>; don't repost it
REPLY_QUOTE_RE = re.compile(r'<div class="rsshub-quote">[\s\S]*?</blockquote>\s*</div>')
ALLOWED = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre", "tg-spoiler"}


# ---------------------------------------------------------------- HTML -> Telegram HTML
class TgHTML(HTMLParser):
    """Turn RSSHub/Telegram-web post HTML into Telegram Bot API HTML + media list."""

    def __init__(self, source: str):
        super().__init__(convert_charrefs=True)
        self.source = source.lower()
        self.out: list[str] = []
        self.stack: list[str | None] = []   # closing tag to emit for each open element (None = emit nothing)
        self.photos: list[str] = []
        self.videos: list[str] = []
        self.skip = 0                         # inside <video>: drop text
        self.emoji = 0                        # inside a custom-emoji wrapper (<i class="emoji">): keep text, drop tags

    def _push(self, close: str | None):
        self.stack.append(close)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "") or ""
        if tag == "br":
            self.out.append("\n")
            return
        if self.emoji or (tag in ("i", "span", "tg-emoji") and "emoji" in cls) or tag == "tg-emoji":
            self.emoji += 1
            self._push("__emoji__")
            return
        if tag == "img":
            if a.get("src") and "emoji" not in cls:
                self.photos.append(a["src"])
            return
        if tag == "video":
            if a.get("src"):
                self.videos.append(a["src"])
            self._push(None)
            self.skip += 1
            return
        if tag in ("p", "div"):
            self._push("__block__")
            return
        if tag == "blockquote":
            self.out.append("<blockquote expandable>" if "expandable" in a else "<blockquote>")
            self._push("</blockquote>")
            return
        if tag == "a":
            href = a.get("href") or ""
            # hashtag search links (t.me/<src>/123?q=%23...) -> plain text; Telegram re-links #tags itself
            if "?q=%23" in href or not href.startswith(("http://", "https://", "tg://")):
                self._push(None)
            else:
                self.out.append(f'<a href="{html.escape(href, quote=True)}">')
                self._push("</a>")
            return
        if tag == "span" and "tg-spoiler" in cls:
            self.out.append("<tg-spoiler>")
            self._push("</tg-spoiler>")
            return
        if tag in ALLOWED:
            t = {"strong": "b", "em": "i", "ins": "u", "strike": "s", "del": "s"}.get(tag, tag)
            self.out.append(f"<{t}>")
            self._push(f"</{t}>")
            return
        # span.emoji, i.emoji, figure, anything else: drop the tag, keep its text
        self._push(None)

    def handle_endtag(self, tag):
        if tag in ("br", "img"):
            return
        if not self.stack:
            return
        close = self.stack.pop()
        if tag == "video":
            self.skip = max(0, self.skip - 1)
        if close == "__emoji__":
            self.emoji = max(0, self.emoji - 1)
        elif close == "__block__":
            if self.out and not "".join(self.out[-2:]).endswith("\n"):
                self.out.append("\n")
        elif close:
            self.out.append(close)

    def handle_data(self, data):
        if self.skip:
            return
        self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        s = "".join(self.out)
        s = re.sub(r"[ \t]+\n", "\n", s)
        s = re.sub(r"\n[ \t]+", "\n", s)
        s = re.sub(r"\n{3,}", "\n\n", s)
        s = re.sub(r"<(b|i|u|s|a[^>]*)>\s*</\w+>", "", s)        # empty formatting
        s = re.sub(r"(\n\s*)+(</blockquote>)", r"\2", s)          # no trailing blank lines inside quotes
        s = re.sub(r"(<blockquote[^>]*>)(\s*\n)+", r"\1", s)
        return s.strip()


def plain_len(tg_html: str) -> int:
    """Length as Telegram counts it (UTF-16 code units of the visible text)."""
    txt = html.unescape(re.sub(r"<[^>]+>", "", tg_html))
    return len(txt.encode("utf-16-le")) // 2


def apply_footer(body: str, cfg: dict) -> str:
    footer = cfg.get("footer", "")
    pat = cfg.get("footer_regex")
    if pat:
        new, n = re.subn(pat, html.escape(footer, quote=False), body, flags=re.S)
        if n:
            return new.strip()
    return (body.rstrip() + ("\n\n" + html.escape(footer, quote=False) if footer else "")).strip()


# ---------------------------------------------------------------- RSS
def fetch_items(source: str) -> list[dict]:
    url = f"{RSSHUB_BASE}/telegram/channel/{source}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=90) as r:
        xml = r.read().decode("utf-8", "replace")
    items = []
    for m in ITEM_RE.finditer(xml):
        block = m.group(1)
        link = re.search(r"<link>([^<]+)</link>", block)
        desc = re.search(r"<description>([\s\S]*?)</description>", block)
        if not link:
            continue
        mid = re.search(rf"t\.me/{re.escape(source)}/(\d+)", link.group(1), re.I)
        if not mid:
            continue
        d = desc.group(1) if desc else ""
        d = d[9:-3] if d.startswith("<![CDATA[") and d.endswith("]]>") else html.unescape(d)
        items.append({"id": int(mid.group(1)), "link": link.group(1), "html": d})
    items.sort(key=lambda x: x["id"])
    return items


# ---------------------------------------------------------------- Telegram
def tg(method: str, data: dict, files: dict | None = None) -> dict:
    for attempt in range(5):
        r = requests.post(f"{API}/{method}", data=data, files=files, timeout=120)
        j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"ok": False, "description": r.text[:200]}
        if j.get("ok"):
            return j
        retry = (j.get("parameters") or {}).get("retry_after")
        if retry:
            time.sleep(int(retry) + 1)
            continue
        raise RuntimeError(f"{method}: {j.get('description')}")
    raise RuntimeError(f"{method}: too many retries")


def download(url: str) -> bytes | None:
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=120, stream=True)
        r.raise_for_status()
        buf = bytearray()
        for chunk in r.iter_content(1 << 16):
            buf += chunk
            if len(buf) > MEDIA_LIMIT:
                print(f"  skip media >50MB: {url[:80]}")
                return None
        return bytes(buf)
    except Exception as e:
        print(f"  media download failed: {e}")
        return None


def split_text(tg_html: str, limit: int = TEXT_LIMIT) -> list[str]:
    if plain_len(tg_html) <= limit:
        return [tg_html]
    # too long for one message: fall back to plain text chunks on paragraph boundaries
    txt = html.unescape(re.sub(r"<[^>]+>", "", tg_html))
    parts, cur = [], ""
    for para in txt.split("\n\n"):
        cand = (cur + "\n\n" + para) if cur else para
        if len(cand) > limit - 50 and cur:
            parts.append(cur)
            cur = para
        else:
            cur = cand
    if cur:
        parts.append(cur)
    return [html.escape(p, quote=False) for p in parts]


def send_post(chat: str, body: str, photos: list[str], videos: list[str]) -> None:
    media = [("photo", u) for u in photos] + [("video", u) for u in videos]
    media = media[:10]
    if DRY_RUN:
        print(f"  [dry-run] to {chat}: {len(media)} media, {plain_len(body)} chars\n---\n{body}\n---")
        return
    caption_fits = plain_len(body) <= CAPTION_LIMIT
    files, items = {}, []
    for i, (kind, url) in enumerate(media):
        data = download(url)
        if data is None:
            continue
        name = f"m{i}"
        files[name] = (f"{name}.{'jpg' if kind == 'photo' else 'mp4'}", data)
        items.append({"type": kind, "media": f"attach://{name}"})
    if items and caption_fits:
        items[0]["caption"] = body
        items[0]["parse_mode"] = "HTML"
    if len(items) == 1:
        it = items[0]
        method = "sendPhoto" if it["type"] == "photo" else "sendVideo"
        data = {"chat_id": chat}
        if caption_fits:
            data.update(caption=body, parse_mode="HTML")
        name = it["media"].split("//")[1]
        tg(method, data, {it["type"]: files[name]})
    elif items:
        tg("sendMediaGroup", {"chat_id": chat, "media": json.dumps(items, ensure_ascii=False)}, files)
    if not items or not caption_fits:
        for part in split_text(body):
            tg("sendMessage", {"chat_id": chat, "text": part, "parse_mode": "HTML",
                               "link_preview_options": json.dumps({"is_disabled": True})})


# ---------------------------------------------------------------- main
def main() -> int:
    if not CFG_PATH.exists():
        print("no forward.json, nothing to do")
        return 0
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    if not TOKEN and not DRY_RUN:
        print("TELEGRAM_BOT_TOKEN not set; skipping Telegram forwarding")
        return 0
    state = json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {}
    failures = 0
    for job in cfg:
        src, target = job["source"], job["target"]
        key = f"{src}->{target}"
        try:
            items = fetch_items(src)
        except Exception as e:
            print(f"FAIL fetch {src}: {e}", file=sys.stderr)
            failures += 1
            continue
        if not items:
            print(f"{src}: no items")
            continue
        last = state.get(key)
        if last is None and not DRY_RUN:
            state[key] = items[-1]["id"]
            print(f"{key}: first run, start after message {items[-1]['id']} (nothing sent)")
            continue
        new = [it for it in items if last is None or it["id"] > last][-MAX_PER_RUN:]
        print(f"{key}: {len(new)} new post(s)")
        for it in new:
            p = TgHTML(src)
            p.feed(REPLY_QUOTE_RE.sub("", it["html"]))
            p.close()
            body = apply_footer(p.result(), job)
            try:
                send_post(target, body, p.photos, p.videos)
                state[key] = it["id"]
                print(f"  sent {it['link']}")
                time.sleep(3)          # stay well under Telegram's per-channel rate limit
            except Exception as e:
                print(f"  FAIL {it['link']}: {e}", file=sys.stderr)
                failures += 1
                break                 # keep order: retry this post next run
    if not DRY_RUN:
        STATE_PATH.write_text(json.dumps(state, indent=1), encoding="utf-8")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
