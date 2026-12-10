"""The coming weekend: dates and the real weather forecast for some places.

Source: Open-Meteo forecast (free, no key). One request gives all places.
The website joins this forecast with the events, the open stays, and the
last-minute prices for the same dates.
"""
import urllib.parse
from datetime import date, timedelta

from .common import get_json

FORECAST = "https://api.open-meteo.com/v1/forecast?"

# WMO weather codes, in plain words.
WORDS = [
    (0, "Clear"), (2, "Mostly clear"), (3, "Cloudy"), (48, "Fog"), (57, "Drizzle"),
    (67, "Rain"), (77, "Snow"), (82, "Showers"), (86, "Snow showers"), (99, "Thunderstorm"),
]


def _word(code):
    for limit, word in WORDS:
        if code <= limit:
            return word
    return "Unknown"


def fetch(config):
    """Return (payload, note)."""
    today = date.today()
    # Monday to Thursday: the coming Friday. Friday to Sunday: this weekend.
    friday = today - timedelta(days=today.weekday() - 4) if today.weekday() >= 4 else today + timedelta(days=4 - today.weekday())
    days = [(friday + timedelta(days=i)).isoformat() for i in range(3)]
    places = config["weekend"]["places"]
    query = urllib.parse.urlencode(
        {
            "latitude": ",".join(str(p["lat"]) for p in places),
            "longitude": ",".join(str(p["lon"]) for p in places),
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,snowfall_sum",
            "temperature_unit": "fahrenheit",
            "precipitation_unit": "inch",
            "timezone": "America/Los_Angeles",
            "forecast_days": 10,
        }
    )
    data = get_json(FORECAST + query, timeout=40)
    if isinstance(data, dict):
        data = [data]
    out = []
    for place, block in zip(places, data):
        daily = block.get("daily") or {}
        rows = []
        for i, stamp in enumerate(daily.get("time") or []):
            if stamp not in days:
                continue
            rows.append(
                {
                    "date": stamp,
                    "hi": round(daily["temperature_2m_max"][i]),
                    "lo": round(daily["temperature_2m_min"][i]),
                    "rain_pct": daily["precipitation_probability_max"][i],
                    "rain_in": round(daily["precipitation_sum"][i] or 0, 2),
                    "snow_in": round(daily["snowfall_sum"][i] or 0, 1),
                    "sky": _word(daily["weather_code"][i]),
                }
            )
        out.append({"name": place["name"], "about": place.get("about", ""), "days": rows})
    return {"friday": days[0], "days": days, "places": out}, f"forecast for {len(out)} places, {days[0]} to {days[2]}"
