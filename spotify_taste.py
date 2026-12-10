#!/usr/bin/env python3
"""Read your Spotify taste into taste_artists.txt, taste_playlist_artists.txt,
and taste_genres.txt.

Usage:  python3 spotify_taste.py <spotify client id> [--reset]

Sources in the Spotify account:
- top artists (last month, last 6 months, all time) and followed artists,
- playlists and Liked Songs: each artist with a song in a playlist,
- the genres that Spotify gives for the top and followed artists.

Core artists (phone alerts): top artists, followed artists, and artists with
many songs in the playlists. All other playlist artists show on the page only.

One-time setup in the Spotify developer dashboard (developer.spotify.com):
create an app, select "Web API", and add this redirect URI exactly:
    http://127.0.0.1:8888/callback

The script opens the Spotify approval page in the browser. Spotify sends the
browser back to this computer, and the script reads the names. The script
uses the PKCE sign-in method: no client secret and no password. The access
token stays in memory and is not saved.

A second person can run the script with a second Spotify account. The new
names are added to the names that are already in the files.
"""
import base64
import hashlib
import http.server
import json
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import Counter
from pathlib import Path

REDIRECT = "http://127.0.0.1:8888/callback"
SCOPES = "user-top-read user-follow-read user-library-read playlist-read-private"
HERE = Path(__file__).resolve().parent
MAX_LIKED = 4000  # liked songs to read
MAX_PLAYLISTS = 100
BY_PLAYLIST = {}  # playlist name -> songs per artist
CORE_MIN_SONGS = 8  # songs in the playlists that make an artist a core artist
API = "https://api.spotify.com/v1"


def _post(url, fields):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(), method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _get(url, token):
    for _ in range(4):
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            if err.code != 429:
                raise
            time.sleep(min(int(err.headers.get("Retry-After", "2")) + 1, 30))
    raise RuntimeError("Spotify limits the request rate. Try again later.")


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


def top_and_followed(token):
    names, genres = [], Counter()
    for span in ("short_term", "medium_term", "long_term"):
        for a in _get(f"{API}/me/top/artists?limit=50&time_range={span}", token).get("items", []):
            names.append(a["name"])
            genres.update(a.get("genres") or [])
    url = f"{API}/me/following?type=artist&limit=50"
    while url:
        page = _get(url, token).get("artists", {})
        for a in page.get("items", []):
            names.append(a["name"])
            genres.update(a.get("genres") or [])
        url = page.get("next")
    return names, genres


def liked_songs(token):
    count, read = Counter(), 0
    url = f"{API}/me/tracks?limit=50"
    while url and read < MAX_LIKED:
        page = _get(url, token)
        for item in page.get("items", []):
            read += 1
            for a in (item.get("track") or {}).get("artists") or []:
                if a.get("name"):
                    count[a["name"]] += 1
        url = page.get("next")
    return count, read


def playlists(token):
    """Artists of all songs in the playlists of the account.

    Spotify changed this request in February 2026: the address is now
    /playlists/{id}/items, and each entry has the song under "item". Spotify
    refuses some playlists (for example its own editorial playlists). The
    script skips a refused playlist and continues.
    """
    count, read, refused = Counter(), 0, 0
    BY_PLAYLIST.clear()
    url = f"{API}/me/playlists?limit=50"
    while url and read + refused < MAX_PLAYLISTS:
        page = _get(url, token)
        for pl in page.get("items", []):
            if not pl or not pl.get("id") or read + refused >= MAX_PLAYLISTS:
                continue
            items = f"{API}/playlists/{pl['id']}/items?limit=100"
            pages = 0
            try:
                while items and pages < 10:
                    data = _get(items, token)
                    pages += 1
                    for entry in data.get("items", []):
                        song = entry.get("item") or entry.get("track") or {}
                        for a in song.get("artists") or []:
                            if a.get("name"):
                                count[a["name"]] += 1
                                BY_PLAYLIST.setdefault(pl.get("name") or pl["id"], Counter())[a["name"]] += 1
                    items = data.get("next")
                read += 1
            except urllib.error.HTTPError:
                refused += 1
        url = page.get("next")
    return count, read, refused


def merge(path, new):
    old = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    merged, seen = [], set()
    for name in old + new:
        name = name.strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            merged.append(name)
    path.write_text("\n".join(merged) + "\n", encoding="utf-8")
    return merged


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    if "--reset" in sys.argv:  # start the lists again, for example after a rule change
        for name in ("taste_artists.txt", "taste_playlist_artists.txt"):
            (HERE / name).unlink(missing_ok=True)
    token = authorize(args[0].strip())
    names, genres = top_and_followed(token)
    print(f"Top and followed artists: {len(set(names))}")

    songs = Counter()  # songs per artist in the playlists and in Liked Songs
    try:
        lists, read, refused = playlists(token)
        songs.update(lists)
        print(f"Playlists: read {read} playlists, Spotify refused {refused}, {len(lists)} artists")
    except Exception as err:
        print(f"Playlists: not read ({err})")
    try:
        liked, read = liked_songs(token)
        songs.update(liked)  # Liked Songs counts as one more playlist
        print(f"Liked Songs: read {read} songs")
    except Exception as err:
        print(f"Liked Songs: not read ({err})")
    # Private detail file: the taste rules in radar/taste.py read this file.
    detail = {"top_and_followed": list(dict.fromkeys(names)), "playlists": {k: dict(v) for k, v in BY_PLAYLIST.items()}}
    (HERE / "taste_playlists.json").write_text(json.dumps(detail, ensure_ascii=False), encoding="utf-8")
    print("\nPlaylists (songs counted by artist credit):")
    for name, c in sorted(BY_PLAYLIST.items(), key=lambda kv: -sum(kv[1].values())):
        print(f"  {sum(c.values()):5} credits, {len(c):4} artists: {name}")
    for n in (3, 5, 8, 12, 20):
        print(f"  artists with {n} or more songs: {sum(1 for c in songs.values() if c >= n)}")

    # Core artists give phone alerts: top, followed, and many songs in the playlists.
    heavy = [a for a, c in songs.most_common() if c >= CORE_MIN_SONGS]
    core = merge(HERE / "taste_artists.txt", names + heavy)
    core_set = {c.lower() for c in core}
    rest = [a for a, _ in songs.most_common() if a.lower() not in core_set]
    more = merge(HERE / "taste_playlist_artists.txt", rest)
    print(f"\ntaste_artists.txt: {len(core)} core artists (top, followed, or {CORE_MIN_SONGS}+ songs). These give phone alerts.")
    print(f"taste_playlist_artists.txt: {len(more)} more playlist artists. These show on the page only.")
    top_genres = [g for g, _ in genres.most_common(30)]
    if top_genres:
        all_genres = merge(HERE / "taste_genres.txt", top_genres)
        print(f"taste_genres.txt now has {len(all_genres)} genres. Most frequent: " + ", ".join(top_genres[:10]))


if __name__ == "__main__":
    main()
