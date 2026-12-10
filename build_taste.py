#!/usr/bin/env python3
"""Build the two private artist lists from the Spotify detail file.

Input:  taste_playlists.json (from spotify_taste.py) and taste_rules.json.
Output: taste_artists.txt (core artists: phone alerts) and
        taste_playlist_artists.txt (more artists: shown on the page only).

Rules:
- A rap playlist is a playlist whose name matches a rap pattern in the rules.
- An artist is left out when half or more of the artist's songs are in rap
  playlists and less than a fifth are in the alternative playlists.
- Core: enough songs in the main playlist, or enough songs in the alternative
  playlists, or a top or followed artist that is not left out.
"""
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    data = json.loads((HERE / "taste_playlists.json").read_text(encoding="utf-8"))
    rules = json.loads((HERE / "taste_rules.json").read_text(encoding="utf-8"))
    lists = data["playlists"]
    is_rap = lambda name: name in rules["rap_exact"] or any(p in name.lower() for p in rules["rap_patterns"])
    total, alt, rap, umbrella = Counter(), Counter(), Counter(), Counter()
    for name, artists in lists.items():
        for artist, n in artists.items():
            total[artist] += n
            if name in rules["alt_family"]:
                alt[artist] += n
            elif is_rap(name):
                rap[artist] += n
            if name in rules["umbrella"]:
                umbrella[artist] += n
    out = {a for a in total if rap[a] and rap[a] / total[a] >= 0.5 and alt[a] / total[a] < 0.2}
    top = [a for a in data["top_and_followed"] if a not in out]
    core = list(dict.fromkeys(
        [a for a, n in umbrella.most_common() if n >= rules["umbrella_min_songs"]]
        + [a for a, n in alt.most_common() if n >= rules["alt_min_songs"]]
        + top
    ))
    core_set = set(core)
    more = [a for a, _ in total.most_common() if a not in core_set and a not in out]
    (HERE / "taste_artists.txt").write_text("\n".join(core) + "\n", encoding="utf-8")
    (HERE / "taste_playlist_artists.txt").write_text("\n".join(more) + "\n", encoding="utf-8")
    print(f"rap playlists: {sum(1 for n in lists if is_rap(n))}; artists left out as rap: {len(out)}")
    print(f"core artists: {len(core)}; more playlist artists: {len(more)}")
    return core, more, out


if __name__ == "__main__":
    main()
