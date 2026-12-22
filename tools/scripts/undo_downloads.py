#!/usr/bin/env python3
"""
undo_downloads.py - Delete the files the app downloaded in its last cycle.

The app names every track it downloaded in the recap at the end of a cycle.
This script reads the app's log, takes the last recap in it, and looks for
each of those files where the app files a download:

    <MUSIC_PATH>/<playlist>/<Artist>/<album>/<Artist> - <Title>.flac or .mp3

A file is deleted only when it is the one file of that name below the artist's
folder and it was written after the cycle started. A track with no such file,
with several, or with an older file is listed and left alone.

Dry run by default. --apply deletes the files, and the album and artist
folders that are empty afterwards. Then scan the libraries in Plex and empty
its trash, so Plex forgets the files.

The app's log is piped in, and the script runs where the app runs: the times
in the log are the container's, and so are the paths.

    docker logs <container> 2>&1 | docker exec -i <container> \
        python3 /app/tools/scripts/undo_downloads.py
    docker logs <container> 2>&1 | docker exec -i <container> \
        python3 /app/tools/scripts/undo_downloads.py --apply

Environment: MUSIC_PATH, unless --root is given.
"""

import argparse
import os
import re
import sys
from datetime import datetime, timedelta

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

from plex_utils import AUDIO_EXTS, sanitizeFilename, sanitizeFolderName  # noqa: E402

# The app's log format is "%(asctime)s %(levelname)s: %(message)s"; the recap is
# one message of many lines, so only its first line carries the time.
STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d{3} ")
RECAP = re.compile(r"SYNC CYCLE RECAP\s+\((\d+)m (\d+)s\)")
DOWNLOADED = re.compile(r"\[(.+)\] Downloaded:\s*$")
ENTRY = re.compile(r"^\s+- (.+)$")


def last_recap(log: str) -> tuple[datetime | None, list[tuple[str, str]]]:
    """
    When the cycle of the last recap in the log started, and what that recap
    says was downloaded, as (playlist, "Artist - Title"). The start is the
    recap's own time less the duration it states. (None, []) without a recap.
    """
    started = None
    downloads: list[tuple[str, str]] = []
    stamp = None
    playlist = ""
    in_recap = False
    for line in log.splitlines():
        time_match = STAMP.match(line)
        if time_match:
            stamp = datetime.strptime(time_match.group(1), "%Y-%m-%d %H:%M:%S")
            in_recap = False
            continue
        recap = RECAP.search(line)
        if recap and stamp:
            length = timedelta(minutes=int(recap.group(1)), seconds=int(recap.group(2)))
            started, downloads, playlist, in_recap = stamp - length, [], "", True
            continue
        if not in_recap or not line.strip():
            continue
        header = DOWNLOADED.search(line)
        entry = ENTRY.match(line)
        if header:
            playlist = header.group(1)
        elif entry and playlist:
            downloads.append((playlist, entry.group(1).strip()))
        elif not entry:
            playlist = ""  # another part of the recap: failed, not retried, deleted
    return started, downloads


def files_of(root: str, playlist: str, entry: str) -> list[str]:
    """
    Every file the app can have written for this recap entry: named
    "<Artist> - <Title>" with an audio extension, anywhere below the artist's
    folder in the playlist. An artist or a title can hold " - " itself, so the
    entry is cut at each one in turn.
    """
    playlist_folder = os.path.join(root, sanitizeFolderName(playlist))
    found = set()
    for cut in (m.start() for m in re.finditer(" - ", entry)):
        artist = sanitizeFilename(entry[:cut])
        title = sanitizeFilename(entry[cut + 3 :])
        if not artist or not title:
            continue
        stem = f"{artist} - {title}"
        artist_folder = os.path.join(playlist_folder, artist)
        for dirpath, _dirnames, filenames in os.walk(artist_folder):
            for name in filenames:
                base, ext = os.path.splitext(name)
                if base == stem and ext.lower() in AUDIO_EXTS:
                    found.add(os.path.join(dirpath, name))
    return sorted(found)


def why_not(paths: list[str], started: datetime) -> str:
    """Why this entry's file is not deleted, or "" when it is the one to delete."""
    if not paths:
        return "no file found"
    if len(paths) > 1:
        return f"{len(paths)} files have that name"
    if os.path.getmtime(paths[0]) < started.timestamp():
        return "its file is older than the cycle"
    return ""


def remove_empty_folders(folder: str, playlist_folder: str) -> None:
    """Remove this folder and its parents while they are empty; the playlist's
    own folder always stays."""
    while folder.startswith(playlist_folder + os.sep):
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Delete the files the app downloaded in its last cycle."
    )
    parser.add_argument(
        "--root",
        default=os.environ.get("MUSIC_PATH"),
        help="The music folder (default: $MUSIC_PATH).",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Delete (default: dry run)."
    )
    args = parser.parse_args()
    if not args.root:
        parser.error("pass --root or set MUSIC_PATH")
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        parser.error(f"not a folder: {root}")
    if sys.stdin.isatty():
        parser.error("pipe the app's log in, see the top of this file")

    started, downloads = last_recap(sys.stdin.buffer.read().decode("utf-8", "replace"))
    if started is None:
        print("No cycle recap in the log: the cycle is still running.")
        return 1
    print(
        f"Cycle started {started:%d/%m/%Y %H:%M}, "
        f"its recap lists {len(downloads)} download(s)."
    )

    deleted = left = 0
    for playlist, entry in downloads:
        paths = files_of(root, playlist, entry)
        reason = why_not(paths, started)
        if reason:
            left += 1
            print(f"left alone    [{playlist}] {entry}: {reason}")
            continue
        shown = os.path.relpath(paths[0], root)
        if not args.apply:
            deleted += 1
            print(f"would delete  {shown}")
            continue
        try:
            os.remove(paths[0])
        except OSError as exc:
            left += 1
            print(f"left alone    {shown}: {exc}")
            continue
        deleted += 1
        print(f"deleted       {shown}")
        playlist_folder = os.path.join(root, sanitizeFolderName(playlist))
        remove_empty_folders(os.path.dirname(paths[0]), playlist_folder)

    done = "deleted" if args.apply else "would delete"
    print(f"\n{done} {deleted}, left alone {left}")
    if args.apply and deleted:
        print("Now scan the libraries in Plex and empty its trash.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
