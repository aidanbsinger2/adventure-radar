"""Small RSS/Atom reader that tolerates messy feeds. Standard library only."""
import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from .common import http_get

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def _strip(text):
    if not text:
        return ""
    text = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", text, flags=re.S)
    text = html.unescape(_TAG.sub(" ", text))
    text = html.unescape(text)
    return _WS.sub(" ", text).strip()


def _first(block, *names):
    for name in names:
        m = re.search(rf"<{name}(?:\s[^>]*)?>(.*?)</{name}>", block, re.S)
        if m and m.group(1).strip():
            return m.group(1)
    return ""


def _date(raw):
    raw = _strip(raw)
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _image(block):
    for pat in (
        r'<media:content[^>]+url="([^"]+)"',
        r'<media:thumbnail[^>]+url="([^"]+)"',
        r'<enclosure[^>]+url="([^"]+)"[^>]+type="image',
        r'<img[^>]+src="([^"]+)"',
        r"&lt;img[^&]+?src=&quot;(.+?)&quot;",
    ):
        m = re.search(pat, block)
        if m:
            url = html.unescape(m.group(1))
            if url.startswith("http"):
                return url
    return None


def read_feed(url):
    """Return a list of {title, link, published, summary, image, categories}."""
    text = http_get(url).decode("utf-8", errors="replace")
    blocks = re.findall(r"<item[\s>].*?</item>", text, re.S)
    atom = False
    if not blocks:
        blocks = re.findall(r"<entry[\s>].*?</entry>", text, re.S)
        atom = True
    items = []
    for block in blocks:
        title = _strip(_first(block, "title"))
        if atom:
            m = re.search(r'<link[^>]+href="([^"]+)"', block)
            link = html.unescape(m.group(1)) if m else ""
        else:
            link = _strip(_first(block, "link")) or _strip(_first(block, "guid"))
        if not title or not link.startswith("http"):
            continue
        summary = _strip(_first(block, "description", "summary", "content:encoded", "content"))
        cats = [_strip(c) for c in re.findall(r"<category[^>]*>(.*?)</category>", block, re.S)]
        items.append(
            {
                "title": title,
                "link": link,
                "published": _date(_first(block, "pubDate", "published", "updated", "dc:date")),
                "summary": summary[:400],
                "image": _image(block),
                "categories": [c for c in cats if c][:8],
            }
        )
    return items
