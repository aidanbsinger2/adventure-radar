"""Alerts: the few items that are rare enough to tell a person about.

Rules (thresholds in config.json under "alerts"):
- lookout:  a weekend night opened at a lookout or cabin with a good rating.
- fare:     a home-city fare that is a new low for that route and trip pattern,
            and far below the usual fare.
- anywhere: a fare from SFO that is very far below the usual fare.
- stay:     an Airbnb stay that passes the bar and costs much less for the
            next weekend.
- event:    a show by an artist on the taste list (new announcement, or on
            the electronic music list).

Each alert has a key. A key alerts one time only. The first run records the
current keys without a notification, so the start does not send a burst.
When NTFY_TOPIC is set, each new alert also goes to the ntfy.sh topic as a
phone notification.
"""
import urllib.request
from datetime import date, datetime, timedelta, timezone

from .common import DATA, UA, load_json, save_json

STATE_FILE = DATA / "alerts_state.json"
HISTORY_FILE = DATA / "fare_history.json"
KIND_LABEL = {"weekend": "weekend", "week": "one week"}


def _day(stamp):
    return datetime.fromisoformat(stamp).strftime("%a %b %-d")


def _candidates(radar, cfg):
    out = []
    for s in radar.get("stays") or []:
        if s.get("new_open") and s.get("ratings", 0) >= 5 and s.get("rating", 0) >= cfg["lookout_min_rating"]:
            nights = ", ".join(_day(d) for d in s["new_open"][:3])
            out.append(
                {
                    "key": f"open:{s['id']}:{s['new_open'][0]}",
                    "kind": "lookout",
                    "title": f"Just opened: {s['name']}",
                    "detail": f"{nights} · {s['kind']} · about {s['drive_hours']} h drive",
                    "link": s["link"],
                }
            )

    fares = radar.get("fares") or {}
    history = load_json(HISTORY_FILE, {})
    for route in fares.get("routes") or []:
        for kind, trip in (route.get("trips") or {}).items():
            best = trip["options"][0]
            below = 1 - best["price"] / trip["usual_price"]
            earlier = [row["min"] for row in history.get(f"{route['route']}|{kind}", [])[:-1]]
            new_low = not earlier or best["price"] < min(earlier)
            if below >= cfg["fare_below_usual"] and new_low:
                out.append(
                    {
                        "key": f"fare:{route['route']}:{kind}:{best['price'] // 10}",
                        "kind": "fare",
                        "title": f"New low: SFO to {route['route']} ${best['price']}",
                        "detail": f"{_day(best['outbound'])} to {_day(best['return'])} · {KIND_LABEL.get(kind, kind)} · {round(100 * below)}% below the usual ${trip['usual_price']}",
                        "link": best["link"],
                        "price": best["price"],
                    }
                )
    for d in fares.get("anywhere") or []:
        if (d.get("discount_pct") or 0) >= cfg["anywhere_min_discount_pct"] and (d.get("usual_price") or 0) >= cfg["anywhere_min_usual_price"]:
            out.append(
                {
                    "key": f"any:{d['destination']}:{d['trip']}:{d['outbound']}",
                    "kind": "anywhere",
                    "title": f"{d['discount_pct']}% off: SFO to {d['destination']} ${d['price']}",
                    "detail": f"{_day(d['outbound'])} to {_day(d['return'])} · {KIND_LABEL.get(d['trip'], d['trip'])} · usually ${d['usual_price']}",
                    "link": d["link"],
                    "price": d["price"],
                }
            )

    if cfg.get("event_alerts"):
        for e in (radar.get("events") or {}).get("announced") or []:
            if e.get("match") == "artist":
                sale = f" · on sale {_day(e['onsale'])}" if e.get("onsale") else ""
                out.append(
                    {
                        "key": f"ev:{e['id']}",
                        "kind": "event",
                        "title": f"Just announced: {e['title']} at {e['venue']}",
                        "detail": f"{_day(e['start'])}{sale}" + (f" · {e['sale_note']}" if e.get("sale_note") else ""),
                        "link": e["link"],
                    }
                )
        events = radar.get("events") or {}
        for e in (events.get("electronic") or []) + (events.get("venues") or []):
            if e.get("match") == "artist" and e.get("link"):
                out.append(
                    {
                        "key": f"ev:{e['id']}",
                        "kind": "event",
                        "title": f"{e['title']} at {e['venue']}",
                        "detail": f"{_day(e['start'])} · {e.get('price') or 'price not listed'}",
                        "link": e["link"],
                    }
                )

    for x in (radar.get("airbnb") or {}).get("listings") or []:
        for group in (x.get("by_group") or {}).values():
            lm = group.get("last_minute") or {}
            if (lm.get("discount_pct") or 0) >= cfg["stay_last_minute_pct"]:
                out.append(
                    {
                        "key": f"lm:{x['id']}:{lm['check_in']}",
                        "kind": "stay",
                        "title": f"Last-minute: {x['name']} ${lm['nightly']} per night",
                        "detail": f"{x['area']} · {_day(lm['check_in'])} · {lm['discount_pct']}% less than a weekend 5 weeks ahead · rating {x['rating']} ({x['reviews']})",
                        "link": x["link"],
                        "price": lm["nightly"],
                    }
                )
    return out


def _notify(topic, alert):
    """Send one phone notification through ntfy.sh. Header values must be ASCII."""
    title = alert["title"].encode("ascii", "ignore").decode()
    req = urllib.request.Request(
        f"https://ntfy.sh/{topic}",
        data=alert["detail"].encode("utf-8"),
        headers={"Title": title, "Click": alert["link"], "Tags": "compass", "User-Agent": UA},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        resp.read()


def run(radar, config, env):
    """Return (recent alerts for the page, note)."""
    cfg = config["alerts"]
    state = load_json(STATE_FILE, None)
    first_run = state is None
    state = state or {"seen": {}, "recent": []}
    today = date.today().isoformat()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    fresh = [a for a in _candidates(radar, cfg) if a["key"] not in state["seen"]]
    for a in fresh:
        state["seen"][a["key"]] = today
    sent = failed = 0
    if not first_run:
        topic = env.get("NTFY_TOPIC", "").strip()
        for a in fresh[: cfg["max_per_run"]]:
            a["at"] = now
            state["recent"].insert(0, a)
            if topic:
                try:
                    _notify(topic, a)
                    sent += 1
                except Exception:
                    failed += 1

    # Keep keys for 60 days and page items for the configured number of days.
    old = (date.today() - timedelta(days=60)).isoformat()
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= old}
    keep = (datetime.now(timezone.utc) - timedelta(days=cfg["show_days"])).isoformat()
    state["recent"] = [a for a in state["recent"] if a.get("at", "") >= keep][:40]
    save_json(STATE_FILE, state)

    if first_run:
        note = f"first run: {len(fresh)} current items recorded, no notification"
    else:
        note = f"{min(len(fresh), cfg['max_per_run'])} new"
        if sent or failed:
            note += f"; {sent} phone notifications sent" + (f", {failed} failed" if failed else "")
        elif fresh and not env.get("NTFY_TOPIC"):
            note += "; phone notifications are off (no NTFY_TOPIC)"
    return state["recent"], note
