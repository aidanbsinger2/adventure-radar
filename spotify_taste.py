#!/usr/bin/env python3
"""Read your Spotify top artists and followed artists into taste_artists.txt.

Usage:  python3 spotify_taste.py <spotify client id>

One-time setup in the Spotify developer dashboard (developer.spotify.com):
create an app, select "Web API", and add this redirect URI exactly:
    http://127.0.0.1:8888/callback

The script opens the Spotify approval page in the browser. Spotify sends the
browser back to this computer, and the script reads the artist names. The
script uses the PKCE sign-in method: no client secret and no password. The
access token stays in memory and is not saved.

A second person can run the script with a second Spotify account. The new
names are added to the names that are already in the file.
"""
import base64
import hashlib
import http.server
import json
import secrets
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

REDIRECT = "http://127.0.0.1:8888/callback"
SCOPES = "user-top-read user-follow-read"
OUT = Path(__file__).resolve().parent / "taste_artists.txt"


def _post(url, fields):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(), method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def authorize(client_id):
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(16)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if self.path.startswith("/callback") and query.get("state", [""])[0] == state:
                result["code"] = query.get("code", [None])[0]
                result["error"] = query.get("error", [None])[0]
                text = "Done. Go back to the terminal." if result["code"] else "Spotify did not approve the request."
            else:
                text = "Not the expected request."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(text.encode())

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 8888), Handler)
    server.timeout = 20
    deadline = time.time() + 300  # wait 5 minutes for the approval
    url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
            "scope": SCOPES,
            "state": state,
        }
    )
    print("Opening the Spotify approval page in the browser.")
    print("If no page opens, copy this address into the browser:\n" + url + "\n")
    webbrowser.open(url)
    while "code" not in result and time.time() < deadline:
        server.handle_request()
    server.server_close()
    if not result.get("code"):
        sys.exit("No approval received: " + str(result.get("error") or "timeout"))
    token = _post(
        "https://accounts.spotify.com/api/token",
        {
            "grant_type": "authorization_code",
            "code": result["code"],
            "redirect_uri": REDIRECT,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )
    return token["access_token"]


def artists(token):
    names = []
    for span in ("short_term", "medium_term", "long_term"):
        data = _get(f"https://api.spotify.com/v1/me/top/artists?limit=50&time_range={span}", token)
        names += [a["name"] for a in data.get("items", [])]
    url = "https://api.spotify.com/v1/me/following?type=artist&limit=50"
    while url:
        page = _get(url, token).get("artists", {})
        names += [a["name"] for a in page.get("items", [])]
        url = page.get("next")
    return names


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    found = artists(authorize(sys.argv[1].strip()))
    old = OUT.read_text(encoding="utf-8").splitlines() if OUT.exists() else []
    merged, seen = [], set()
    for name in old + found:
        name = name.strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            merged.append(name)
    OUT.write_text("\n".join(merged) + "\n", encoding="utf-8")
    print(f"Read {len(set(found))} artists from Spotify. {OUT.name} now has {len(merged)} artists.")
    print("First names: " + ", ".join(merged[:12]))


if __name__ == "__main__":
    main()
