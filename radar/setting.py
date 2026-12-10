"""The reason a stay is in a beautiful place, from map data and not from words.

For the coordinates of a stay, this module measures:
- water:   the sea-level surface (ocean or bay) within 0.5 or 1 mile, from the
           Open-Meteo elevation service. Elevation 0 means open water.
- hill:    the stay is much higher than the land 1 mile around, so a view is likely.
- town:    the distance to the nearest small town in places.json.
- wine:    a wine town within 5 miles.
- park:    the stay is inside, or within 2 miles of, the box around a park.
- view:    the title names a view. This counts only with water or a hill.

Elevation results are cached for each stay, so a stay costs one lookup one time.
"""
import math
import re
import time

from .common import DATA, ROOT, get_json, load_json, miles_between, save_json

ELEVATION = "https://api.open-meteo.com/v1/elevation?"
CACHE_FILE = DATA / "setting_cache.json"
RINGS = (0.5, 1.0)  # miles
VIEW = re.compile(r"\b(ocean ?view|ocean ?front|oceanfront|sea view|bay view|vineyard view|valley view|mountain view|lake view|panoramic|views?|overlook(?:ing)?|vista|bluff|cliff|ridge(?:top)?|hilltop)\b", re.I)


def _ring(lat, lon, miles):
    """Eight points around a position, at the given distance."""
    out = []
    for k in range(8):
        angle = math.radians(45 * k)
        out.append(
            (
                lat + miles / 69.0 * math.cos(angle),
                lon + miles / (69.0 * math.cos(math.radians(lat))) * math.sin(angle),
            )
        )
    return out


def elevations(items):
    """Fill the cache for stays {id, lat, lon} that are not in it. Returns the cache."""
    cache = load_json(CACHE_FILE, {})
    todo = [x for x in items if x["id"] not in cache]
    for start in range(0, len(todo), 5):  # 5 stays x 17 points = 85 points in one request
        batch = todo[start : start + 5]
        points = []
        for x in batch:
            points.append((x["lat"], x["lon"]))
            for miles in RINGS:
                points += _ring(x["lat"], x["lon"], miles)
        url = ELEVATION + "latitude=" + ",".join(f"{p[0]:.5f}" for p in points) + "&longitude=" + ",".join(f"{p[1]:.5f}" for p in points)
        try:
            values = get_json(url, timeout=40, retries=1)["elevation"]
        except Exception:
            break  # try again at the next run
        for i, x in enumerate(batch):
            block = values[i * 17 : (i + 1) * 17]
            cache[x["id"]] = {"here": block[0], "half": block[1:9], "one": block[9:17]}
        time.sleep(0.4)
    save_json(CACHE_FILE, cache)
    return cache


def reasons(x, elev, places, coast_area):
    """Return (list of reason objects, points). Each reason has a kind and a text."""
    lat, lon = x["lat"], x["lon"]
    out, points = [], 0
    water = hill = False
    if elev:
        wet_half = sum(1 for v in elev["half"] if v is not None and v <= 0)
        wet_one = sum(1 for v in elev["one"] if v is not None and v <= 0)
        label = "Ocean" if coast_area else "Water"
        if wet_half >= 2:
            water = True
            out.append({"kind": "ocean", "text": f"{label} within 0.5 mi"})
            points += 3
        elif wet_one >= 2:
            water = True
            out.append({"kind": "ocean", "text": f"{label} within 1 mi"})
            points += 2
        if not water and not coast_area:
            # A lake is flat: three or more points at one elevation that is not above the stay.
            for ring, miles in ((elev["half"], "0.5"), (elev["one"], "1")):
                vals = [round(v) for v in ring if v is not None]
                flat = max(set(vals), key=vals.count) if vals else None
                if flat is not None and vals.count(flat) >= 3 and elev["here"] is not None and flat <= elev["here"]:
                    water = True
                    out.append({"kind": "ocean", "text": f"Lake within {miles} mi"})
                    points += 2
                    break
        land = [v for v in elev["one"] if v is not None]
        if land and elev["here"] is not None:
            rise_ft = (elev["here"] - sum(land) / len(land)) * 3.281
            if rise_ft >= 150:
                hill = True
                out.append({"kind": "hill", "text": f"On a hill, {round(rise_ft / 10) * 10} ft above the land around"})
                points += 1
    towns = sorted((miles_between(lat, lon, t["lat"], t["lon"]), t) for t in places["towns"])
    if towns:
        dist, town = towns[0]
        if dist <= 1.0:
            out.append({"kind": "town", "text": f"Walk to {town['name']} ({dist:.1f} mi)"})
            points += 3
        elif dist <= 4.0:
            out.append({"kind": "town", "text": f"{town['name']} {round(dist)} mi"})
            points += 1
        wine = [(d, t) for d, t in towns if t.get("wine") and d <= 5.0]
        if wine:
            out.append({"kind": "wine", "text": f"Wine country, near {wine[0][1]['name']}"})
            points += 2
    best = None
    for park in places["parks"]:
        dlat = max(park["south"] - lat, 0, lat - park["north"]) * 69.0
        dlon = max(park["west"] - lon, 0, lon - park["east"]) * 69.0 * math.cos(math.radians(lat))
        dist = math.hypot(dlat, dlon)
        if dist <= 2.0 and (best is None or dist < best[0]):
            best = (dist, park)
    if best:
        out.append({"kind": "park", "text": ("In " if best[0] == 0 else "Near ") + best[1]["name"]})
        points += 2
    m = VIEW.search(x.get("name") or "")
    if m and (water or hill):
        out.append({"kind": "view", "text": f'View in the title ("{m.group(0).lower()}"), and the map agrees'})
        points += 2
    return out, points


def load_places():
    return load_json(ROOT / "places.json", {"towns": [], "parks": []})


UNUSUAL = re.compile(r"treehouse|yurt|dome|tower|lighthouse|airstream|a-frame|tiny|train|houseboat|human nest|hut|tent|caboose|lookout", re.I)
LODGING = re.compile(r"hotel|inn|lodge|resort|cottage|motor|hostel|b&b|bed and breakfast", re.I)


def seed_settings(seed, places):
    """Setting groups for a stay that writers name. The position is the town,
    so the groups come from the town, the category, and the type of stay."""
    out = set()
    if seed.get("category") == "ocean":
        out.add("ocean")
    if seed.get("category") in ("adventure", "mountain"):
        out.add("park")
    if seed.get("category") == "quirky" or UNUSUAL.search(seed.get("kind") or ""):
        out.add("unusual")
    if seed.get("splurge"):
        out.add("splurge")
    if seed.get("lat") is not None:
        towns = sorted((miles_between(seed["lat"], seed["lon"], t["lat"], t["lon"]), t) for t in places["towns"])
        if any(t.get("wine") and d <= 5.0 for d, t in towns):
            out.add("wine")
        if towns and towns[0][0] <= 1.5 and LODGING.search(seed.get("kind") or ""):
            out.add("town")
        for park in places["parks"]:
            dlat = max(park["south"] - seed["lat"], 0, seed["lat"] - park["north"]) * 69.0
            dlon = max(park["west"] - seed["lon"], 0, seed["lon"] - park["east"]) * 69.0 * math.cos(math.radians(seed["lat"]))
            if math.hypot(dlat, dlon) <= 2.0:
                out.add("park")
                break
    return sorted(out)
