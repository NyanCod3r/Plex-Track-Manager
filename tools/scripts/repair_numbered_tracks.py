#!/usr/bin/env python3
"""
Undo one sanitizer mistake on ripped albums.

sanitize_tracks.py versions before 2026-12-13 read a file named
"26 - Out Of Time.flac" as artist "26", title "Out Of Time": the artist tag
was overwritten with the track number and the file moved to
<playlist>/26/<album>/. Plex still lists the original path with the right
artist, so this script moves every such file back and restores its artist
tags from Plex. Then rerun sanitize_tracks.py, which handles these names now.

Run it on the machine that holds the music files, with PLEX_URL and
PLEX_TOKEN set (the same values the app uses):

  python3 repair_numbered_tracks.py --root /volume1/music            # dry run, lists what it would do
  python3 repair_numbered_tracks.py --root /volume1/music --apply

--plex-root is the music folder as Plex sees it (default /music).
"""
import argparse
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sanitize_tracks as san  # noqa: E402


def plex_tracks(url, token):
    """Every track Plex knows: its file as Plex sees it, artist, album, title."""
    headers = {"X-Plex-Token": token, "Accept": "application/json"}
    sections = requests.get(f"{url}/library/sections", headers=headers, timeout=60).json()
    for sec in sections.get("MediaContainer", {}).get("Directory", []):
        if sec.get("type") != "artist":
            continue
        data = requests.get(f"{url}/library/sections/{sec['key']}/all", params={"type": 10},
                            headers=headers, timeout=900).json()
        for t in data.get("MediaContainer", {}).get("Metadata", []):
            for media in t.get("Media", []):
                for part in media.get("Part", []):
                    if part.get("file"):
                        yield {"file": part["file"], "title": t.get("title") or "", "album": t.get("parentTitle") or "",
                               "artist": t.get("originalTitle") or t.get("grandparentTitle") or ""}


def local_path(plex_file, plex_root, root):
    plex_root = plex_root.rstrip("/")
    if plex_file.startswith(plex_root + "/"):
        return os.path.join(root, plex_file[len(plex_root) + 1:])
    return ""


def find_moved(root, playlist, number, title_part, ext):
    """Files the sanitizer filed under <root>/<playlist>/<number>/ for this track."""
    folder = os.path.join(root, playlist, san.sanitize_name(number) or number)
    want = {san._folder_key(title_part)}
    found = []
    for dirpath, _, files in os.walk(folder):
        for name in files:
            stem, e = os.path.splitext(name)
            if e.lower() != ext.lower() or " - " not in stem:
                continue
            if san._folder_key(stem.split(" - ", 1)[1]) in want:
                found.append(os.path.join(dirpath, name))
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description="Move ripped-album tracks the sanitizer filed under their track number back.")
    parser.add_argument("--root", default=os.environ.get("MUSIC_PATH"), help="Music root folder here (default: $MUSIC_PATH).")
    parser.add_argument("--plex-root", default=os.environ.get("PLEX_MUSIC_PATH") or "/music", help="Music root as Plex sees it.")
    parser.add_argument("--apply", action="store_true", help="Apply (default is a dry run).")
    args = parser.parse_args(argv)
    url, token = os.environ.get("PLEX_URL", "").rstrip("/"), os.environ.get("PLEX_TOKEN", "")
    if not args.root or not os.path.isdir(args.root):
        parser.error("--root must be the music folder on this machine")
    if not url or not token:
        parser.error("PLEX_URL and PLEX_TOKEN must be set")

    checked = repaired = unsure = 0
    for track in plex_tracks(url, token):
        stem, ext = os.path.splitext(os.path.basename(track["file"]))
        if " - " not in stem:
            continue
        number, title_part = [p.strip() for p in stem.split(" - ", 1)]
        if not san.is_track_number(number):
            continue
        original = local_path(track["file"], args.plex_root, args.root)
        if not original or os.path.exists(original):
            continue  # not touched by the sanitizer, or not under this root
        checked += 1
        playlist = os.path.relpath(original, args.root).split(os.sep)[0]
        candidates = find_moved(args.root, playlist, number, title_part, ext)
        if len(candidates) != 1:
            unsure += 1
            print(f"  ? {os.path.relpath(original, args.root)}: {len(candidates)} candidate files under {playlist}/{number}/, left alone")
            continue
        moved = candidates[0]
        tags = san.read_tags(moved) or {}
        tag_artist = (tags.get("artist") or [""])[0]
        if tag_artist and not san.is_track_number(tag_artist):
            unsure += 1
            print(f"  ? {os.path.relpath(moved, args.root)}: artist tag is '{tag_artist}', not a track number, left alone")
            continue
        artist = track["artist"] or "Unknown Artist"
        title = (tags.get("title") or [""])[0] or track["title"]
        album = (tags.get("album") or [""])[0] or track["album"]
        print(f"  {os.path.relpath(moved, args.root)}\n    -> {os.path.relpath(original, args.root)}  (artist: '{tag_artist or '(none)'}' -> '{artist}')")
        if args.apply:
            if not san.write_tags(moved, artist, title, album):
                unsure += 1
                print("    tag write failed, not moved")
                continue
            san.move_file(moved, original, base=os.path.join(args.root, playlist))
        repaired += 1

    verb = "repaired" if args.apply else "would repair"
    print(f"\n{checked} numbered tracks whose file Plex no longer finds; {verb} {repaired}, left alone {unsure}.")
    if not args.apply and repaired:
        print("Dry run: add --apply to do it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
