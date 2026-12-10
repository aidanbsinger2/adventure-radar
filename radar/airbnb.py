"""Airbnb stays in Northern California through the SerpApi Airbnb search.

Each weekly run covers some of the areas in config.json (the next run covers
the next areas). For each area the run sends:
- one search per group size for a weekend about 5 weeks ahead ("planned"),
- one search for the next weekend ("last minute"), for the groups that ask for it.

Scores, computed inside one search result (same area, same dates, same group):
- value: review-adjusted rating compared with the price of the other stays.
- fun:   points for an unusual building, a big view, and designed comfort.
A stay that costs much less for the next weekend than for the planned
weekend gets a last-minute deal flag.
"""
import math
import re
import statistics
import time
from datetime import date, datetime, timedelta, timezone

from . import serp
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


def _fun(text, features):
    hits, points = [], 0
    for key, feature in features.items():
        words = sorted(feature["words"], key=len, reverse=True)
        if re.search(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b", text, re.I):
            hits.append(key)
            points += feature["points"]
    return hits, points


def _search(key, cfg, area, group, check_in, check_out):
    nights = (check_out - check_in).days
    params = {
        "engine": "airbnb",
        "q": area["q"],
        "check_in_date": check_in.isoformat(),
        "check_out_date": check_out.isoformat(),
        "adults": group["adults"],
        "room_type": "entire_home",
        "min_price": group["nightly_min"] * nights,
        "max_price": group["nightly_max"] * nights,
        "currency": "USD",
    }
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


def _score(batch, features):
    """Add value and fun scores to one search result, in place."""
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
        b["fun"], b["fun_points"] = _fun(" ".join([b["name"], b["title"], b["description"]]), features)
        if b["guest_favorite"]:
            b["fun_points"] += 1


def fetch(config, env, seeds, force=False):
    """Return (payload, status). The payload lists every stay seen in the last weeks."""
    cfg = config["airbnb"]
    key = env.get("SERPAPI_KEY", "").strip()
    store = load_json(STORE_FILE, {"listings": {}, "last_minute_log": []})
    state = load_json(STATE_FILE, {})
    now = datetime.now(timezone.utc)
    status = None

    last = state.get("last_run")
    due = force or not last or now - datetime.fromisoformat(last) >= timedelta(hours=cfg["min_hours_between_runs"])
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
            status = _run(config, key, store, areas, lm_groups, seeds)
            save_json(
                STATE_FILE,
                {"last_run": now.isoformat(), "cursor": (cursor + cfg["areas_per_run"]) % len(cfg["areas"])},
            )
            save_json(STORE_FILE, store)

    # Payload: stays seen in the last weeks, best first.
    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    order = [g["key"] for g in cfg["groups"]]
    listings = []
    for x in store["listings"].values():
        if x.get("seen", "") < cutoff or not x.get("by_group"):
            continue
        first = next(x["by_group"][k] for k in order + list(x["by_group"]) if k in x["by_group"])
        main = first.get("planned") or first.get("last_minute")
        listings.append({**x, "value_score": main["value_score"], "nightly": main["nightly"]})
    listings.sort(key=lambda x: -(x["value_score"] + 10 * x.get("fun_points", 0)))
    log = store.get("last_minute_log", [])[-8:]
    payload = {
        "listings": listings,
        "last_minute_log": log,
        "groups": [{"key": g["key"], "label": g["label"]} for g in cfg["groups"]],
    }
    return payload, status


def _run(config, key, store, areas, lm_groups, seeds):
    cfg, home = config["airbnb"], config["home"]
    features = cfg["fun_features"]
    today = date.today().isoformat()
    planned_in, planned_out = _weekend(cfg["planned_days_ahead"])
    lm_in, lm_out = _weekend(cfg["last_minute_days_ahead"])
    seed_names = [re.sub(r"^the\s+", "", s["name"].lower()) for s in seeds]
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
        cats = {area["category"]}
        if "unusual" in item["fun"]:
            cats.add("quirky")
        if "comfort" in item["fun"]:
            cats.add("relaxing")
        curated = any(n in item["name"].lower() for n in seed_names)
        price = {
            "nightly": item.pop("nightly"),
            "value_score": item.pop("value_score"),
            "price_vs_area_pct": item.pop("price_vs_area_pct"),
            "check_in": check_in.isoformat(),
            "checked": today,
        }
        entry.update(item)
        entry.update(
            area=area["name"],
            categories=sorted(cats),
            curated=curated,
            fun_points=item["fun_points"] + (2 if curated else 0),
            seen=today,
        )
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
                _score(batch, features)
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
                _score(batch, features)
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
