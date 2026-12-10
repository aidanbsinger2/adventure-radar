#!/usr/bin/env python3
"""One-time helper: add a photo address to each stay in stays_seed.json.

The script opens the page of each stay and reads the preview picture that the
page names for link previews (the "og:image" tag). A stay keeps no photo when
the page refuses the request or names no picture.
"""
import html
import json
import re
import time
from pathlib import Path

from radar.common import http_get

PATH = Path(__file__).resolve().parent / "stays_seed.json"
TAGS = [
    r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
    r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
]


def main():
    seeds = json.loads(PATH.read_text(encoding="utf-8"))
    found = failed = 0
    for s in seeds:
        if s.get("image") or s.get("link_is_article"):
            continue
        try:
            page = http_get(s["link"], timeout=20, retries=0).decode("utf-8", errors="replace")[:400000]
        except Exception:
            failed += 1
            continue
        for tag in TAGS:
            m = re.search(tag, page, re.I)
            if m and html.unescape(m.group(1)).startswith("https://"):
                s["image"] = html.unescape(m.group(1))
                found += 1
                break
        time.sleep(0.3)
    PATH.write_text(json.dumps(seeds, indent=1, ensure_ascii=False), encoding="utf-8")
    with_photo = sum(1 for s in seeds if s.get("image"))
    print(f"new photos: {found}; pages that refused: {failed}; stays with a photo: {with_photo} of {len(seeds)}")


if __name__ == "__main__":
    main()
