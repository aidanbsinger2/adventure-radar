"""Things to do in the San Francisco Bay Area, from four free sources.

- Another Planet Entertainment (The Independent, Fox Theater, Greek Theatre,
  Bill Graham Civic): newly announced shows with the on-sale date.
- 19hz.info: the Bay Area electronic music list, with genres and price.
- DoTheBay: the most popular events of each of the next days, all categories.
- Funcheap SF: new posts about free and cheap events.

Taste match (config.json, "taste"): an event is "for you" when an artist name
from the list is in the title or the lineup. A newly announced show also
matches when one of its genre tags is in the genre list.
"""
import csv
import html
import io
import re
import time
from datetime import date, datetime, timedelta

from .common import get_json, http_get

APE = "https://apeconcerts.com/wp-json/wp/v2/tm_event?per_page=100&orderby=date&order=desc"
HZ = "https://19hz.info/events_BayArea.csv"
DTB = "https://dothebay.com/events/{y}/{m}/{d}.json"
FUNCHEAP = "https://sf.funcheap.com/wp-json/wp/v2/posts?per_page=40&_fields=date,title,link"


def _clean(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def _matcher(words):
    words = [w for w in words if w.strip()]
    if not words:
        return None
    parts = sorted((re.escape(w.strip()) for w in words), key=len, reverse=True)
    return re.compile(r"(?<![\w])(" + "|".join(parts) + r")(?![\w])", re.I)


def _another_planet(taste):
    artist_re, genres = _matcher(taste["artists"]), {g.lower() for g in taste["genres"]}
    out = []
    for e in get_json(APE, timeout=60):
        start = (e.get("tm_start_date_time") or "").replace(" ", "T")
        if not start or start[:10] < date.today().isoformat():
            continue
        tags = [c.split("event_tag-", 1)[1].replace("-", " ") for c in e.get("class_list", []) if c.startswith("event_tag-")]
        lineup = [_clean(a) for a in e.get("attractions") or []]
        title = _clean((e.get("title") or {}).get("rendered"))
        venue = e.get("venue") or {}
        match = None
        if artist_re and artist_re.search(" | ".join([title] + lineup)):
            match = "artist"
        elif genres & {t.lower() for t in tags}:
            match = "genre"
        out.append(
            {
                "id": f"ape:{e.get('id')}",
                "source": "Another Planet",
                "title": title,
                "lineup": lineup[:6],
                "start": start,
                "venue": venue.get("venue_name"),
                "city": venue.get("venue_city"),
                "genres": tags[:6],
                "link": e.get("tm_ticket_url") or e.get("link"),
                "announced": e.get("date"),
                "onsale": (e.get("tm_onsale_datetime") or "").replace(" ", "T") or None,
                "sale_note": _clean(e.get("tm_event_status_custom")) or None,
                "match": match,
            }
        )
    return out


def _19hz(taste, days):
    artist_re = _matcher(taste["artists"])
    text = http_get(HZ, timeout=60).decode("utf-8", errors="replace")
    today, last = date.today(), date.today() + timedelta(days=days)
    out = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 11:
            continue
        try:  # the last column is a spreadsheet day number with the start time
            start = datetime(1899, 12, 30) + timedelta(days=float(row[10]))
        except ValueError:
            continue
        if not today <= start.date() <= last:
            continue
        price = row[5].strip()
        venue = row[3].strip()
        city = None
        m = re.match(r"^(.*)\(([^()]+)\)\s*$", venue)
        if m:
            venue, city = m.group(1).strip(), m.group(2).strip()
        link = row[8].strip()
        out.append(
            {
                "id": f"19hz:{row[1].strip()[:60]}:{start.date()}",
                "source": "19hz",
                "title": row[1].strip(),
                "start": start.isoformat(timespec="minutes"),
                "venue": venue,
                "city": city,
                "genres": [g.strip() for g in row[2].split(",") if g.strip()][:6],
                "price": price,
                "free": price.lower().startswith("free"),
                "age": row[6].strip(),
                "link": link if link.startswith("http") else None,
                "match": "artist" if artist_re and artist_re.search(row[1]) else None,
            }
        )
    return out


def _dothebay(taste, days):
    artist_re = _matcher(taste["artists"])
    best, errors = {}, []
    for offset in range(days):
        day = date.today() + timedelta(days=offset)
        try:
            data = get_json(DTB.format(y=day.year, m=day.month, d=day.day), timeout=40, retries=1)
        except Exception as err:
            errors.append(str(err))
            break  # do not push a source that refuses requests
        for e in data.get("events", []):
            begin = (e.get("tz_adjusted_begin_date") or "")[:16]
            venue = e.get("venue") or {}
            lineup = [a.get("title") for a in e.get("artists") or [] if a.get("title")]
            item = {
                "id": f"dtb:{e.get('id')}",
                "source": "DoTheBay",
                "title": _clean(e.get("title")),
                "lineup": lineup[:6],
                "start": begin if begin[:10] >= day.isoformat() else day.isoformat(),
                "ongoing": begin[:10] < day.isoformat(),
                "venue": venue.get("title"),
                "category": e.get("category"),
                "price": _clean(e.get("ticket_info")) or None,
                "free": bool(e.get("is_free")),
                "sold_out": bool(e.get("sold_out")),
                "popularity": round(e.get("popularity") or 0),
                "link": "https://dothebay.com" + (e.get("permalink") or ""),
                "image": ((e.get("imagery") or {}).get("aws") or {}).get("cover_image_h_250_w_680"),
                "match": "artist" if artist_re and artist_re.search(" | ".join([e.get("title") or ""] + lineup)) else None,
            }
            if item["id"] not in best:  # keep the first day on which the event shows
                best[item["id"]] = item
        time.sleep(0.6)
    return list(best.values()), errors


def _funcheap():
    out, titles = [], set()
    for p in get_json(FUNCHEAP, timeout=60):
        link = p.get("link") or ""
        title = _clean((p.get("title") or {}).get("rendered"))
        if link.startswith("http") and title not in titles:
            titles.add(title)
            out.append(
                {
                    "id": f"fc:{link}",
                    "source": "Funcheap",
                    "title": _clean((p.get("title") or {}).get("rendered")),
                    "posted": p.get("date"),
                    "link": link,
                }
            )
    return out


def fetch(config):
    """Return (payload, note). One failed source does not stop the others."""
    taste, cfg = config["taste"], config["events"]
    payload = {"announced": [], "electronic": [], "popular": [], "cheap": []}
    notes = []

    def step(name, key, fn):
        try:
            value = fn()
            errors = []
            if isinstance(value, tuple):
                value, errors = value
            payload[key] = value
            notes.append(f"{name} {len(value)}" + (" (stopped early)" if errors else ""))
        except Exception as err:
            notes.append(f"{name} failed: {str(err)[:80]}")

    step("Another Planet", "announced", lambda: _another_planet(taste))
    step("19hz", "electronic", lambda: _19hz(taste, cfg["electronic_days"]))
    step("DoTheBay", "popular", lambda: _dothebay(taste, cfg["popular_days"]))
    step("Funcheap", "cheap", _funcheap)

    payload["announced"].sort(key=lambda e: e.get("announced") or "", reverse=True)
    payload["electronic"].sort(key=lambda e: e["start"])
    payload["popular"].sort(key=lambda e: (e["start"][:10], -e["popularity"]))
    payload["taste"] = {"artists": len(taste["artists"]), "genres": len(taste["genres"])}
    return payload, "; ".join(notes)
