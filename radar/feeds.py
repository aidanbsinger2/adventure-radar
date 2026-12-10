"""Editorial feeds: keep only posts about unique stays, flag Northern California."""
import re

from .rss import read_feed


def _matcher(words):
    parts = sorted((re.escape(w) for w in words), key=len, reverse=True)
    return re.compile(r"\b(" + "|".join(parts) + r")s?\b", re.I)


def fetch(config):
    stay_re = _matcher(config["stay_keywords"])
    region_re = _matcher(config["region_keywords"])
    out, errors = [], []
    for feed in config.get("editorial_feeds", []):
        try:
            items = read_feed(feed["url"])
        except Exception as err:  # one bad feed must not stop the others
            errors.append(f"{feed['name']}: {err}")
            continue
        for item in items:
            text = " ".join([item["title"], item["summary"], " ".join(item["categories"])])
            title_hits = {m.lower() for m in stay_re.findall(item["title"])}
            stay_hits = {m.lower() for m in stay_re.findall(text)}
            region_hits = {m.lower() for m in region_re.findall(text)}
            if not title_hits and not (stay_hits and region_hits):
                continue
            score = 2 * len(title_hits) + len(stay_hits) + 3 * bool(region_hits)
            out.append(
                {
                    "title": item["title"],
                    "link": item["link"],
                    "published": item["published"],
                    "summary": item["summary"][:220],
                    "image": item["image"],
                    "source": feed["name"],
                    "norcal": bool(region_hits),
                    "tags": sorted(stay_hits | region_hits)[:6],
                    "score": score,
                }
            )
    out.sort(key=lambda d: (d["norcal"], d["published"] or ""), reverse=True)
    return out[:60], errors
