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
The length is always checked, the MD5 too: a FLAC header that lacks the length (Plex shows
the file at 0:00) can carry the same made-up MD5 on different songs. Such a file is never
compared, only listed, to be repaired.
The copy kept is a .flac before an .mp3, then one with a MusicBrainz id, then one on an
album (not in 'Single', not on a 'Various Artists' compilation), then the shortest path.
With --apply the other copies are moved to _quarantine/<playlist>/.

Files with one artist and title but clearly different lengths are other versions of the
song (a radio edit and the album version, a live and a studio recording). One of them
stays in the playlist, chosen the same way; with --review the others are moved to
_review/<playlist>/, to listen to, rename ('Mandinka (Single Version)') and put back.
Files that share one MusicBrainz id but are different songs ('Lifeforms' and 'Life Form
Ends') are only listed: one of them carries a wrong id, which set_track_id.py fixes.

Nothing is deleted. _quarantine and _review sit in the folder that holds the playlist
folders, keep each file's path in the playlist, and log every move in moves.tsv (columns:
date, from, to, why, kept): a file goes back by moving it from 'to' to 'from'.

Usage:
    python3 dedupe_across_albums.py --root "$MUSIC_PATH/Cringe.80"                    # dry run
    python3 dedupe_across_albums.py --root "$MUSIC_PATH/Cringe.80" --apply            # move the extra copies
    python3 dedupe_across_albums.py --root "$MUSIC_PATH/Cringe.80" --apply --review   # and the other versions
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time
from typing import TYPE_CHECKING

import mutagen

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sanitize_tracks as san  # noqa: E402  the sanitizer's name keys, filler words, 'Single' names and layout check

# Names for type checkers only. With the __future__ import no annotation is evaluated,
# so the hints need no newer Python than the rest of the script.
if TYPE_CHECKING:
    from typing import Any, TypeAlias

    Track: TypeAlias = dict[str, Any]  # one file, as read_track() returns it
    Group: TypeAlias = tuple[str, list[Track]]  # proof, and the copies of one song
    Moves: TypeAlias = list[tuple[Track, list[tuple[Track, str]]]]  # keeper, leaving

LENGTH_TOLERANCE = 3.0  # seconds two copies of one recording may differ by (encoder, a second of silence)
COPY_SUFFIX = re.compile(r"\s*\(\d{1,2}\)$")
# Folders that hold no playlist music: a sync tool's archive of old versions, NAS thumbnails, a recycle bin.
SKIP_DIRS = {"_quarantine", "_review", ".sync", ".stfolder", ".stversions", "@eaDir", "#recycle"}
PROOF_ORDER = ("md5", "mbid", "name")
PROOF_TEXT = {"md5": "identical sound", "mbid": "same MusicBrainz id", "name": "same artist and title"}
VERSION_TEXT = "other version of the song"


def read_track(path: str) -> Track | None:
    """What the comparison needs from one file, or None when it cannot be read as audio."""
    try:
        audio = mutagen.File(path, easy=True)
    except (mutagen.MutagenError, OSError):  # a broken file is reported, never compared
        return None
    if audio is None or getattr(audio, "info", None) is None:
        return None

    def first(key: str) -> str:
        try:
            return str((audio.get(key) or [""])[0]).strip()
        except (KeyError, ValueError):  # an undecodable tag, e.g. a non-ASCII UFID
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


def song_key(track: Track) -> str:
    """Artist and title as the sanitizer compares them: case, punctuation, a leading 'The',
    a filler qualifier and a copy suffix do not count. '' when either is missing."""
    title = san._folder_key(san.drop_filler_qualifier(COPY_SUFFIX.sub("", track["title"])))
    artist = san._artist_key(track["artist"])
    return f"{artist}\t{title}" if artist and title else ""


def find_copies(
    tracks: list[Track], tolerance: float = LENGTH_TOLERANCE
) -> tuple[list[Group], list[list[Track]], list[list[Track]]]:
    """
    Sort out the tracks of one playlist. Returns (groups, versions, shared_ids):
      groups      [(proof, [track, ...]), ...]  copies of one song, two or more; proof is the
                  strongest link found: 'md5' (identical sound), 'mbid' or 'name'
      versions    [[track, ...], ...]  one artist and title on files of clearly different
                  length: other versions of the song, never copies
      shared_ids  [[track, ...], ...]  one MusicBrainz id on files that are different songs
                  by name and length: one of them carries a wrong id
    A track without a length is linked to nothing and is no version of anything.
    """
    parent = list(range(len(tracks)))

    def find(i: int) -> int:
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
                if li and lj and abs(li - lj) <= tolerance:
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

    versions, shared_ids = [], []
    for (kind, _value), members in buckets.items():
        if kind == "name":
            members = [i for i in members if tracks[i]["length"]]
        if kind == "md5" or len({find(i) for i in members}) < 2:
            continue
        found = sorted((tracks[i] for i in members), key=lambda t: t["path"])
        if kind == "name":
            versions.append(found)
        elif len({song_key(t) for t in found}) > 1:
            shared_ids.append(found)
    return groups, versions, shared_ids


def keep_rank(track: Track, root: str) -> tuple[bool, bool, bool, bool, bool, int, str]:
    """Sort key, lowest first, for the copy or version that stays."""
    rel = os.path.relpath(track["path"], root)
    folder = os.path.basename(os.path.dirname(rel)).casefold()
    return (not track["path"].lower().endswith(".flac"),
            not track["mbid"],
            folder == "single" or folder in san.SINGLE_ALIASES,
            san._folder_key(track["albumartist"]) in ("variousartists", "various"),
            bool(COPY_SUFFIX.search(os.path.splitext(os.path.basename(rel))[0])),
            len(rel), rel)


def plan(
    groups: list[Group], versions: list[list[Track]], root: str
) -> tuple[Moves, Moves]:
    """What goes where, as two lists of (keeper, [(track, why), ...]): copies that leave for
    the quarantine, and other versions that leave for the review folder. The keeper of a
    song's copies takes part in the choice between its versions; its copies do not."""
    rank = lambda t: keep_rank(t, root)  # noqa: E731
    copies, gone = [], set()
    for proof, members in sorted(groups, key=lambda g: min(t["path"] for t in g[1])):
        members = sorted(members, key=rank)
        copies.append((members[0], [(t, PROOF_TEXT[proof]) for t in members[1:]]))
        gone.update(t["path"] for t in members[1:])
    others = []
    for members in versions:
        left = sorted((t for t in members if t["path"] not in gone), key=rank)
        if len(left) > 1:
            others.append((left[0], [(t, VERSION_TEXT) for t in left[1:]]))
    return copies, others


def audio_files(root: str) -> list[str]:
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        files += [os.path.join(dirpath, f) for f in filenames if f.lower().endswith(san.AUDIO_EXTS)]
    return sorted(files)


def aside_root(root: str, name: str) -> str:
    """_quarantine/<playlist> or _review/<playlist> in the folder that holds the playlist folder."""
    return os.path.join(os.path.dirname(root), name, os.path.basename(root))


def move_aside(path: str, root: str, dest_root: str) -> str:
    """Move one file under dest_root at its path in the playlist; never overwrites. Returns the new path."""
    dst = os.path.join(dest_root, os.path.relpath(path, root))
    stem, ext = os.path.splitext(dst)
    n = 2
    while os.path.exists(dst):
        dst = f"{stem} ({n}){ext}"
        n += 1
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(path, dst)
    san.remove_empty_parents(os.path.dirname(path), root)
    return dst


def log_move(dest_root: str, src: str, dst: str, why: str, kept: str) -> None:
    path = os.path.join(dest_root, "moves.tsv")
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as log:
        if new:
            log.write("date\tfrom\tto\twhy\tkept\n")
        log.write("\t".join((time.strftime("%Y-%m-%d %H:%M:%S"), src, dst, why, kept)) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Keep one copy of each song in a playlist folder.")
    parser.add_argument("--root", required=True, help="ONE playlist folder, e.g. \"$MUSIC_PATH/Cringe.80\"")
    parser.add_argument("--apply", action="store_true", help="Move the extra copies (default: dry run).")
    parser.add_argument("--review", action="store_true",
                        help="Also move the other versions of a song (one stays) to _review/<playlist>/.")
    args = parser.parse_args()
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        parser.error(f"not a folder: {root}")
    files = audio_files(root)
    if san.root_is_playlist(root, files) is False:
        parser.error(f"{root} holds playlist folders: pass ONE playlist folder, so a song is never "
                     "taken out of one playlist because another playlist has it too")
    qroot, rroot = aside_root(root, "_quarantine"), aside_root(root, "_review")
    print(f"Playlist folder: {root}")
    if args.apply:
        print(f"Mode: APPLY; copies go to {qroot}" + (f", other versions to {rroot}" if args.review else ""))
    else:
        print("Mode: DRY-RUN (nothing is moved)")
    print(f"Scanning {len(files)} audio file(s)...\n")

    tracks, unreadable = [], []
    for path in files:
        track = read_track(path)
        if track:
            tracks.append(track)
        else:
            unreadable.append(path)
    groups, versions, shared_ids = find_copies(tracks)
    copies, others = plan(groups, versions, root)

    def show(track: Track) -> str:
        return f"{round(track['length']):>4} s  {os.path.relpath(track['path'], root)}"

    counts = {"moved": 0, "errors": 0}

    def handle(
        keeper: Track,
        leaving: list[tuple[Track, str]],
        dest_root: str,
        act: bool,
        label: str,
    ) -> None:
        for track, why in leaving:
            if not act:
                print(f"  [{label}] {show(track)}")
                continue
            try:
                dst = move_aside(track["path"], root, dest_root)
            except OSError as exc:
                print(f"  [error] {show(track)}: {exc}")
                counts["errors"] += 1
                continue
            log_move(dest_root, track["path"], dst, why, keeper["path"])
            print(f"  [moved] {show(track)}")
            counts["moved"] += 1

    for keeper, leaving in copies:
        print(f"SAME SONG ({len(leaving) + 1}x, {leaving[0][1]}): keep {show(keeper)}")
        handle(keeper, leaving, qroot, args.apply, "would move")

    if others:
        print(f"\nOTHER VERSIONS, DIFFERENT LENGTH (one stays; {'moved to ' + rroot if args.apply and args.review else 'with --review the others go to ' + rroot}):")
        for n, (keeper, leaving) in enumerate(others):
            if n:
                print()
            print(f"  stays    {show(keeper)}")
            handle(keeper, leaving, rroot, args.apply and args.review, "to review")

    if shared_ids:
        print("\nONE MUSICBRAINZ ID ON DIFFERENT SONGS (never moved; one has a wrong id, set_track_id.py fixes it):")
        for n, members in enumerate(shared_ids):
            if n:
                print()
            for track in members:
                print(f"  {show(track)}   [{track['mbid']}]")
    no_length = [t for t in tracks if not t["length"]]
    if no_length:
        print("\nNO LENGTH IN THE FILE HEADER (never compared or moved; Plex shows them at 0:00 too; repair them):")
        for track in no_length:
            print(f"  {os.path.relpath(track['path'], root)}")
    for path in unreadable:
        print(f"  [unreadable, not compared] {os.path.relpath(path, root)}")

    n_copies = sum(len(leaving) for _keeper, leaving in copies)
    n_others = sum(len(leaving) for _keeper, leaving in others)
    print(f"\nSummary: songs with copies {len(copies)}, copies to move {n_copies}, "
          f"songs with other versions {len(others)}, versions to review {n_others}, "
          f"ids on different songs {len(shared_ids)}, no length {len(no_length)}, unreadable {len(unreadable)}, "
          f"moved {counts['moved']}, errors {counts['errors']}")
    return 1 if counts["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
