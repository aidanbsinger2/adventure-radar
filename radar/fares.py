"""Fares from SFO through SerpApi (Google Flights). Needs SERPAPI_KEY in .env.

Two trip patterns, set in config.json:
- weekend: leave Thursday or Friday, return Sunday or Monday.
- week:    leave Thursday, Friday or Saturday, return the next Saturday,
           Sunday or Monday.

Two checks:
1. Home routes: one price calendar per route and trip length. A fare is "low"
   when it is far below the median for the same route and the same pattern.
2. Anywhere: Google's deal list from SFO for each pattern, with the discount
   against the usual price.

A run sends len(home_routes) * len(trips) + len(anywhere_durations) searches.
A hard monthly budget keeps the total below the free SerpApi plan.
"""
import statistics
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

from . import serp
from .common import DATA, load_json, save_json

STATE_FILE = DATA / "fares_state.json"
HISTORY_FILE = DATA / "fare_history.json"


def _call(key, **params):
    return serp.call(key, "fares", **params)


def _google_link(origin, route, out_day, back_day):
    q = f"Flights from {origin} to {route['name']} on {out_day} through {back_day}"
    return "https://www.google.com/travel/flights?q=" + urllib.parse.quote(q)


def _history_log(history, route_name, kind):
    """Baseline log for one route and one trip pattern (migrates old keys)."""
    if route_name in history:  # log from before trip patterns = weekend trips
        history[f"{route_name}|weekend"] = history.pop(route_name)
    return history.setdefault(f"{route_name}|{kind}", [])


def _home_routes(key, config, history):
    cfg, origin = config["fares"], config["home"]["airport"]
    start = date.today() + timedelta(days=cfg["first_day_offset"])
    end = date.today() + timedelta(days=cfg["days_ahead"])
    results, errors = [], []
    for route in config["home_routes"]:
        by_kind = {}
        for trip in cfg["trips"]:
            kind, nights = trip["kind"], trip["nights"]
            rule = cfg["rules"][kind]
            try:
                data = _call(
                    key,
                    engine="google_flights_calendar",
                    departure_id=origin,
                    arrival_id=route["arrival_id"],
                    type=1,
                    round_trip_days=nights,
                    date_range_start=start.isoformat(),
                    date_range_end=end.isoformat(),
                    currency="USD",
                    hl="en",
                    gl="us",
                )
            except Exception as err:
                errors.append(f"{route['name']} {nights} nights: {err}")
                continue
            for p in data.get("prices", []):
                try:
                    out_day = datetime.fromisoformat(p["outbound_date"])
                    back_day = datetime.fromisoformat(p["return_date"])
                    price = int(p["price"])
                except (KeyError, TypeError, ValueError):
                    continue
                if out_day.weekday() not in rule["out"] or back_day.weekday() not in rule["back"]:
                    continue
                by_kind.setdefault(kind, []).append(
                    {
                        "outbound": p["outbound_date"],
                        "return": p["return_date"],
                        "nights": nights,
                        "price": price,
                        "google_low": bool(p.get("low_price")),
                    }
                )
            time.sleep(0.5)
        trips = {}
        for kind, options in by_kind.items():
            prices = [o["price"] for o in options]
            log = _history_log(history, route["name"], kind)
            log.append(
                {
                    "day": date.today().isoformat(),
                    "median": statistics.median(prices),
                    "min": min(prices),
                    "n": len(prices),
                }
            )
            del log[:-200]
            # Baseline: median of this route and pattern over all runs, so each
            # route is compared with its own usual price (Nantucket is not Boston).
            baseline = statistics.median([row["median"] for row in log])
            for o in options:
                o["vs_usual_pct"] = round(100 * (o["price"] / baseline - 1))
                # Low = far below the usual fare and close to the best fare.
                o["low"] = o["price"] <= cfg["low_ratio"] * baseline and o["price"] <= 1.05 * min(prices)
                o["link"] = _google_link(origin, route, o["outbound"], o["return"])
            options.sort(key=lambda o: (o["price"], o["outbound"]))
            trips[kind] = {
                "usual_price": round(baseline),
                "lowest_price": options[0]["price"],
                "runs_in_baseline": len(log),
                "low_count": sum(1 for o in options if o["low"]),
                "options": options[:8],
            }
        if trips:
            results.append({"route": route["name"], "trips": trips})
    return results, errors


def _anywhere(key, config, errors):
    cfg_f = config["fares"]
    floor = cfg_f["deals_min_discount_pct"]
    out = []
    for duration in config["fares"]["anywhere_durations"]:
        try:
            data = _call(
                key,
                engine="google_flights_deals",
                departure_id=config["home"]["airport"],
                travel_duration=duration["travel_duration"],
                currency="USD",
                hl="en",
                gl="us",
            )
        except Exception as err:
            errors.append(f"Anywhere {duration['kind']}: {err}")
            continue
        for d in data.get("deals", []):
            pct = d.get("discount_percentage") or 0
            if pct < floor:
                continue
            # More than the price cap: keep only an extraordinary discount.
            if (d.get("price") or 0) > cfg_f["anywhere_price_cap"] and pct < cfg_f["anywhere_extra_discount_pct"]:
                continue
            out.append(
                {
                    "trip": duration["kind"],
                    "destination": ", ".join(x for x in (d.get("name"), d.get("country")) if x),
                    "price": d.get("price"),
                    "usual_price": d.get("average_price"),
                    "discount_pct": pct,
                    "outbound": d.get("outbound_date"),
                    "return": d.get("return_date"),
                    "airline": d.get("airline"),
                    "stops": d.get("stops"),
                    "about": d.get("highlights") or d.get("description"),
                    "image": d.get("thumbnail"),
                    "link": d.get("flight_link"),
                }
            )
        time.sleep(0.5)
    out.sort(key=lambda d: -d["discount_pct"])
    return out[:60]


def fetch(config, env, cached, force=False):
    """Return (payload, status). `cached` is the fares block of the last run.

    `force` skips the wait between runs. It never skips the monthly budget.
    """
    key = env.get("SERPAPI_KEY", "").strip()
    if not key:
        return cached, {"state": "off", "note": "No SERPAPI_KEY in .env"}
    cfg = config["fares"]
    state = load_json(STATE_FILE, {})
    now = datetime.now(timezone.utc)
    last = state.get("last_run")
    gap = cfg["min_hours_between_runs"]
    if not force and last and cached and now - datetime.fromisoformat(last) < timedelta(hours=gap):
        return cached, {"state": "cached", "note": f"Last fare check {last[:16]} UTC"}

    # Hard budget: never send more searches than the free plan allows.
    needed = len(config["home_routes"]) * len(cfg["trips"]) + len(cfg["anywhere_durations"])
    ok, note = serp.check("fares", needed, config, key)
    if not ok:
        return cached, {"state": "cached", "note": note}
    before = serp.used()["fares"]

    history = load_json(HISTORY_FILE, {})
    routes, errors = _home_routes(key, config, history)
    anywhere = _anywhere(key, config, errors)
    save_json(STATE_FILE, {"last_run": now.isoformat()})  # a failed run also waits
    if not routes and not anywhere:
        return cached, {"state": "error", "note": "; ".join(errors)[:300]}
    save_json(HISTORY_FILE, history)
    payload = {"routes": routes, "anywhere": anywhere, "checked": now.isoformat()}
    spent = serp.used()
    status = {
        "state": "ok",
        "note": f"{spent['fares'] - before} SerpApi searches; {spent['total']} of {config['serpapi']['monthly_cap']} this month",
    }
    if errors:
        status["note"] += "; errors: " + "; ".join(errors)[:300]
    return payload, status
