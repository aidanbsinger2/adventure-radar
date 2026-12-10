"""Typical weather by month for each destination and stay.

Source: Open-Meteo (free, no key). Geocoding turns a city name into
coordinates. The archive service gives three years of daily weather, which
this module turns into 12 monthly normals. Results are cached on disk, so each
place costs two requests one time only.
"""
import time
import urllib.parse

from .common import DATA, get_json, load_json, miles_between, save_json

GEO = "https://geocoding-api.open-meteo.com/v1/search?"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive?"
CACHE_FILE = DATA / "weather_cache.json"
YEARS = ("2023-01-01", "2025-12-31", 3)


def _geocode(cache, name, country, admin1=None):
    """Coordinates of a place. `admin1` is the state or region, when known."""
    key = f"{name}|{country}|{admin1 or ''}".lower().rstrip("|")
    if key in cache["geo"]:
        return cache["geo"][key]
    query = urllib.parse.urlencode({"name": name, "count": 20, "language": "en", "format": "json"})
    results = get_json(GEO + query, retries=1).get("results") or []
    if admin1:
        pool = [r for r in results if (r.get("admin1") or "").lower() == admin1.lower()]
    else:
        want = (country or "").lower()
        pool = [r for r in results if want and want in (r.get("country") or "").lower()] or results
    best = max(pool, key=lambda r: r.get("population") or 0) if pool else None
    cache["geo"][key] = [best["latitude"], best["longitude"]] if best else None
    time.sleep(0.15)
    return cache["geo"][key]


def _climate(cache, lat, lon):
    key = f"{lat:.2f},{lon:.2f}"
    if key in cache["climate"]:
        return cache["climate"][key]
    query = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.3f}",
            "longitude": f"{lon:.3f}",
            "start_date": YEARS[0],
            "end_date": YEARS[1],
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,snowfall_sum",
            "temperature_unit": "fahrenheit",
            "precipitation_unit": "inch",
            "timezone": "auto",
        }
    )
    try:
        daily = get_json(ARCHIVE + query, timeout=60, retries=0)["daily"]
    except Exception:
        time.sleep(20)  # Open-Meteo limits requests per minute; wait and try once more
        daily = get_json(ARCHIVE + query, timeout=60, retries=0)["daily"]
    hi, lo, wet, snow = ([[] for _ in range(12)] for _ in range(4))
    for i, stamp in enumerate(daily["time"]):
        m = int(stamp[5:7]) - 1
        if daily["temperature_2m_max"][i] is not None:
            hi[m].append(daily["temperature_2m_max"][i])
        if daily["temperature_2m_min"][i] is not None:
            lo[m].append(daily["temperature_2m_min"][i])
        wet[m].append(1 if (daily["precipitation_sum"][i] or 0) >= 0.04 else 0)
        snow[m].append(daily["snowfall_sum"][i] or 0)
    mean = lambda xs: round(sum(xs) / len(xs)) if xs else None
    out = {
        "hi": [mean(x) for x in hi],
        "lo": [mean(x) for x in lo],
        "wet": [round(sum(x) / YEARS[2]) for x in wet],  # wet days in the month
        "snow": [round(sum(x) / YEARS[2]) for x in snow],  # inches in the month
    }
    cache["climate"][key] = out
    time.sleep(1.0)
    return out


def _split(destination):
    parts = [p.strip() for p in (destination or "").split(",") if p.strip()]
    if not parts:
        return None, None
    return parts[0], (parts[-1] if len(parts) > 1 else None)


def annotate(radar, config):
    """Attach a `weather` block of monthly normals to every item. Returns a note."""
    cache = load_json(CACHE_FILE, {})
    cache.setdefault("geo", {})
    cache.setdefault("climate", {})
    done = failed = 0

    def by_coords(item, lat, lon):
        nonlocal done, failed
        try:
            item["weather"] = _climate(cache, float(lat), float(lon))
            done += 1
        except Exception:
            failed += 1

    def by_name(item, destination):
        nonlocal failed
        name, country = _split(destination)
        if not name:
            return
        try:
            spot = _geocode(cache, name, country)
        except Exception:
            failed += 1
            return
        if spot:
            by_coords(item, spot[0], spot[1])

    try:
        for stay in radar.get("stays") or []:
            by_coords(stay, stay["lat"], stay["lon"])
        home = config["home"]
        for seed in radar.get("seed_stays") or []:
            try:
                spot = _geocode(cache, seed["town"], "United States", seed.get("state"))
            except Exception:
                failed += 1
                continue
            if spot:
                dist = miles_between(home["lat"], home["lon"], spot[0], spot[1])
                seed["drive_hours"] = round(dist * 1.3 / 54, 1)
                seed["lat"], seed["lon"] = spot[0], spot[1]
                by_coords(seed, spot[0], spot[1])
        areas = {a["name"]: a for a in config.get("airbnb", {}).get("areas", [])}
        area_weather = {}
        for item in (radar.get("airbnb") or {}).get("listings") or []:
            area = areas.get(item.get("area"))
            if not area:
                continue
            if area["name"] not in area_weather:
                holder = {}
                by_coords(holder, area["lat"], area["lon"])
                area_weather[area["name"]] = holder.get("weather")
            if area_weather[area["name"]]:
                item["weather"] = area_weather[area["name"]]
        for deal in radar.get("flight_deals") or []:
            by_name(deal, deal.get("destination"))
        fares = radar.get("fares") or {}
        coords = {r["name"]: r for r in config["home_routes"]}
        for route in fares.get("routes") or []:
            spot = coords.get(route["route"], {})
            if "lat" in spot:
                by_coords(route, spot["lat"], spot["lon"])
        for deal in fares.get("anywhere") or []:
            by_name(deal, deal.get("destination"))
    finally:
        save_json(CACHE_FILE, cache)
    note = f"{done} places with weather"
    if failed:
        note += f"; {failed} failed"
    return note
