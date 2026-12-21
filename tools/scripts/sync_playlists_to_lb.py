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
    python3 sync_playlists_to_lb.py --no-lookups     # only the ids in the files
    python3 sync_playlists_to_lb.py --playlist Metal --playlist Doom
    python3 sync_playlists_to_lb.py --verbose

Environment variables (same as the app):
    PLEX_URL, PLEX_TOKEN                      - required
    LISTENBRAINZ_TOKEN, LISTENBRAINZ_USERNAME - required
    MUSIC_PATH            - where the music files are, to read their MusicBrainz ids
    PLEX_MUSIC_PATH       - the same folder as Plex sees it, when the two differ
    PLEX_PLAYLISTS_JSON   - optional extra playlists file; unused unless set (Plex is the source of truth)
    MB_CACHE_FILE         - MusicBrainz ID cache; reuse the app's /data file to skip lookups
    UNMATCHED_TRACKS_JSON - where tracks with no MusicBrainz match are written (optional)
    PLEX_TAG_CACHE        - where ids read through Plex are remembered
                            (default ~/.cache/plex-track-manager/plex_tags.json)

Without the music mounted here, each file's id tag is read through the Plex
server: the first 64 KB of the file, one small request per track, once.
Plex serves an MP3 without its ID3 tag, so an MP3's id is only read on disk.
A playlist with a file that cannot be read gets nothing removed from
ListenBrainz; the other playlists are still rectified. Playlists named in
LB_EXCLUDE_PLAYLISTS are not read at all.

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

import listenbrainz_utils  # noqa: E402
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
    parser.add_argument(
        "--no-lookups",
        action="store_true",
        help="No MusicBrainz name lookups: only the ids in the files count. A track "
        "without one is handled as when MusicBrainz is down: not added, its "
        "ListenBrainz entry kept by name.",
    )
    parser.add_argument("--verbose", action="store_true", help="Debug logging (per-track detail).")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")
    if args.no_lookups:
        # The app's own pause for when MusicBrainz is down, made to last the whole run.
        listenbrainz_utils._mb_down_until = float("inf")
        logging.info("MusicBrainz name lookups off (--no-lookups): only file ids count")

    plex_url = os.environ.get("PLEX_URL", "")
    plex_token = os.environ.get("PLEX_TOKEN", "")
    lb_token = os.environ.get("LISTENBRAINZ_TOKEN", "")
    lb_username = os.environ.get("LISTENBRAINZ_USERNAME", "")
    missing = [n for n, v in (("PLEX_URL", plex_url), ("PLEX_TOKEN", plex_token),
                              ("LISTENBRAINZ_TOKEN", lb_token), ("LISTENBRAINZ_USERNAME", lb_username)) if not v]
    if missing:
        parser.error("set " + ", ".join(missing))

    # Plex is the source of truth here: the playlists JSON (a possibly stale export) is only used when asked for.
    plex_json = os.environ.get("PLEX_PLAYLISTS_JSON", "")
    if plex_json:
        logging.info(f"Also syncing playlists from {plex_json}")
    mb_cache = os.environ.get("MB_CACHE_FILE", "")
    unmatched = os.environ.get("UNMATCHED_TRACKS_JSON", "")
    music_path = os.environ.get("MUSIC_PATH", "")
    plex_music_path = os.environ.get("PLEX_MUSIC_PATH", "")
    tag_cache = os.environ.get("PLEX_TAG_CACHE") or os.path.expanduser("~/.cache/plex-track-manager/plex_tags.json")
    if not music_path or not os.path.isdir(music_path):
        logging.info(f"MUSIC_PATH {'not set' if not music_path else repr(music_path) + ' is not a folder here'}: "
                     f"file tags are read through the Plex server instead (cached in {tag_cache})")
        music_path = ""

    plex = PlexServer(plex_url, plex_token, timeout=30)
    summary = sync_playlists_to_lb(
        plex, plex_json, lb_token, lb_username, mb_cache, unmatched,
        remove_extra=not args.no_remove, dry_run=args.dry_run,
        music_path=music_path, plex_music_path=plex_music_path,
        only=set(args.playlist) if args.playlist else None,
        delete_live=not args.keep_live, tag_cache_file=tag_cache,
    )
    prefix = "would: " if args.dry_run else ""
    mb_note = "not asked" if args.no_lookups else "unreachable"
    print(f"{prefix}created {summary['created']}, updated {summary['updated']}, unchanged {summary['skipped']}, "
          f"tracks added {summary['added']}, removed {summary['removed']}, errors {summary['errors']}"
          + (f", {summary['live_replaced']} live recording(s) replaced by the studio track" if summary.get("live_replaced") else "")
          + (f", {summary['live_deleted']} live file(s) deleted" if summary.get("live_deleted") else "")
          + (f", nothing removed from {summary['removal_blocked']} playlist(s) with unreadable files"
             if summary.get("removal_blocked") else "")
          + (f", {summary['unreachable']} skipped (MusicBrainz {mb_note})"
             if summary.get("unreachable") else ""))
    if summary.get("scan_folders") and not args.dry_run:
        scan_plex_folders(plex, summary["scan_folders"], music_path)  # only files deleted from disk need a scan
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
