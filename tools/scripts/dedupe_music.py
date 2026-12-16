#!/usr/bin/env python3
"""
dedupe_music.py - Remove duplicate tracks (same artist+title, different naming).

The app and the sanitize script previously used different naming conventions
(case, "/" vs "_", title-case), so the same track got downloaded twice.

Groups files that sit in the same folder by a normalized name (lowercase,
non-alphanumeric stripped, a trailing copy suffix such as " (1)" removed) and
keeps one copy of each group, preferring the file without the suffix. Files in
different folders are never compared. Names only: the audio is not compared.

Usage:
    python3 dedupe_music.py             # dry-run (preview only)
    python3 dedupe_music.py --apply     # actually delete duplicates
"""

import argparse
import os
import re
import unicodedata

AUDIO_EXTS = (".flac", ".mp3")


COPY_SUFFIX = re.compile(r"\s*\(\d{1,2}\)$")


def norm_key(path, root):
    """Normalized identity: the exact folder the file is in, plus its name in
    lowercase with non-alphanumerics removed and a copy suffix like
    "Artist - Title (1).flac" stripped, so the copy groups with the original.
    Files in different folders are never duplicates of each other here: two
    folders that are the same name once case is ignored ("Pool.Side" and
    "Poolside") hold two playlists' worth of files, and merge_duplicate_folders.py
    is the tool that joins folders."""
    folder, name = os.path.split(os.path.relpath(path, root))
    stem, ext = os.path.splitext(name)
    stem = COPY_SUFFIX.sub("", stem)
    text = unicodedata.normalize("NFKC", stem).casefold()
    # letters of any script count: two Japanese or Cyrillic titles are two tracks
    return folder, (re.sub(r"[\W_]+", "", text) or text.strip()) + ext.lower()


def keep_score(path):
    """Lower = prefer to keep. Prefer the new convention (no '_', shorter name)."""
    name = os.path.basename(path)
    score = 0
    if "_" in name:
        score += 1000  # old convention used '_' for '/'
    if COPY_SUFFIX.search(os.path.splitext(name)[0]):
        score += 500  # "Title (1).flac" goes, "Title.flac" stays
    score += len(name)
    return score


def main():
    parser = argparse.ArgumentParser(description="Remove duplicate tracks.")
    parser.add_argument("--root", default=os.environ.get("MUSIC_PATH"), help="Music root folder (default: $MUSIC_PATH).")
    parser.add_argument("--apply", action="store_true", help="Actually delete (default dry-run).")
    args = parser.parse_args()

    if not args.root:
        parser.error("pass --root or set MUSIC_PATH")
    root = os.path.abspath(args.root)
    dry_run = not args.apply

    files = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            if fn.lower().endswith(AUDIO_EXTS):
                files.append(os.path.join(dirpath, fn))

    groups = {}
    for p in files:
        groups.setdefault(norm_key(p, root), []).append(p)

    removed = 0
    for key, paths in sorted(groups.items()):
        if len(paths) < 2:
            continue
        paths.sort(key=keep_score)
        keep = paths[0]
        print(f"DUPLICATE ({len(paths)}x): keep {os.path.relpath(keep, root)}")
        for p in paths[1:]:
            print(f"  {'[would remove]' if dry_run else '[removed]'} {os.path.relpath(p, root)}")
            if dry_run:
                removed += 1
                continue
            try:
                os.remove(p)
                removed += 1
            except OSError as exc:
                print(f"    error: {exc}")

    print(f"\n{'Would remove' if dry_run else 'Removed'} {removed} duplicate file(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
