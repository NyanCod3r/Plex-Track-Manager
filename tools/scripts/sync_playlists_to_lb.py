#!/usr/bin/env python3
"""
sync_playlists_to_lb.py - Make your ListenBrainz playlists match your Plex playlists.

The app's cycle treats ListenBrainz as the source of truth and only ever ADDS
to it. This script is the rectifier for the other direction: Plex is the
source of truth. For every Plex playlist (smart playlists included, plus the
optional PLEX_PLAYLISTS_JSON file):

  - no ListenBrainz playlist of that name  -> create it and push every track
  - it exists                              -> add the tracks it lacks and remove
                                              the tracks that are not in Plex

"Discover Weekly" and "Release Radar" are never touched. Tracks are compared by
MusicBrainz recording id: the id in each file's musicbrainz_trackid tag when
the files are reachable (MUSIC_PATH, with PLEX_MUSIC_PATH mapping Plex's paths
to local ones), else a MusicBrainz lookup by name that only accepts an exact
title and artist match.

Usage:
    python3 sync_playlists_to_lb.py --dry-run        # show what would change
    python3 sync_playlists_to_lb.py                  # add and remove
    python3 sync_playlists_to_lb.py --no-remove      # add only, like the app
    python3 sync_playlists_to_lb.py --playlist Metal --playlist Doom
    python3 sync_playlists_to_lb.py --verbose

Environment variables (same as the app):
    PLEX_URL, PLEX_TOKEN                      - required
    LISTENBRAINZ_TOKEN, LISTENBRAINZ_USERNAME - required
    MUSIC_PATH            - where the music files are, to read their MusicBrainz ids
    PLEX_MUSIC_PATH       - the same folder as Plex sees it, when the two differ
    PLEX_PLAYLISTS_JSON   - optional extra playlists file (default: <repo>/src/plex_playlists.json)
    MB_CACHE_FILE         - MusicBrainz ID cache; reuse the app's /data file to skip lookups
    UNMATCHED_TRACKS_JSON - where tracks with no MusicBrainz match are written (optional)

A Plex track whose title or file name says it is a concert recording ("Orion
(Turin, Italy - February 10, 2018)", "One - Live at Wembley") is put on
ListenBrainz as the studio recording of that song, found afresh on MusicBrainz
(an older cached concert id is replaced), and its local file is then deleted
so the app downloads the studio track on its next cycle. The file is deleted
through Plex (like the app's 1-star cleanup), so this works from any machine
that reaches the Plex server; reading the ids still needs the files. When no
studio recording is found the track is left alone. --keep-live keeps the files.
"""

import argparse
import logging
import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

from plexapi.server import PlexServer  # noqa: E402

from listenbrainz_utils import sync_playlists_to_lb  # noqa: E402
from plex_utils import scan_plex_folders  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Make ListenBrainz playlists match Plex playlists.")
    parser.add_argument("--dry-run", action="store_true", help="Only report what would be added or removed.")
    parser.add_argument("--no-remove", action="store_true",
                        help="Add missing tracks only, never remove (what the app's cycle does).")
    parser.add_argument("--playlist", action="append", metavar="NAME",
                        help="Only this playlist (repeatable). Default: all except Discover Weekly / Release Radar.")
    parser.add_argument("--keep-live", action="store_true",
                        help="Do not delete local live recordings after their studio recording has been put on "
                             "ListenBrainz (by default they are deleted so the app downloads the studio track).")
    parser.add_argument("--verbose", action="store_true", help="Debug logging (per-track detail).")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")

    plex_url = os.environ.get("PLEX_URL", "")
    plex_token = os.environ.get("PLEX_TOKEN", "")
    lb_token = os.environ.get("LISTENBRAINZ_TOKEN", "")
    lb_username = os.environ.get("LISTENBRAINZ_USERNAME", "")
    missing = [n for n, v in (("PLEX_URL", plex_url), ("PLEX_TOKEN", plex_token),
                              ("LISTENBRAINZ_TOKEN", lb_token), ("LISTENBRAINZ_USERNAME", lb_username)) if not v]
    if missing:
        parser.error("set " + ", ".join(missing))

    plex_json = os.environ.get("PLEX_PLAYLISTS_JSON") or os.path.join(REPO_ROOT, "src", "plex_playlists.json")
    mb_cache = os.environ.get("MB_CACHE_FILE", "")
    unmatched = os.environ.get("UNMATCHED_TRACKS_JSON", "")
    music_path = os.environ.get("MUSIC_PATH", "")
    plex_music_path = os.environ.get("PLEX_MUSIC_PATH", "")
    if not music_path:
        logging.warning("MUSIC_PATH not set: MusicBrainz ids are looked up by name instead of read from the files")
    elif not os.path.isdir(music_path):
        logging.warning(f"MUSIC_PATH '{music_path}' is not a folder on this machine: no file tag can be read, ids are "
                        "looked up by name and nothing is removed from ListenBrainz. Mount the music share here and "
                        "point MUSIC_PATH at the mount (PLEX_MUSIC_PATH stays the path Plex sees, e.g. /music).")

    plex = PlexServer(plex_url, plex_token, timeout=30)
    summary = sync_playlists_to_lb(
        plex, plex_json, lb_token, lb_username, mb_cache, unmatched,
        remove_extra=not args.no_remove, dry_run=args.dry_run,
        music_path=music_path, plex_music_path=plex_music_path,
        only=set(args.playlist) if args.playlist else None,
        delete_live=not args.keep_live,
    )
    prefix = "would: " if args.dry_run else ""
    print(f"{prefix}created {summary['created']}, updated {summary['updated']}, unchanged {summary['skipped']}, "
          f"tracks added {summary['added']}, removed {summary['removed']}, errors {summary['errors']}"
          + (f", {summary['live_replaced']} live recording(s) replaced by the studio track" if summary.get("live_replaced") else "")
          + (f", {summary['live_deleted']} live file(s) deleted" if summary.get("live_deleted") else "")
          + (f", {summary['unreachable']} skipped (MusicBrainz unreachable)" if summary.get("unreachable") else ""))
    if summary.get("scan_folders") and not args.dry_run:
        scan_plex_folders(plex, summary["scan_folders"], music_path)  # only files deleted from disk need a scan
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
