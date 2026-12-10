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
import os
import re
import time
from datetime import date, datetime, timedelta

from .common import ROOT, get_json, http_get

APE = "https://apeconcerts.com/wp-json/wp/v2/tm_event?per_page=100&orderby=date&order=desc"
HZ = "https://19hz.info/events_BayArea.csv"
DTB = "https://dothebay.com/events/{y}/{m}/{d}.json"
DTB_VENUE = "https://dothebay.com/venues/{slug}.json?page={page}"
CDN = "https://cafedunord.com/shows"
FUNCHEAP = "https://sf.funcheap.com/wp-json/wp/v2/posts?per_page=40&_fields=date,title,link"


def _clean(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def taste_artists(config):
    """Artist names from config.json, the private file taste_artists.txt, and
    the TASTE_ARTISTS environment value (one name on each line)."""
    names = list(config["taste"].get("artists", []))
    path = ROOT / "taste_artists.txt"
    if path.exists():
        names += path.read_text(encoding="utf-8").splitlines()
    names += os.environ.get("TASTE_ARTISTS", "").splitlines()
    out, seen = [], set()
    for name in names:
        name = name.strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def playlist_artists():
    """Artists from the playlists of the account: the private file
    taste_playlist_artists.txt and the TASTE_PLAYLIST_ARTISTS environment value."""
    names = []
    path = ROOT / "taste_playlist_artists.txt"
    if path.exists():
        names += path.read_text(encoding="utf-8").splitlines()
    names += os.environ.get("TASTE_PLAYLIST_ARTISTS", "").splitlines()
    return sorted({n.strip() for n in names if n.strip()})


def taste_genres(config):
    """Genres from config.json, the private file taste_genres.txt, and the
    TASTE_GENRES environment value (one genre on each line)."""
    names = list(config["taste"].get("genres", []))
    path = ROOT / "taste_genres.txt"
    if path.exists():
        names += path.read_text(encoding="utf-8").splitlines()
    names += os.environ.get("TASTE_GENRES", "").splitlines()
    return sorted({n.strip().lower() for n in names if n.strip()})


class ArtistMatch:
    """Match artist names without false hits from short names.

    A name of two or more words matches as a whole phrase anywhere in the
    text. A one-word name (for example "Air", "ZHU" or "Justice") must be one
    full entry of the lineup, or one full part of a title that lists artists.
    """

    def __init__(self, names, wider=None):
        self.wider = ArtistMatch(wider) if wider else None
        self.exact = {n.lower() for n in names}
        self.phrase = _matcher([n for n in names if " " in n.strip() and len(n) >= 6])

    THEME = re.compile(r"\b(night|nite|tribute|party|experience|karaoke|brunch|vs\.?|dance|rave|era|eras|laser|candlelight|trivia|sing[- ]?along)\b", re.I)

    def level(self, title, lineup=()):
        """"artist" for a core artist, "playlist" for a playlist artist, else None.

        A theme night or a tribute show names an artist who does not play. Such
        a title matches only when the artist is a full entry of the lineup.
        """
        if self.THEME.search(title):
            title = ""
        if self.hit(title, lineup):
            return "artist"
        if self.wider and self.wider.hit(title, lineup):
            return "playlist"
        return None

    def hit(self, title, lineup=()):
        parts = re.split(r"\s*(?:,|\||&|\+|/|\(|\)| w/ | with | b2b | x | and |:| - | presents )\s*", title, flags=re.I)
        if self.exact & {p.strip().lower() for p in list(lineup) + parts + [title]}:
            return True
        return bool(self.phrase and self.phrase.search(" | ".join([title, *lineup])))


def _matcher(words):
    words = [w for w in words if w.strip()]
    if not words:
        return None
    parts = sorted((re.escape(w.strip()) for w in words), key=len, reverse=True)
    return re.compile(r"(?<![\w])(" + "|".join(parts) + r")(?![\w])", re.I)


def _another_planet(genres, artists):
    genres = set(genres)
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
        match = artists.level(title, lineup)
        if match:
            pass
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


def _19hz(artists, days):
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
                "match": artists.level(row[1]),
            }
        )
    return out


def _dothebay(artists, days):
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
                "price_min": _price_min(_clean(e.get("ticket_info"))),
                "free": bool(e.get("is_free")),
                "sold_out": bool(e.get("sold_out")),
                "popularity": round(e.get("popularity") or 0),
                "link": "https://dothebay.com" + (e.get("permalink") or ""),
                "image": ((e.get("imagery") or {}).get("aws") or {}).get("cover_image_h_250_w_680"),
                "match": artists.level(e.get("title") or "", lineup),
            }
            if item["id"] not in best:  # keep the first day on which the event shows
                best[item["id"]] = item
        time.sleep(0.6)
    return list(best.values()), errors


def _price_min(text):
    m = re.search(r"\$\s?(\d+(?:\.\d+)?)", text or "")
    return float(m.group(1)) if m else None


def _cafe_du_nord(artists):
    """Cafe du Nord and Swedish American Hall, from the venue website."""
    page = http_get(CDN, timeout=40).decode("utf-8", errors="replace")
    rooms = {"cdn": "Cafe du Nord", "sah": "Swedish American Hall"}
    out = []
    for card in re.findall(r'<li class="bill-card[^"]*"[^>]*data-room="(\w+)"[^>]*>(.*?)</li>', page, re.S):
        room, body = card
        name = re.search(r'bill-card__name"[^>]*>\s*<a href="([^"]+)">(.*?)</a>', body, re.S)
        when = re.search(r'bill-card__date" datetime="([^"]+)"', body)
        if not name or not when:
            continue
        support = _clean((re.search(r'bill-card__support">(.*?)</p>', body, re.S) or [None, ""])[1])
        lineup = [p.strip() for p in re.split(r",| and ", re.sub(r"^with\s+", "", support)) if p.strip()]
        buy = re.search(r'bill-btn--buy" href="([^"]+)"', body)
        title = _clean(name.group(2))
        start = when.group(1)[:16]
        if start[:10] < date.today().isoformat():
            continue
        out.append(
            {
                "id": f"cdn:{name.group(1)}",
                "source": "Venue website",
                "title": title,
                "lineup": lineup[:4],
                "start": start,
                "venue": rooms.get(room, "Cafe du Nord"),
                "city": "San Francisco",
                "small": True,
                "link": html.unescape(buy.group(1)) if buy else "https://cafedunord.com" + name.group(1),
                "match": artists.level(title, lineup),
            }
        )
    return out


def _venues(artists, cfg):
    """Upcoming shows at chosen venues, from the DoTheBay venue lists."""
    out, errors = [], []
    for venue in cfg["venues"]:
        for page in range(1, cfg["venue_pages"] + 1):
            try:
                data = get_json(DTB_VENUE.format(slug=venue["slug"], page=page), timeout=40, retries=1)
            except Exception as err:
                errors.append(f"{venue['slug']}: {err}")
                break
            events = [e for g in data.get("event_groups") or [] for e in g.get("events") or []]
            for e in events:
                begin = (e.get("tz_adjusted_begin_date") or "")[:16]
                if begin[:10] < date.today().isoformat() or (e.get("category") or "Music") not in ("Music", "Comedy"):
                    continue
                lineup = [a.get("title") for a in e.get("artists") or [] if a.get("title")]
                ticket = _clean(e.get("ticket_info"))
                out.append(
                    {
                        "id": f"dtb:{e.get('id')}",
                        "source": "DoTheBay",
                        "title": _clean(e.get("title")),
                        "lineup": lineup[:5],
                        "start": begin,
                        "venue": (data.get("venue") or {}).get("title") or venue["slug"],
                        "city": venue.get("city", "San Francisco"),
                        "small": bool(venue.get("small")),
                        "category": e.get("category"),
                        "price": ticket or None,
                        "price_min": _price_min(ticket),
                        "free": bool(e.get("is_free")),
                        "sold_out": bool(e.get("sold_out")),
                        "link": "https://dothebay.com" + (e.get("permalink") or ""),
                        "match": artists.level(e.get("title") or "", lineup),
                    }
                )
            if page >= ((data.get("paging") or {}).get("total_pages") or 1):
                break
            time.sleep(0.6)
        time.sleep(0.6)
    return out, errors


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
    payload = {"announced": [], "electronic": [], "popular": [], "cheap": [], "venues": []}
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

    names = taste_artists(config)
    wider = playlist_artists()
    artists = ArtistMatch(names, wider)
    genres = taste_genres(config)
    step("Another Planet", "announced", lambda: _another_planet(genres, artists))
    step("19hz", "electronic", lambda: _19hz(artists, cfg["electronic_days"]))
    step("DoTheBay", "popular", lambda: _dothebay(artists, cfg["popular_days"]))
    step("Funcheap", "cheap", _funcheap)
    step("Venues", "venues", lambda: _venues(artists, cfg))
    try:
        payload["venues"] += _cafe_du_nord(artists)
        notes.append("Cafe du Nord ok")
    except Exception as err:
        notes.append(f"Cafe du Nord failed: {str(err)[:60]}")
    # One show can come from two sources: keep the first for each title and day.
    seen, unique = set(), []
    for ev in sorted(payload["venues"], key=lambda x: (x["start"], x["source"] != "Venue website")):
        key = (re.sub(r"\W+", "", ev["title"].lower())[:24], ev["start"][:10])
        if key not in seen:
            seen.add(key)
            unique.append(ev)
    payload["venues"] = unique

    payload["announced"].sort(key=lambda e: e.get("announced") or "", reverse=True)
    payload["electronic"].sort(key=lambda e: e["start"])
    payload["popular"].sort(key=lambda e: (e["start"][:10], -e["popularity"]))
    payload["taste"] = {"artists": len(names), "playlist_artists": len(wider), "genres": len(genres)}
    return payload, "; ".join(notes)
