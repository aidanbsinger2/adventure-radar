#!/usr/bin/env python3
"""Refresh every source and write site/data/radar.json.

Usage:  python3 run.py            # all sources
        python3 run.py --skip-stays   # faster, no Recreation.gov calls
        python3 run.py --force-fares  # fare check now (the monthly budget still applies)
        python3 run.py --force-airbnb # Airbnb search now (the monthly budget still applies)
"""
import sys
import time
from datetime import datetime, timezone

from radar import airbnb, alerts, brief, events, fares, feeds, flight_deals, setting, stays, weather, weekend
from radar.common import ROOT, SITE_DATA, load_config, load_env, load_json, save_json

OUT = SITE_DATA / "radar.json"


def main():
    config, env = load_config(), load_env()
    previous = load_json(OUT, {})
    radar = {"sources": {}}

    def step(name, fn, fallback):
        started = time.time()
        try:
            value, note = fn()
            radar["sources"][name] = {"state": "ok", "note": note}
        except Exception as err:
            value = previous.get(name, fallback)
            radar["sources"][name] = {"state": "error", "note": str(err)[:300]}
        radar["sources"][name]["seconds"] = round(time.time() - started, 1)
        print(f"{name}: {radar['sources'][name]}", flush=True)
        return value

    def do_deals():
        items = flight_deals.fetch(config)
        return items, f"{len(items)} deals"

    def do_feeds():
        items, errors = feeds.fetch(config)
        note = f"{len(items)} posts"
        if errors:
            note += "; failed: " + "; ".join(errors)[:200]
        return items, note

    def do_stays():
        items, failed = stays.fetch(config, previous.get("stays", []))
        note = f"{len(items)} lookouts and cabins"
        if failed:
            note += f"; {failed} not refreshed (rate limit), last good data shown"
        return items, note

    def do_weekend():
        return weekend.fetch(config)

    radar["weekend"] = step("weekend", do_weekend, {})

    def do_events():
        return events.fetch(config)

    radar["events"] = step("events", do_events, {})
    radar["flight_deals"] = step("flight_deals", do_deals, [])
    radar["inspiration"] = step("inspiration", do_feeds, [])
    if "--skip-stays" in sys.argv:
        radar["stays"] = previous.get("stays", [])
        radar["sources"]["stays"] = {"state": "cached", "note": "skipped"}
    else:
        radar["stays"] = step("stays", do_stays, [])

    started = time.time()
    radar["fares"], status = fares.fetch(
        config, env, previous.get("fares"), force="--force-fares" in sys.argv
    )
    status["seconds"] = round(time.time() - started, 1)
    radar["sources"]["fares"] = status
    print(f"fares: {status}", flush=True)

    # Hand-picked stays, and Airbnb stays from the weekly search.
    radar["seed_stays"] = load_json(ROOT / "stays_seed.json", [])
    started = time.time()
    try:
        radar["airbnb"], status = airbnb.fetch(
            config, env, radar["seed_stays"], force="--force-airbnb" in sys.argv
        )
    except Exception as err:
        radar["airbnb"], status = previous.get("airbnb", {"listings": []}), {"state": "error", "note": str(err)[:300]}
    status["seconds"] = round(time.time() - started, 1)
    radar["sources"]["airbnb"] = status
    print(f"airbnb: {status}", flush=True)

    started = time.time()
    try:
        radar["sources"]["weather"] = {"state": "ok", "note": weather.annotate(radar, config)}
    except Exception as err:
        radar["sources"]["weather"] = {"state": "error", "note": str(err)[:300]}
    radar["sources"]["weather"]["seconds"] = round(time.time() - started, 1)
    print(f"weather: {radar['sources']['weather']}", flush=True)

    # Setting groups for the stays that writers name, and the weekend text.
    try:
        places = setting.load_places()
        for seed in radar["seed_stays"]:
            seed["settings"] = setting.seed_settings(seed, places)
        radar["brief"] = brief.build(radar, config)
    except Exception as err:
        radar["brief"] = {"greeting": config["brief"]["greeting"], "headline": "", "text": [], "picks": []}
        print(f"brief: failed {err}", flush=True)

    try:
        radar["alerts"], note = alerts.run(radar, config, env)
        radar["sources"]["alerts"] = {"state": "ok", "note": note}
    except Exception as err:
        radar["alerts"] = previous.get("alerts", [])
        radar["sources"]["alerts"] = {"state": "error", "note": str(err)[:300]}
    print(f"alerts: {radar['sources']['alerts']}", flush=True)

    radar["generated_at"] = datetime.now(timezone.utc).isoformat()
    radar["home"] = config["home"]["name"]
    save_json(OUT, radar)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
