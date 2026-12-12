#!/usr/bin/env python3
"""
plex_rate_playlist.py - Give every track in a Plex playlist the same star rating.

Plex stores ratings on a 0-10 scale (10 = 5 stars). The app then acts on the
rating during its next cycle, so there is no need to touch ListenBrainz or
Last.fm here:
  - 4 or 5 stars -> loved on ListenBrainz (or Last.fm) by the listening sync
  - 1 star       -> deleted from Plex, disk and all ListenBrainz playlists

Usage:
    python3 plex_rate_playlist.py --playlist "My Playlist" --stars 5
    python3 plex_rate_playlist.py --playlist "Covers I Hate" --stars 1 --dry-run

Environment variables (or --url / --token):
    PLEX_URL    - Plex server URL, e.g. http://localhost:32400
    PLEX_TOKEN  - Plex authentication token
"""

import argparse
import os
import sys

from plexapi.server import PlexServer

STAR_TO_RATING = {1: 2.0, 2: 4.0, 3: 6.0, 4: 8.0, 5: 10.0}


def main():
    parser = argparse.ArgumentParser(description="Rate all tracks in a Plex playlist.")
    parser.add_argument("--playlist", required=True, help="Exact playlist name in Plex.")
    parser.add_argument("--stars", type=int, choices=sorted(STAR_TO_RATING), default=5,
                        help="Star rating to apply (1-5). Default: 5.")
    parser.add_argument("--url", default=os.environ.get("PLEX_URL"), help="Plex server URL (default: $PLEX_URL).")
    parser.add_argument("--token", default=os.environ.get("PLEX_TOKEN"), help="Plex auth token (default: $PLEX_TOKEN).")
    parser.add_argument("--dry-run", action="store_true", help="Print what would be rated without changing anything.")
    args = parser.parse_args()

    if not args.url or not args.token:
        parser.error("PLEX_URL and PLEX_TOKEN must be set (env vars or --url/--token)")

    plex = PlexServer(args.url, args.token, timeout=30)
    rating = STAR_TO_RATING[args.stars]

    try:
        playlist = plex.playlist(args.playlist)
    except Exception:
        print(f"Error: playlist '{args.playlist}' not found. Available playlists:", file=sys.stderr)
        for p in plex.playlists():
            print(f"  - {p.title}", file=sys.stderr)
        return 1

    tracks = [item for item in playlist.items() if getattr(item, "type", None) == "track"]
    if not tracks:
        print(f"No tracks found in playlist '{args.playlist}'.")
        return 0

    prefix = "[DRY RUN] " if args.dry_run else ""
    print(f"{prefix}Rating {len(tracks)} track(s) in '{args.playlist}' -> {args.stars} star(s)")
    rated = 0
    for track in tracks:
        artist = getattr(track, "originalTitle", None) or getattr(track, "grandparentTitle", None) or "Unknown Artist"
        print(f"  {artist} - {track.title}")
        if not args.dry_run:
            track.rate(rating)
            rated += 1

    print(f"\n{prefix}Done: {len(tracks) if args.dry_run else rated} track(s) rated.")
    if args.stars == 1 and not args.dry_run:
        print("These tracks will be deleted from Plex, disk and ListenBrainz playlists on the app's next cycle.")
    elif args.stars >= 4 and not args.dry_run:
        print("These tracks will be loved on ListenBrainz/Last.fm on the app's next cycle.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
