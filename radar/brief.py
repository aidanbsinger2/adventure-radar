"""The short text at the top of the front page: one recommendation for the weekend.

The text is made from the data of the run, with fixed rules and no AI model:
1. Weather: the place with the best Saturday and Sunday (warm, low chance of rain).
   Six inches or more of new snow at Lake Tahoe makes a snow recommendation.
2. Stay: an Airbnb stay near that place with a price for this weekend, or else a
   stay that writers name near that place.
3. Show: a show by a core artist this weekend, or else a playlist artist, or
   else the most popular event.
"""
from datetime import datetime

from .common import miles_between

NEAR_MILES = 28


def _day(stamp):
    return datetime.fromisoformat(stamp[:10]).strftime("%A")


def _place_score(place):
    days = [d for d in place["days"][1:]] or place["days"]  # Saturday and Sunday
    if not days:
        return None
    rain = max(d["rain_pct"] or 0 for d in days)
    warm = sum(d["hi"] for d in days) / len(days)
    return warm - 0.5 * rain


def _events(radar, days):
    ev = radar.get("events") or {}
    pool = []
    local = ("san francisco", "oakland", "berkeley")
    for key in ("venues", "announced", "electronic", "popular"):
        for e in ev.get(key) or []:
            if e.get("start", "")[:10] not in days or e.get("sold_out"):
                continue
            # The electronic music list covers all of Northern California.
            if e.get("source") == "19hz" and (e.get("city") or "").lower() not in local:
                continue
            pool.append(e)
    for level in ("artist", "playlist"):
        hits = sorted((e for e in pool if e.get("match") == level), key=lambda e: e["start"])
        if hits:
            return hits[0], level
    popular = sorted((e for e in ev.get("popular") or [] if e.get("start", "")[:10] in days and not e.get("ongoing") and not e.get("sold_out")), key=lambda e: -e.get("popularity", 0))
    return (popular[0], "popular") if popular else (None, None)


def build(radar, config):
    wk = radar.get("weekend") or {}
    cfg = config["brief"]
    out = {"greeting": cfg["greeting"], "headline": "", "text": [], "picks": []}
    if not wk.get("days") or not wk.get("places"):
        return out
    days, friday = wk["days"], wk["friday"]
    coords = {p["name"]: p for p in config["weekend"]["places"]}
    home = wk["places"][0]
    away = [p for p in wk["places"][1:] if p["days"]]

    # 1. Weather: snow first, then the best dry place.
    tahoe = next((p for p in away if "Tahoe" in p["name"]), None)
    snow = sum(d["snow_in"] for d in tahoe["days"][:2]) if tahoe else 0
    dry = [p for p in away if max(d["rain_pct"] or 0 for d in p["days"][1:] or p["days"]) < 50 and "Tahoe" not in p["name"]]
    best = max(dry, key=_place_score) if dry else None
    if snow >= cfg["powder_inches"]:
        best = tahoe
        out["headline"] = f"New snow at Lake Tahoe: {round(snow)} inches by Saturday."
        sat = tahoe["days"][1] if len(tahoe["days"]) > 1 else tahoe["days"][0]
        out["text"].append(f"The forecast gives {round(snow)} inches of new snow on Friday and Saturday. Saturday is {sat['hi']}° with {sat['sky'].lower()} sky.")
    elif best:
        sat, sun = (best["days"] + best["days"])[1:3]
        out["headline"] = f"Go to {best['name']} this weekend."
        out["text"].append(
            f"{best['name']} has the best weather of the {len(away)} places: {sat['hi']}° on Saturday and {sun['hi']}° on Sunday, "
            f"with a {max(sat['rain_pct'] or 0, sun['rain_pct'] or 0)}% chance of rain. San Francisco is {home['days'][1]['hi'] if len(home['days']) > 1 else home['days'][0]['hi']}° on Saturday."
        )
    else:
        out["headline"] = "Stay in the city this weekend."
        out["text"].append("Rain is likely at each of the places on Saturday or Sunday.")

    # 2. A stay near that place.
    if best:
        spot = coords[best["name"]]
        near = lambda x: x.get("lat") is not None and miles_between(spot["lat"], spot["lon"], x["lat"], x["lon"]) <= NEAR_MILES
        priced = []
        for x in (radar.get("airbnb") or {}).get("listings") or []:
            lm = next((g["last_minute"] for g in (x.get("by_group") or {}).values() if g.get("last_minute") and g["last_minute"]["check_in"] == friday), None)
            if lm and near(x):
                priced.append((x, lm))
        if priced:
            x, lm = priced[0]  # the list is in rank order
            why = " · ".join(w["text"] for w in (x.get("why") or [])[:3])
            out["text"].append(f"A stay is open from Friday to Sunday: {x['name']}, ${lm['nightly']} for one night. {why}.")
            out["picks"].append({"kind": "Stay", "title": x["name"], "detail": f"${lm['nightly']} per night · ★ {x['rating']}", "image": x.get("image"), "link": x["link"]})
        else:
            named = [s for s in radar.get("seed_stays") or [] if near(s) and not s.get("splurge")]
            named.sort(key=lambda s: (not s.get("image"), not s.get("why")))
            if named:
                s = named[0]
                out["text"].append(f"A stay that writers name near {best['name']}: {s['name']} in {s['town']}. " + (s.get("why") or f"{s['kind']}.") + " The radar has no price for this weekend for this stay.")
                out["picks"].append({"kind": "Stay", "title": s["name"], "detail": f"{s['kind']} · {s['town']}", "image": s.get("image"), "link": s["link"]})

    # 3. A show or an event in the city.
    event, level = _events(radar, days)
    if event:
        lead = {"artist": "One of your artists plays", "playlist": "An artist from your playlists plays", "popular": "The most popular event is"}[level]
        where = f" at {event['venue']}" if event.get("venue") else ""
        price = f", from ${round(event['price_min'])}" if event.get("price_min") else (", free" if event.get("free") else "")
        prefix = "In the city" if best else "The best plan"
        if level == "popular":
            out["text"].append(f"{prefix}: {lead.lower() if best else lead} {event['title']}{where} on {_day(event['start'])}{price}.")
        else:
            out["text"].append(f"{prefix}: {lead[0].lower() + lead[1:] if best else lead}{where} on {_day(event['start'])}: {event['title'][:80]}{price}.")
        out["picks"].append({"kind": "Event", "title": event["title"], "detail": f"{_day(event['start'])}{where}", "image": event.get("image"), "link": event.get("link")})
    # 4. The biggest city event of the weekend, from the Funcheap top lists.
    city = [e for e in (radar.get("events") or {}).get("city") or [] if e.get("start", "")[:10] in days and e.get("top_rank") == 1]
    if city:
        names = list(dict.fromkeys(f"{e['title'].split(':')[0].split('(')[0].strip()} on {_day(e['start'])}" for e in city))
        out["text"].append("Big in the city: " + "; ".join(names[:3]) + ".")
        first = next((e for e in city if e["start"][:10] == days[1]), city[0])  # Saturday first
        if all(p["title"] != first["title"] for p in out["picks"]):
            out["picks"].append({"kind": "City", "title": first["title"], "detail": f"{_day(first['start'])}" + (f" at {first['venue']}" if first.get("venue") else ""), "image": None, "link": first["link"]})
    for pick in out["picks"]:
        if len(pick["title"]) > 70:
            pick["title"] = pick["title"][:67] + "..."
    return out
