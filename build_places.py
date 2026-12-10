#!/usr/bin/env python3
"""One-time helper: write places.json with small towns and parks.

Towns come from the Open-Meteo place search. Park boundaries (a box around
each park) come from the OpenStreetMap search service Nominatim, at one
request each second. The radar uses places.json to give the reason for a stay,
for example "Walk to Mendocino" or "Near Point Reyes National Seashore".
"""
import json
import time
import urllib.parse
from pathlib import Path

from radar.common import UA_APP, get_json
from radar.weather import _geocode

HERE = Path(__file__).resolve().parent
WINE = {"Healdsburg", "Geyserville", "Calistoga", "St. Helena", "Yountville", "Glen Ellen", "Kenwood",
        "Sonoma", "Philo", "Boonville", "Murphys", "Carmel Valley Village", "Sebastopol"}
TOWNS = ["Mendocino", "Elk", "Gualala", "Jenner", "Bodega Bay", "Point Reyes Station", "Inverness",
         "Stinson Beach", "Bolinas", "Muir Beach", "Half Moon Bay", "Pescadero", "Carmel-by-the-Sea",
         "Pacific Grove", "Capitola", "Healdsburg", "Geyserville", "Calistoga", "St. Helena", "Yountville",
         "Glen Ellen", "Kenwood", "Sonoma", "Philo", "Boonville", "Guerneville", "Occidental", "Sebastopol",
         "Nevada City", "Truckee", "Tahoe City", "Murphys", "Carmel Valley Village", "Sausalito", "Tiburon",
         "Big Sur", "Little River", "Albion", "Point Arena", "Tomales", "Duncans Mills", "Graton"]
PARKS = ["Point Reyes National Seashore", "Mount Tamalpais State Park", "Muir Woods National Monument",
         "Samuel P. Taylor State Park", "Tomales Bay State Park", "Sonoma Coast State Park", "Salt Point State Park",
         "Armstrong Redwoods State Natural Reserve", "Russian Gulch State Park", "Van Damme State Park",
         "Mendocino Headlands State Park", "MacKerricher State Park", "Hendy Woods State Park",
         "Big Basin Redwoods State Park", "Henry Cowell Redwoods State Park", "Butano State Park",
         "Año Nuevo State Park", "Wilder Ranch State Park", "Point Lobos State Natural Reserve",
         "Garrapata State Park", "Pfeiffer Big Sur State Park", "Julia Pfeiffer Burns State Park",
         "Andrew Molera State Park", "Yosemite National Park", "Emerald Bay State Park", "D. L. Bliss State Park",
         "Ed Z'berg Sugar Pine Point State Park", "Donner Memorial State Park", "Robert Louis Stevenson State Park",
         "Bothe-Napa Valley State Park", "Jack London State Historic Park", "Sugarloaf Ridge State Park",
         "South Yuba River State Park", "Gualala Point Regional Park", "Manchester State Park"]


def main():
    cache = {"geo": {}, "climate": {}}
    towns, parks, missing = [], [], []
    for name in TOWNS:
        spot = _geocode(cache, name, "United States", "California")
        if spot:
            towns.append({"name": name, "lat": round(spot[0], 4), "lon": round(spot[1], 4), "wine": name in WINE})
        else:
            missing.append(name)
    for name in PARKS:
        query = urllib.parse.urlencode({"q": name + ", California", "format": "json", "limit": 1})
        found = get_json("https://nominatim.openstreetmap.org/search?" + query, retries=1, ua=UA_APP)
        time.sleep(1.1)
        if not found:
            missing.append(name)
            continue
        south, north, west, east = (float(v) for v in found[0]["boundingbox"])
        parks.append({"name": name.replace("Ed Z'berg ", ""), "south": round(south, 4), "north": round(north, 4), "west": round(west, 4), "east": round(east, 4)})
    (HERE / "places.json").write_text(json.dumps({"towns": towns, "parks": parks}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(towns)} towns, {len(parks)} parks. Not found: {missing}")


if __name__ == "__main__":
    main()
