"""Fire lookouts and Forest Service cabins on Recreation.gov.

Finds the unique single-cabin facilities in California, reads the nightly
availability for the next months, and reports open weekend nights. A night
that is open now but was booked at the last run is a fresh cancellation.
"""
import re
import time
from datetime import date, datetime, timedelta

from .common import DATA, get_json, load_json, miles_between, save_json

SEARCH = "https://www.recreation.gov/api/search?"
AVAIL = (
    "https://www.recreation.gov/api/camps/availability/campground/{id}/month"
    "?start_date={month}T00%3A00%3A00.000Z"
)
STATE_FILE = DATA / "stays_state.json"


def _candidates(cfg, home):
    name_re = re.compile(cfg["name_pattern"], re.I)
    exclude_re = re.compile(cfg["name_exclude"], re.I)
    found = {}
    for query in cfg["searches"]:
        for r in get_json(SEARCH + query).get("results", []):
            fid = r.get("entity_id")
            name = r.get("name", "")
            if not fid or fid in found:
                continue
            if not name_re.search(name) or exclude_re.search(name):
                continue
            try:
                lat, lon = float(r["latitude"]), float(r["longitude"])
                count = int(r.get("campsites_count") or 1)
            except (KeyError, TypeError, ValueError):
                continue
            if count > cfg["max_campsites"]:
                continue
            if r.get("parent_name") in cfg.get("exclude_areas", []):
                continue
            dist = miles_between(home["lat"], home["lon"], lat, lon)
            if dist > cfg["max_miles"]:
                continue
            found[fid] = {
                "id": fid,
                "name": name.title().replace("(Ca)", "").strip(),
                "area": r.get("parent_name", ""),
                "rating": round(float(r.get("average_rating") or 0), 2),
                "ratings": int(r.get("number_of_ratings") or 0),
                "lat": lat,
                "lon": lon,
                "miles": round(dist),
                # Rough estimate: 1.3 road miles per straight mile at 54 mph.
                "drive_hours": round(dist * 1.3 / 54, 1),
                "image": r.get("preview_image_url"),
                "link": f"https://www.recreation.gov/camping/campgrounds/{fid}",
                "kind": "Fire lookout" if "LOOKOUT" in name.upper() else "Cabin",
            }
        time.sleep(0.3)
    return found


def _months(n):
    first = date.today().replace(day=1)
    out = []
    for _ in range(n):
        out.append(first.isoformat())
        first = (first + timedelta(days=32)).replace(day=1)
    return out


def _nights(fid, cfg):
    """Return {date: status} merged over the cabin/lookout sites of a facility."""
    type_re = re.compile(cfg["site_types"], re.I)
    nights = {}
    for month in _months(cfg["months_ahead"]):
        data = get_json(AVAIL.format(id=fid, month=month))
        sites = list(data.get("campsites", {}).values())
        typed = [s for s in sites if type_re.search(s.get("campsite_type", ""))]
        for site in typed or sites:
            for stamp, status in site.get("availabilities", {}).items():
                day = stamp[:10]
                # "Available" on any site wins over every other status.
                if status == "Available" or day not in nights:
                    nights[day] = status
        time.sleep(1.6)
    return nights


def fetch(config, previous_stays=()):
    """`previous_stays` is the stay list of the last run, used when a check fails."""
    cfg, home = config["stays"], config["home"]
    today = date.today().isoformat()
    previous = load_json(STATE_FILE, {})
    last_good = {s["id"]: s for s in previous_stays if not s.get("stale_error")}
    state, out, limited = {}, [], False
    # Check the stays with the oldest data first. When Recreation.gov limits the
    # request rate, the next run then starts with the stays that were skipped.
    candidates = sorted(
        _candidates(cfg, home).items(),
        key=lambda pair: previous.get(pair[0], {}).get("checked_at", ""),
    )
    for fid, stay in candidates:
        nights, error = {}, None
        if limited:
            error = "skipped: Recreation.gov rate limit"
        else:
            try:
                nights = _nights(fid, cfg)
            except Exception as err:
                error = str(err)
                limited = "429" in error
        if error:
            # Keep the last good numbers. Do not record a false "booked" state.
            if fid in previous:
                state[fid] = previous[fid]
            if fid in last_good:
                stay = dict(last_good[fid], new_open=[], stale=True)
            else:
                stay.update(
                    open_nights=0, open_weekend_nights=[], full_weekends=[], new_open=[],
                    booked_pct=None, not_released=0, season_closed=False, stale_error=error,
                )
            out.append(stay)
            continue
        future = {d: s for d, s in nights.items() if d >= today}
        open_days = sorted(d for d, s in future.items() if s == "Available")
        booked = sum(1 for s in future.values() if s == "Reserved")
        weekend = [d for d in open_days if datetime.fromisoformat(d).weekday() in (4, 5)]
        open_set = set(open_days)
        full_weekends = [
            d
            for d in weekend
            if datetime.fromisoformat(d).weekday() == 4
            and (date.fromisoformat(d) + timedelta(days=1)).isoformat() in open_set
        ]
        prev = previous.get(fid)
        new_open = (
            [d for d in weekend if d not in set(prev.get("open", []))] if prev else []
        )
        state[fid] = {
            "open": open_days,
            "checked": today,
            "checked_at": datetime.now().isoformat(timespec="seconds"),
        }
        total = booked + len(open_days)
        stay.update(
            {
                "open_nights": len(open_days),
                "open_weekend_nights": weekend[:40],
                "full_weekends": full_weekends[:20],
                "new_open": new_open,
                "booked_pct": round(100 * booked / total) if total else None,
                "not_released": sum(1 for s in future.values() if s == "NYR"),
                "season_closed": total == 0,
                "stale": False,
            }
        )
        out.append(stay)
    save_json(STATE_FILE, state)
    # Fresh cancellations first, then stays with an open weekend night (nearest
    # first), then fully booked stays, then stays closed for the season.
    out.sort(
        key=lambda s: (
            -len(s["new_open"]),
            s["season_closed"],
            not s["open_weekend_nights"],
            s["miles"],
        )
    )
    failed = sum(1 for s in out if s.get("stale") or s.get("stale_error"))
    return out, failed
