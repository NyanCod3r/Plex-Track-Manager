#!/usr/bin/env python3
"""
dedupe_lb_playlists.py - Remove duplicate tracks from your ListenBrainz playlists.

Logs in with your token, saves every playlist you own to a temp folder (one
JSON file each, a copy of what was there), then goes through each playlist and
deletes every track whose MusicBrainz recording id already came earlier in the
same playlist. The first copy stays where it is. Tracks in different playlists
are never compared.

With --placeholders it also deletes entries that are MusicBrainz placeholders,
never a real song: recordings titled or credited "Various Artists" or
"[unknown]" (such as "MYTK - Various Artists"), pushed by old name lookups.

Usage:
    python3 dedupe_lb_playlists.py --dry-run          # show what would be removed
    python3 dedupe_lb_playlists.py                    # remove the duplicates
    python3 dedupe_lb_playlists.py --placeholders     # and the placeholder entries
    python3 dedupe_lb_playlists.py --playlist Metal   # one playlist (exact name, repeatable)

Environment variables (same as the app):
    LISTENBRAINZ_TOKEN - required; the playlists are those of the token's user
"""

import argparse
import json
import os
import re
import sys
import tempfile
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

from acoustid_client import PLACEHOLDER_ARTIST_IDS, is_placeholder  # noqa: E402
from listenbrainz_utils import _lb_request, get_lb_playlists, remove_track_from_lb_playlist  # noqa: E402

TRACK_EXT = "https://musicbrainz.org/doc/jspf#track"


def recording_id(track):
    """The recording MBID of a JSPF track, from its https://musicbrainz.org/recording/<mbid> identifier."""
    ids = track.get("identifier") or []
    if isinstance(ids, str):
        ids = [ids]
    return ids[0].rstrip("/").split("/")[-1].lower() if ids else ""


def is_placeholder_entry(track):
    """An entry that is MusicBrainz's placeholder, no song: titled or credited "Various Artists", "[unknown]"..."""
    if is_placeholder(track.get("title")) or is_placeholder(track.get("creator")):
        return True
    ids = ((track.get("extension") or {}).get(TRACK_EXT) or {}).get("artist_identifiers") or []
    ids = [ids] if isinstance(ids, str) else ids
    return any(str(i).rstrip("/").rsplit("/", 1)[-1] in PLACEHOLDER_ARTIST_IDS for i in ids)


def find_placeholders(tracks):
    """Indexes of the placeholder entries, in playlist order."""
    return [i for i, track in enumerate(tracks) if is_placeholder_entry(track)]


def find_duplicates(tracks):
    """[(index, index of the first copy)] for every track whose recording already came earlier, in playlist order."""
    first, dupes = {}, []
    for i, track in enumerate(tracks):
        mbid = recording_id(track)
        if not mbid:
            continue
        if mbid in first:
            dupes.append((i, first[mbid]))
        else:
            first[mbid] = i
    return dupes


def main():
    parser = argparse.ArgumentParser(description="Remove duplicate tracks from ListenBrainz playlists.")
    parser.add_argument("--dry-run", action="store_true", help="Only show what would be removed.")
    parser.add_argument("--playlist", action="append", metavar="NAME",
                        help="Only this playlist (exact name, repeatable). Default: every playlist you own.")
    parser.add_argument("--placeholders", action="store_true",
                        help="Also remove entries that are MusicBrainz placeholders ('Various Artists', '[unknown]'), "
                             "never a real song.")
    args = parser.parse_args()

    token = os.environ.get("LISTENBRAINZ_TOKEN", "")
    if not token:
        parser.error("set LISTENBRAINZ_TOKEN")

    # Log in: the token says who we are.
    resp = _lb_request("GET", "/1/validate-token", token)
    info = resp.json() if resp.ok else {}
    user = info.get("user_name", "") if info.get("valid") else ""
    if not user:
        print("Error: ListenBrainz did not accept LISTENBRAINZ_TOKEN.", file=sys.stderr)
        return 1

    try:
        playlists = get_lb_playlists(user, token)
    except Exception as exc:
        print(f"Error: could not list the playlists of {user}: {exc}", file=sys.stderr)
        return 1
    if args.playlist:
        playlists = [pl for pl in playlists if pl["title"] in args.playlist]
    folder = tempfile.mkdtemp(prefix="lb-playlists-")
    print(f"Logged in as {user}: {len(playlists)} playlist(s), saved to {folder}")

    prefix = "[DRY RUN] " if args.dry_run else ""
    removed = touched = errors = 0
    for pl in playlists:
        try:
            resp = _lb_request("GET", f"/1/playlist/{pl['mbid']}", token, params={"fetch_metadata": "true"})
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            print(f"Error: could not fetch '{pl['title']}': {exc}", file=sys.stderr)
            errors += 1
            continue
        name = re.sub(r'[\\/:*?"<>|]', "_", pl["title"])
        backup = os.path.join(folder, f"{name} - {pl['mbid']}.json")
        with open(backup, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)

        tracks = data.get("playlist", {}).get("track", [])
        why = {index: f"same as #{first + 1}" for index, first in find_duplicates(tracks)}
        if args.placeholders:
            why.update({index: "placeholder, not a song" for index in find_placeholders(tracks)})
        if not why:
            continue
        touched += 1
        doomed = sorted(why)
        print(f"{prefix}'{pl['title']}': {len(doomed)} entr{'y' if len(doomed) == 1 else 'ies'} to remove among {len(tracks)} tracks")
        for index in doomed:
            track = tracks[index]
            print(f"  #{index + 1} {track.get('creator') or '?'} - {track.get('title') or '?'} ({why[index]})")
        if args.dry_run:
            removed += len(doomed)
            continue
        # Last one first: a delete moves every later track up one place, never an earlier one.
        # (The session never re-sends a POST, so a delete that timed out is not repeated on the next song.)
        for index in reversed(doomed):
            try:
                remove_track_from_lb_playlist(pl["mbid"], token, index)
                removed += 1
                time.sleep(0.3)
            except Exception as exc:
                print(f"  error removing #{index + 1}: {exc}", file=sys.stderr)
                errors += 1
        # Check the result: what is left must be the playlist without exactly these entries.
        expected = [recording_id(t) for i, t in enumerate(tracks) if i not in why]
        try:
            resp = _lb_request("GET", f"/1/playlist/{pl['mbid']}", token, params={"fetch_metadata": "false"})
            resp.raise_for_status()
            left = [recording_id(t) for t in resp.json().get("playlist", {}).get("track", [])]
        except Exception as exc:
            print(f"  could not read '{pl['title']}' back to check it: {exc}", file=sys.stderr)
        else:
            if left != expected:
                print(f"  WARNING: '{pl['title']}' is not what it should be after the deletes ({len(left)} entries, "
                      f"{len(expected)} expected): it changed meanwhile or a delete failed. Its earlier state is in "
                      f"{backup}", file=sys.stderr)
                errors += 1

    print(f"\n{prefix}{'Would remove' if args.dry_run else 'Removed'} {removed} entr{'y' if removed == 1 else 'ies'} "
          f"from {touched} playlist(s), errors {errors}. The playlists as they were: {folder}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
