"""Curated flight deals from SFO, read from public deal feeds."""
import re

from .rss import read_feed

_PRICE = re.compile(r"\$\s?([\d,]+)")


def _parse_title(title):
    """'Airline: San Francisco – City, Country. $611 (...). Roundtrip...' -> parts."""
    airline, rest = (title.split(":", 1) + [""])[:2] if ":" in title else ("", title)
    dest = ""
    m = re.search(r"[–\-]\s*(.+?)(?:\.\s*\$|\s+\$)", rest)
    if m:
        dest = m.group(1).strip(" .")
    price = None
    pm = _PRICE.search(title)
    if pm:
        price = int(pm.group(1).replace(",", ""))
    return airline.strip(), dest, price


def fetch(config):
    routes = config.get("home_routes", [])
    seen, out = set(), []
    for url in config.get("flight_deal_feeds", []):
        for item in read_feed(url):
            if item["link"] in seen:
                continue
            seen.add(item["link"])
            airline, dest, price = _parse_title(item["title"])
            low = (dest or item["title"]).lower()
            home = next(
                (r["name"] for r in routes if any(k in low for k in r.get("match", []))),
                None,
            )
            out.append(
                {
                    "title": item["title"],
                    "airline": airline,
                    "destination": dest,
                    "price": price,
                    "link": item["link"],
                    "published": item["published"],
                    "home_city": home,
                    "source": "The Flight Deal",
                }
            )
    out.sort(key=lambda d: d["published"] or "", reverse=True)
    return out
