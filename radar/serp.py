"""SerpApi access with one shared monthly budget.

Fares and stays use the same free SerpApi plan (250 searches each month).
Each kind has its own cap in config.json, and the total has a hard cap.
Every search is counted before it is sent, also when the search fails.
"""
import urllib.parse
from datetime import datetime, timezone

from .common import DATA, get_json, load_json, save_json

API = "https://serpapi.com/search.json?"
ACCOUNT = "https://serpapi.com/account.json?"
BUDGET_FILE = DATA / "serp_budget.json"


def _load():
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    budget = load_json(BUDGET_FILE, None)
    if budget is None:  # first use: take the count from the old fare state
        old = load_json(DATA / "fares_state.json", {})
        budget = {"month": old.get("month", month), "fares": old.get("month_calls", 0), "stays": 0}
    if budget.get("month") != month:
        budget = {"month": month, "fares": 0, "stays": 0}
    return budget


def used():
    """Searches sent in this calendar month, by kind, plus the total."""
    budget = _load()
    return {**budget, "total": budget.get("fares", 0) + budget.get("stays", 0)}


def account_left(key):
    """Searches left on the SerpApi plan. The account call is free."""
    try:
        acct = get_json(ACCOUNT + urllib.parse.urlencode({"api_key": key}), retries=0)
        return int(acct["plan_searches_left"])
    except Exception:
        return None


def check(kind, needed, config, key):
    """Return (ok, note). ok is False when `needed` searches do not fit the budget."""
    cfg = config["serpapi"]
    now = used()
    left = account_left(key)
    if now.get(kind, 0) + needed > cfg["caps"][kind]:
        return False, f"SerpApi {kind} budget reached: {now.get(kind, 0)} of {cfg['caps'][kind]} this month. No search sent."
    if now["total"] + needed > cfg["monthly_cap"]:
        return False, f"SerpApi monthly budget reached: {now['total']} of {cfg['monthly_cap']}. No search sent."
    if left is not None and left < needed + cfg["reserve"]:
        return False, f"SerpApi plan has {left} searches left. No search sent."
    return True, ""


def call(key, kind, **params):
    """Send one search. The search is counted first, so failed searches count too."""
    budget = _load()
    budget[kind] = budget.get(kind, 0) + 1
    save_json(BUDGET_FILE, budget)
    params["api_key"] = key
    data = get_json(API + urllib.parse.urlencode(params), timeout=90, retries=0)
    if data.get("error"):
        raise RuntimeError(data["error"])
    return data
