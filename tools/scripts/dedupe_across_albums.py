#!/usr/bin/env python3
"""
dedupe_across_albums.py - Keep one copy of each song in a playlist folder.

dedupe_music.py compares the files of one folder only. The same song also turns up in
two album folders of one playlist (on its album and on a compilation, as the single and
on the album) or as a .flac next to an .mp3. This script compares all files below
--root, which is ONE playlist folder: two playlists are never compared, so a song can
stay in as many playlists as you like.

Two files are copies of one song when they are equally long (within 3 seconds) and
  - their sound is identical (the MD5 of the decoded audio a FLAC file stores), or
  - they carry the same MusicBrainz recording id, or
  - artist and title are the same once case, punctuation, a filler such as
    '(Official Video)' and a copy suffix such as ' (1)' are ignored.
Files with one name or one id but clearly different lengths are listed and never moved:
a radio edit and the album version, a live and a studio recording, or a wrong id on
another song are for your ears.

The copy kept is a .flac before an .mp3, then one with a MusicBrainz id, then one on an
album (not in 'Single', not on a 'Various Artists' compilation), then the shortest path.
The others are moved, never deleted, to _quarantine/<playlist>/ in the folder that holds
the playlist folder, under their path in the playlist, and every move is added to
moves.tsv there: a file goes back by moving it from the 'to' column to the 'from' column.

Usage:
    python3 dedupe_across_albums.py --root "$MUSIC_PATH/Cringe.80"            # dry run
    python3 dedupe_across_albums.py --root "$MUSIC_PATH/Cringe.80" --apply    # move the extra copies
"""

import argparse
import os
import re
import shutil
import sys
import time

import mutagen

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sanitize_tracks as san  # noqa: E402  the sanitizer's name keys, filler words and 'Single' names

LENGTH_TOLERANCE = 3.0  # seconds two copies of one recording may differ by (encoder, a second of silence)
COPY_SUFFIX = re.compile(r"\s*\(\d{1,2}\)$")
# Folders that hold no playlist music: a sync tool's archive of old versions, NAS thumbnails, a recycle bin.
SKIP_DIRS = {"_quarantine", ".sync", ".stfolder", ".stversions", "@eaDir", "#recycle"}
PROOF_ORDER = ("md5", "mbid", "name")
PROOF_TEXT = {"md5": "identical sound", "mbid": "same MusicBrainz id", "name": "same artist and title"}


def read_track(path):
    """What the comparison needs from one file, or None when it cannot be read as audio."""
    try:
        audio = mutagen.File(path, easy=True)
    except Exception:  # noqa: BLE001  a broken file is reported, never compared
        return None
    if audio is None or getattr(audio, "info", None) is None:
        return None

    def first(key):
        try:
            return str((audio.get(key) or [""])[0]).strip()
        except Exception:  # noqa: BLE001
            return ""

    stem = COPY_SUFFIX.sub("", os.path.splitext(os.path.basename(path))[0])
    name_artist, sep, name_title = stem.partition(" - ")
    md5 = getattr(audio.info, "md5_signature", 0) if path.lower().endswith(".flac") else 0
    return {
        "path": path,
        "artist": first("artist") or (name_artist if sep else ""),
        "title": first("title") or (name_title if sep else stem),
        "albumartist": first("albumartist"),
        "mbid": first("musicbrainz_trackid"),
        "length": float(getattr(audio.info, "length", 0) or 0),
        "md5": "%032x" % md5 if md5 else "",
    }


def song_key(track):
    """Artist and title as the sanitizer compares them: case, punctuation, a leading 'The',
    a filler qualifier and a copy suffix do not count. '' when either is missing."""
    title = san._folder_key(san.drop_filler_qualifier(COPY_SUFFIX.sub("", track["title"])))
    artist = san._artist_key(track["artist"])
    return f"{artist}\t{title}" if artist and title else ""


def find_copies(tracks, tolerance=LENGTH_TOLERANCE):
    """
    Group the tracks that are copies of one song. Returns (groups, uneven):
      groups  [(proof, [track, ...]), ...]  two or more copies; proof is the strongest
              link found: 'md5' (identical sound), 'mbid' or 'name'
      uneven  [[track, ...], ...]  one name or one id on files of clearly different
              length, which are never treated as copies
    """
    parent = list(range(len(tracks)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    buckets = {}
    for i, track in enumerate(tracks):
        for kind, value in (("md5", track["md5"]), ("mbid", track["mbid"]), ("name", song_key(track))):
            if value:
                buckets.setdefault((kind, value), []).append(i)

    links = []
    for (kind, _value), members in buckets.items():
        for a, i in enumerate(members):
            for j in members[a + 1:]:
                li, lj = tracks[i]["length"], tracks[j]["length"]
                if kind == "md5" or (li and lj and abs(li - lj) <= tolerance):
                    parent[find(i)] = find(j)
                    links.append((kind, i))

    proof = {}
    for kind, i in links:
        r = find(i)
        if r not in proof or PROOF_ORDER.index(kind) < PROOF_ORDER.index(proof[r]):
            proof[r] = kind
    members_of = {}
    for i in range(len(tracks)):
        members_of.setdefault(find(i), []).append(tracks[i])
    groups = [(proof[r], members) for r, members in members_of.items() if len(members) > 1]

    uneven, seen = [], set()
    for (kind, _value), members in buckets.items():
        paths = frozenset(tracks[i]["path"] for i in members)
        if kind != "md5" and len({find(i) for i in members}) > 1 and paths not in seen:
            seen.add(paths)
            uneven.append(sorted((tracks[i] for i in members), key=lambda t: t["path"]))
    return groups, uneven


def keep_rank(track, root):
    """Sort key, lowest first, for the copy that stays."""
    rel = os.path.relpath(track["path"], root)
    folder = os.path.basename(os.path.dirname(rel)).casefold()
    return (not track["path"].lower().endswith(".flac"),
            not track["mbid"],
            folder == "single" or folder in san.SINGLE_ALIASES,
            san._folder_key(track["albumartist"]) in ("variousartists", "various"),
            bool(COPY_SUFFIX.search(os.path.splitext(os.path.basename(rel))[0])),
            len(rel), rel)


def audio_files(root):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        files += [os.path.join(dirpath, f) for f in filenames if f.lower().endswith(san.AUDIO_EXTS)]
    return sorted(files)


def quarantine_root(root):
    """_quarantine/<playlist> in the folder that holds the playlist folder."""
    return os.path.join(os.path.dirname(root), "_quarantine", os.path.basename(root))


def move_to_quarantine(path, root, qroot):
    """Move one file under qroot at its path in the playlist; never overwrites. Returns the new path."""
    dst = os.path.join(qroot, os.path.relpath(path, root))
    stem, ext = os.path.splitext(dst)
    n = 2
    while os.path.exists(dst):
        dst = f"{stem} ({n}){ext}"
        n += 1
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(path, dst)
    san.remove_empty_parents(os.path.dirname(path), root)
    return dst


def main():
    parser = argparse.ArgumentParser(description="Keep one copy of each song in a playlist folder.")
    parser.add_argument("--root", required=True, help="ONE playlist folder, e.g. \"$MUSIC_PATH/Cringe.80\"")
    parser.add_argument("--apply", action="store_true", help="Move the extra copies (default: dry run).")
    args = parser.parse_args()
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        parser.error(f"not a folder: {root}")
    files = audio_files(root)
    if san.root_is_playlist(root, files) is False:
        parser.error(f"{root} holds playlist folders: pass ONE playlist folder, so a song is never "
                     "taken out of one playlist because another playlist has it too")
    qroot = quarantine_root(root)
    print(f"Playlist folder: {root}")
    print(f"Mode: {'APPLY, extra copies go to ' + qroot if args.apply else 'DRY-RUN (nothing is moved)'}")
    print(f"Scanning {len(files)} audio file(s)...\n")

    tracks, unreadable = [], []
    for path in files:
        track = read_track(path)
        if track:
            tracks.append(track)
        else:
            unreadable.append(path)
    groups, uneven = find_copies(tracks)
    log_path = os.path.join(qroot, "moves.tsv")

    def show(track):
        return f"{round(track['length']):>4} s  {os.path.relpath(track['path'], root)}"

    moved = errors = 0
    for proof, members in sorted(groups, key=lambda g: min(t["path"] for t in g[1])):
        members.sort(key=lambda t: keep_rank(t, root))
        print(f"SAME SONG ({len(members)}x, {PROOF_TEXT[proof]}): keep {show(members[0])}")
        for track in members[1:]:
            if not args.apply:
                print(f"  [would move] {show(track)}")
                moved += 1
                continue
            try:
                dst = move_to_quarantine(track["path"], root, qroot)
            except OSError as exc:
                print(f"  [error] {show(track)}: {exc}")
                errors += 1
                continue
            new_log = not os.path.exists(log_path)
            with open(log_path, "a", encoding="utf-8") as log:
                if new_log:
                    log.write("date\tfrom\tto\tproof\tkept\n")
                log.write("\t".join((time.strftime("%Y-%m-%d %H:%M:%S"), track["path"], dst, PROOF_TEXT[proof],
                                     members[0]["path"])) + "\n")
            print(f"  [moved] {show(track)}")
            moved += 1

    if uneven:
        print("\nSAME NAME OR ID, DIFFERENT LENGTH (never moved; listen and decide):")
        for n, members in enumerate(uneven):
            if n:
                print()
            for track in members:
                print(f"  {show(track)}")
    for path in unreadable:
        print(f"  [unreadable, not compared] {os.path.relpath(path, root)}")

    print(f"\nSummary: songs with copies {len(groups)}, files {'moved' if args.apply else 'to move'} {moved}, "
          f"to check by ear {len(uneven)}, unreadable {len(unreadable)}, errors {errors}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
