"""Airbnb stays in Northern California through the SerpApi Airbnb search.

Each weekly run covers some of the areas in config.json (the next run covers
the next areas). For each area the run sends:
- one search per group size for a weekend about 5 weeks ahead ("planned"),
- one search for the next weekend ("last minute"), for the groups that ask for it.

The store keeps every stay that a search returned. The website shows only the
stays that pass a high bar (see `standout` in config.json):
- a very high rating with many reviews, or
- an unusual property type (the type that Airbnb sets, for example Dome or
  Tiny home) with a good rating.

Numbers:
- value score: review-adjusted rating compared with the price of the other
  stays in the same search (same area, same dates, same group size).
- standout score: rating that is pulled toward 4.8 when reviews are few, plus
  points for an unusual type, a sauna or hot tub, and value.
A stay that costs much less for the next weekend than for the planned
weekend gets a last-minute deal flag.
"""
import math
import re
import statistics
import time
from datetime import date, datetime, timedelta, timezone

from . import serp, setting
from .common import DATA, load_json, miles_between, save_json

STATE_FILE = DATA / "airbnb_state.json"
STORE_FILE = DATA / "airbnb_store.json"
KEEP_DAYS = 40


def _weekend(days_ahead):
    """First Friday at least `days_ahead` days from today, and the Sunday after."""
    day = date.today() + timedelta(days=days_ahead)
    while day.weekday() != 4:
        day += timedelta(days=1)
    return day, day + timedelta(days=2)


def _zscores(values):
    if len(values) < 2:
        return [0.0] * len(values)
    mean, spread = statistics.mean(values), statistics.pstdev(values)
    return [(v - mean) / spread if spread else 0.0 for v in values]


def _search(key, cfg, area, group, check_in, check_out):
    nights = (check_out - check_in).days
    params = {
        "engine": "airbnb",
        "check_in_date": check_in.isoformat(),
        "check_out_date": check_out.isoformat(),
        "adults": group["adults"],
        "room_type": "entire_home",
        "min_price": group["nightly_min"] * nights,
        "max_price": group["nightly_max"] * nights,
        "currency": "USD",
    }
    # A search by place name gives review counts and the property type. The map
    # reasons then drop the stays that are not in a beautiful place.
    if area.get("q"):
        params["q"] = area["q"]
    else:  # north, east, south, west
        params["map_bounds"] = ",".join(str(v) for v in area["box"])
    if group.get("bedrooms"):
        params["bedrooms"] = group["bedrooms"]
    if cfg.get("guest_favorite"):
        params["guest_favorite"] = "true"
    data = serp.call(key, "stays", **params)
    out = []
    for r in data.get("organic_results", []):
        total = r.get("extracted_price")
        if not r.get("listing_id") or not total:
            continue
        out.append(
            {
                "id": str(r["listing_id"]),
                "name": r.get("name") or r.get("title") or "",
                "title": r.get("title") or "",
                "description": r.get("description") or "",
                "link": (r.get("link") or "").split("?")[0],
                "rating": r.get("rating"),
                "reviews": r.get("reviews") or 0,
                "guest_favorite": "Guest favorite" in (r.get("badges") or []),
                "nightly": round(total / nights),
                "bedrooms": r.get("bedrooms"),
                "beds": r.get("beds"),
                "image": r.get("thumbnail"),
                "gps": r.get("gps_coordinates") or {},
            }
        )
    return out


def _value(batch):
    """Add the value score to one search result, in place."""
    rated = [b["rating"] for b in batch if b["rating"]]
    area_mean = statistics.mean(rated) if rated else 4.8
    median_price = statistics.median(b["nightly"] for b in batch)
    # Review-adjusted rating: few reviews pull the rating toward the area mean.
    quality = [
        ((b["reviews"] * (b["rating"] or area_mean)) + 25 * area_mean) / (b["reviews"] + 25)
        for b in batch
    ]
    price = [math.log(b["nightly"] / median_price) for b in batch]
    for b, zq, zp in zip(batch, _zscores(quality), _zscores(price)):
        b["value_score"] = max(0, min(100, round(50 + 18 * (zq - zp))))
        b["price_vs_area_pct"] = round(100 * (b["nightly"] / median_price - 1))


def derive(x, cfg, order):
    """Labels, the standout score, and the pass or fail of the bar for one stored stay.

    Computed from stored fields at each run, so a change to config.json takes
    effect without a new search. Returns None when the stay does not pass.
    """
    bar = cfg["standout"]
    kind = (x.get("title") or "").split(" in ")[0].strip()
    unusual = kind.lower() in bar["unusual_types"]
    words = sorted(bar["comfort_words"], key=len, reverse=True)
    text = " ".join([x.get("name", ""), x.get("description", "")])
    comfort = bool(re.search(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b", text, re.I))
    rating, reviews = x.get("rating") or 0, x.get("reviews") or 0
    # A search by map area gives no review count. The Guest favorite badge of
    # Airbnb then stands in for "many reviews".
    known = reviews > 0
    many = reviews >= bar["min_reviews"] if known else bool(x.get("guest_favorite"))
    some = reviews >= bar["setting_min_reviews"] if known else bool(x.get("guest_favorite"))
    if not known:
        reviews = 60  # a neutral weight for the score below
    passes = (rating >= bar["min_rating"] and many) or (
        len(x.get("why") or []) >= 2 and rating >= bar["setting_min_rating"] and some
    ) or (
        unusual and rating >= bar["unusual_min_rating"] and reviews >= bar["unusual_min_reviews"]
    )
    if not passes or not x.get("by_group"):
        return None
    if (x.get("drive_hours") or 0) > bar.get("max_drive_hours", 99):
        return None  # the search area was wider than a weekend trip
    if x.get("lat") is None or not x.get("why"):
        return None  # no map position, or the map gives no reason to go there
    first = next(x["by_group"][k] for k in order + list(x["by_group"]) if k in x["by_group"])
    main = first.get("planned") or first.get("last_minute")
    # Rating pulled toward 4.8 with the weight of 100 reviews, on a 0 to 60 scale.
    adjusted = (reviews * rating + 100 * 4.8) / (reviews + 100)
    score = 60 * max(0.0, min(1.0, (adjusted - 4.8) / 0.2))
    score = 0.5 * score + min(40, 7 * x.get("why_points", 0))  # the place counts most
    score += 8 * unusual + 6 * comfort + 6 * main["value_score"] / 100
    kinds = {w["kind"] for w in x["why"]}
    cats = set()
    if "ocean" in kinds:
        cats.add("ocean")
    if "wine" in kinds or comfort:
        cats.add("relaxing")
    if "park" in kinds:
        cats.update({"adventure"} | ({"mountain"} if x.get("area_category") == "mountain" else set()))
    if x.get("area_category") == "mountain":
        cats.add("mountain")
    if unusual:
        cats.add("quirky")
    return {
        **x,
        "kind": kind,
        "unusual": unusual,
        "comfort": comfort,
        "categories": sorted(c for c in cats if c),
        "standout_score": round(score),
        "value_score": main["value_score"],
        "nightly": main["nightly"],
    }


def fetch(config, env, seeds, force=False):
    """Return (payload, status). The payload lists the stays that pass the bar."""
    cfg = config["airbnb"]
    key = env.get("SERPAPI_KEY", "").strip()
    store = load_json(STORE_FILE, {"listings": {}, "last_minute_log": []})
    state = load_json(STATE_FILE, {})
    now = datetime.now(timezone.utc)

    last = state.get("last_run")
    due = force or not last or now - datetime.fromisoformat(last) >= timedelta(hours=cfg["min_hours_between_runs"])
    # The weekly search runs on set weekdays (Wednesday or Thursday), so the
    # last-minute price is for the weekend that comes next.
    if due and not force and last and now.weekday() not in cfg.get("search_weekdays", range(7)):
        due = False
    if not key:
        status = {"state": "off", "note": "No SERPAPI_KEY in .env"}
    elif not due:
        status = {"state": "cached", "note": f"Last Airbnb search {last[:16]} UTC"}
    else:
        cursor = state.get("cursor", 0) % len(cfg["areas"])
        areas = [cfg["areas"][(cursor + i) % len(cfg["areas"])] for i in range(cfg["areas_per_run"])]
        lm_groups = [g for g in cfg["groups"] if g.get("last_minute")]
        needed = len(areas) * (len(cfg["groups"]) + len(lm_groups))
        ok, note = serp.check("stays", needed, config, key)
        if not ok:
            status = {"state": "cached", "note": note}
        else:
            status = _run(config, key, store, areas, lm_groups)
            save_json(
                STATE_FILE,
                {"last_run": now.isoformat(), "cursor": (cursor + cfg["areas_per_run"]) % len(cfg["areas"])},
            )
            save_json(STORE_FILE, store)

    # Payload: stays seen in the last weeks that pass the bar, best first.
    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    order = [g["key"] for g in cfg["groups"]]
    area_cat = {a["name"]: a["category"] for a in cfg["areas"]}
    seed_names = [re.sub(r"^the\s+", "", s["name"].lower()) for s in seeds]
    listings, seen = [], 0
    places = setting.load_places()
    recent = [x for x in store["listings"].values() if x.get("seen", "") >= cutoff]
    located = [x for x in recent if x.get("lat") is not None and (x.get("rating") or 0) >= 4.8]
    elev = setting.elevations(located)
    coast = {a["name"] for a in cfg["areas"] if a["category"] == "ocean"}
    for x in recent:
        seen += 1
        x["area_category"] = area_cat.get(x.get("area"), "")
        if x.get("lat") is not None:
            x["why"], x["why_points"] = setting.reasons(x, elev.get(x["id"]), places, x.get("area") in coast)
        item = derive(x, cfg, order)
        if item:
            item["curated"] = any(n in item["name"].lower() for n in seed_names)
            listings.append(item)
    listings.sort(key=lambda x: -x["standout_score"])
    payload = {
        "listings": listings,
        "seen": seen,
        "last_minute_log": store.get("last_minute_log", [])[-8:],
        "groups": [{"key": g["key"], "label": g["label"]} for g in cfg["groups"]],
        "bar": {k: cfg["standout"][k] for k in ("min_rating", "min_reviews", "setting_min_rating", "setting_min_reviews")},
    }
    if status["state"] in ("ok", "cached"):
        status["note"] += f"; {len(listings)} of {seen} stays pass the bar"
    return payload, status


def _run(config, key, store, areas, lm_groups):
    cfg, home = config["airbnb"], config["home"]
    today = date.today().isoformat()
    planned_in, planned_out = _weekend(cfg["planned_days_ahead"])
    lm_in, lm_out = _weekend(cfg["last_minute_days_ahead"])
    errors, found, ratios = [], 0, []
    before = serp.used()["stays"]

    def remember(item, area, group, kind, check_in):
        """Store one search result. Prices and value scores are kept per group
        size, because a price for 2 guests and a price for 6 guests differ."""
        entry = store["listings"].get(item["id"], {})
        gps = item.pop("gps")
        if gps.get("latitude") is not None:
            dist = miles_between(home["lat"], home["lon"], gps["latitude"], gps["longitude"])
            entry["drive_hours"] = round(dist * 1.3 / 54, 1)
            entry["lat"], entry["lon"] = round(gps["latitude"], 5), round(gps["longitude"], 5)
        price = {
            "nightly": item.pop("nightly"),
            "value_score": item.pop("value_score"),
            "price_vs_area_pct": item.pop("price_vs_area_pct"),
            "check_in": check_in.isoformat(),
            "checked": today,
        }
        entry.update(item)
        entry.update(area=area["name"], seen=today)
        slot = entry.setdefault("by_group", {}).setdefault(group["key"], {})
        slot[kind] = price
        store["listings"][item["id"]] = entry
        return slot

    for area in areas:
        for group in cfg["groups"]:
            try:
                batch = _search(key, cfg, area, group, planned_in, planned_out)
            except Exception as err:
                errors.append(f"{area['name']} {group['key']}: {err}")
                continue
            if batch:
                _value(batch)
                for item in batch:
                    remember(item, area, group, "planned", planned_in)
                found += len(batch)
            time.sleep(0.5)
        for group in lm_groups:
            try:
                batch = _search(key, cfg, area, group, lm_in, lm_out)
            except Exception as err:
                errors.append(f"{area['name']} last minute: {err}")
                continue
            if batch:
                _value(batch)
                for item in batch:
                    slot = remember(item, area, group, "last_minute", lm_in)
                    planned, lm = slot.get("planned"), slot["last_minute"]
                    # Compare only with the planned price for the same group size.
                    if planned and planned["checked"] == today:
                        pct = round(100 * (1 - lm["nightly"] / planned["nightly"]))
                        lm["discount_pct"] = pct
                        lm["deal"] = pct >= cfg["last_minute_deal_pct"]
                        ratios.append(lm["nightly"] / planned["nightly"])
            time.sleep(0.5)

    if ratios:
        store.setdefault("last_minute_log", []).append(
            {
                "day": today,
                "matched": len(ratios),
                "median_pct": round(100 * (statistics.median(ratios) - 1)),
                "areas": [a["name"] for a in areas],
            }
        )
    # Drop stays that were not seen for a long time.
    cutoff = (date.today() - timedelta(days=KEEP_DAYS * 2)).isoformat()
    store["listings"] = {k: v for k, v in store["listings"].items() if v.get("seen", "") >= cutoff}

    spent = serp.used()
    note = f"{found} stays from {spent['stays'] - before} searches in {len(areas)} areas; {spent['total']} of {config['serpapi']['monthly_cap']} SerpApi searches this month"
    if errors:
        note += "; errors: " + "; ".join(errors)[:300]
    return {"state": "ok" if found else "error", "note": note}
