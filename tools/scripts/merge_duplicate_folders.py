#!/usr/bin/env python3
"""
merge_duplicate_folders.py - Merge duplicate folders (same artist/album, different naming).

The app and sanitize script used different naming ("/" vs "_", case), so the
same artist/album ended up in two folders. This merges them into one.

Usage:
    python3 merge_duplicate_folders.py             # dry-run (preview)
    python3 merge_duplicate_folders.py --apply     # actually merge
"""

import argparse
import os
import re
import sys
import unicodedata
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sanitize_tracks import AUDIO_EXTS, sanitize_name  # noqa: E402  the naming rules the app writes folders with

COPY_SUFFIX = re.compile(r"\s*\(\d{1,2}\)$")


def norm(name):
    """Normalized identity: lowercase, non-alphanumeric removed, trailing
    OS-style copy suffix like '(1)' or ' (2)' stripped."""
    name = COPY_SUFFIX.sub("", name)
    text = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"[\W_]+", "", text) or text.strip()  # letters of any script count


def files_named_after(folder, name):
    """(audio files below folder whose name starts with '<name> - ', all audio files below folder)."""
    prefix, named, total = name + " - ", 0, 0
    for _dirpath, _dirnames, filenames in os.walk(folder):
        for fn in filenames:
            if fn.lower().endswith(AUDIO_EXTS):
                total += 1
                named += fn.startswith(prefix)
    return named, total


def keep_rank(folder, keep_names=()):
    """
    Sort key, lowest first, for which spelling of one folder is kept:
      1. a name given with --keep (the folder a Plex library points at);
      2. a name the naming rules leave as it is, so the spelling the app and the
         sanitizer write ('Out Of The Cellar', not 'Out of the Cellar'; 'AC DC' or
         'ACDC', not 'AC_DC'), without a copy suffix such as ' (1)';
      3. the spelling the files inside are named with ('Lil Deuce Deuce - asdfmovie
         song.flac' keeps 'Lil Deuce Deuce', not 'Lildeucedeuce');
      4. the folder with the most files, then the name, so the result never depends
         on the order the disk happens to list folders in.
    """
    name = os.path.basename(folder)
    named, total = files_named_after(folder, name)
    return (name not in keep_names, sanitize_name(name) != name, bool(COPY_SUFFIX.search(name)),
            -named, -total, name)


def merge_dir(src, dst, dry_run):
    """Move everything from src into dst (recursively). Same-named files in dst win; the src copy is removed."""
    for item in sorted(os.listdir(src)):
        s = os.path.join(src, item)
        d = os.path.join(dst, item)
        if os.path.isdir(s):
            if os.path.isdir(d):
                merge_dir(s, d, dry_run)
            else:
                print(f"    move dir  {s} -> {d}")
                if not dry_run:
                    shutil.move(s, d)
        else:
            if os.path.exists(d):
                print(f"    remove dup {s}")
                if not dry_run:
                    os.remove(s)
            else:
                print(f"    move      {s} -> {d}")
                if not dry_run:
                    shutil.move(s, d)
    if not dry_run:
        try:
            os.rmdir(src)
        except OSError:
            pass


def choose_root(base):
    """List subfolders of base and let the user pick one by number."""
    entries = sorted(e for e in os.listdir(base) if os.path.isdir(os.path.join(base, e)))
    print(f"Subfolders of {base}:")
    print("  0. <use this folder itself>")
    for i, name in enumerate(entries, start=1):
        print(f"  {i}. {name}")
    choice = input("Select folder number: ").strip()
    if choice == "0" or choice == "":
        return base
    try:
        index = int(choice)
        return os.path.join(base, entries[index - 1])
    except (ValueError, IndexError):
        print("Invalid selection.")
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description="Merge duplicate folders.")
    parser.add_argument("--root", default=None,
                        help="Folder to merge duplicates in. If omitted, you pick a subfolder of $MUSIC_PATH.")
    parser.add_argument("--apply", action="store_true", help="Actually merge (default dry-run).")
    parser.add_argument("--keep", default="", metavar="NAME[,NAME]",
                        help="Folder names that must be the kept side of a merge, e.g. the folders your Plex "
                             "libraries read (their location, not their title): --keep H4cK1nG,Pool.Side,MixMashUP")
    args = parser.parse_args()
    keep_names = {n.strip() for n in args.keep.split(",") if n.strip()}

    root = args.root
    if root is None:
        base = os.environ.get("MUSIC_PATH")
        if not base or not os.path.isdir(base):
            parser.error("pass --root or set MUSIC_PATH")
        root = choose_root(base)

    root = os.path.abspath(root)
    if not os.path.isdir(root):
        parser.error(f"Not a directory: {root}")
    dry_run = not args.apply

    # Loop until no more duplicate folders remain (merges can cascade).
    while True:
        groups = {}
        for dirpath, _dirnames, _filenames in os.walk(root):
            if os.path.abspath(dirpath) == root:
                continue
            depth = os.path.relpath(dirpath, root).count(os.sep) + 1
            # Require the exact same literal parent folder, so e.g. the same
            # artist/album intentionally duplicated under different top-level
            # genre folders (or two unrelated albums sharing a generic name
            # like "III") is never treated as a duplicate to merge.
            parent_key = os.path.dirname(dirpath)
            groups.setdefault((depth, parent_key, norm(os.path.basename(dirpath))), []).append(dirpath)

        did_merge = False
        # Bottom-up: deeper folders first, so artist merges don't re-create album dupes.
        for (depth, _parent_key, _name_key), dirs in sorted(groups.items(), key=lambda x: -x[0][0]):
            dirs = [d for d in dirs if os.path.isdir(d)]
            if len(dirs) < 2:
                continue
            dirs.sort(key=lambda d: keep_rank(d, keep_names))
            keep = dirs[0]
            for d in dirs[1:]:
                print(f"\nMERGE {os.path.relpath(d, root)} -> {os.path.relpath(keep, root)}")
                merge_dir(d, keep, dry_run)
                did_merge = True

        if dry_run or not did_merge:
            break

    print("\nDone.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
