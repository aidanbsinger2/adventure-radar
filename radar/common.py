"""Shared helpers. Standard library only."""
import gzip
import json
import math
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SITE_DATA = ROOT / "site" / "data"

UA_APP = "adventure-radar/1.0 (hobby project)"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def http_get(url, timeout=30, retries=2, pause=1.5, ua=None):
    """GET a URL and return the body as bytes."""
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": ua or UA,
                    "Accept": "*/*",
                    "Accept-Encoding": "gzip",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            last = err
            if isinstance(err, urllib.error.HTTPError) and err.code in (400, 401, 403, 404, 429):
                break
            time.sleep(pause * (attempt + 1))
    raise RuntimeError(f"GET failed: {url.split('?')[0]} ({last})")


def get_json(url, **kw):
    return json.loads(http_get(url, **kw).decode("utf-8", errors="replace"))


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def miles_between(lat1, lon1, lat2, lon2):
    """Straight-line distance in miles."""
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def load_env():
    """Read KEY=VALUE lines from .env into a dict (process env wins)."""
    env = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip('"').strip("'")
    # The process environment wins. The scheduled GitHub job has no .env file
    # and gets the key from a repository secret.
    for key in set(env) | {"SERPAPI_KEY", "NTFY_TOPIC"}:
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def load_config():
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
