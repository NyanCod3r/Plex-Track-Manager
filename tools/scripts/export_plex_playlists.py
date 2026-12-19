#!/usr/bin/env python3
"""
export_plex_playlists.py - Export Plex audio playlists to plex_playlists.json

Environment variables:
    PLEX_URL    - Plex server URL
    PLEX_TOKEN  - Plex auth token

Usage:
    python3 export_plex_playlists.py [output_path]
    Default output: <repo>/src/plex_playlists.json (what PLEX_PLAYLISTS_JSON points at)
"""

import argparse
import json
import os

from plexapi.server import PlexServer

DEFAULT_OUTPUT = os.path.join(os.path.dirname(__file__), "..", "..", "src", "plex_playlists.json")



def _plex_track_artist(track):
    """Same as listenbrainz_utils._plex_track_artist: originalTitle (the track artist on a compilation),
    else grandparentTitle, reading only what Plex sent so plexapi does not reload every item."""
    loaded = getattr(track, "__dict__", None) or {}
    for attr in ("originalTitle", "grandparentTitle"):
        value = loaded[attr] if attr in loaded else getattr(track, attr, None)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def main():
    parser = argparse.ArgumentParser(description="Export Plex audio playlists to plex_playlists.json.")
    parser.add_argument("output", nargs="?", default=DEFAULT_OUTPUT,
                        help="Where to write the JSON (default: <repo>/src/plex_playlists.json).")
    args = parser.parse_args()

    plex_url = os.environ.get("PLEX_URL", "")
    plex_token = os.environ.get("PLEX_TOKEN", "")
    if not plex_url or not plex_token:
        parser.error("PLEX_URL and PLEX_TOKEN must be set")

    output_path = os.path.realpath(args.output)

    print(f"Connecting to Plex at {plex_url}...")
    plex = PlexServer(plex_url, plex_token, timeout=30)

    playlists = []
    for pl in plex.playlists():
        try:
            items = pl.items()
        except Exception:
            continue
        # The track artist, as the playlist sync reads it (listenbrainz_utils._plex_track_artist):
        # on a compilation the album artist is "Various Artists".
        tracks = [
            {"title": t.title, "artist": _plex_track_artist(t) or "Unknown Artist"}
            for t in items
            if getattr(t, "type", None) == "track"
        ]
        if tracks:
            playlists.append({"title": pl.title, "items": tracks})

    print(f"Found {len(playlists)} audio playlists.")
    with open(output_path, "w", encoding="utf-8") as fh:
        json.dump(playlists, fh, indent=2, ensure_ascii=False)
    print(f"Saved to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
