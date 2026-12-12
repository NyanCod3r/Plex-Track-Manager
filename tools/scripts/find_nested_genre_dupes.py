#!/usr/bin/env python3
"""
find_nested_genre_dupes.py - Detect leftover "<Genre>/<Genre>/..." debris folders
(caused by an earlier merge_duplicate_folders.py bug) and report whether any
track files only exist inside the nested copy and not under the real top-level
genre folder.

By default this is read-only (report only). Pass --flatten to move everything
from the nested copy up into the real top-level folder (so no track is lost,
unique ones included) and remove the now-empty nested folder; add --apply to
actually perform it (default is a dry-run preview).

Usage:
    python3 find_nested_genre_dupes.py                       # report only
    python3 find_nested_genre_dupes.py --root /path
    python3 find_nested_genre_dupes.py --flatten              # dry-run preview of the fix
    python3 find_nested_genre_dupes.py --flatten --apply      # actually fix
"""

import argparse
import os

from merge_duplicate_folders import merge_dir


def find_nested_pairs(root):
    """Yield (genre_dir, nested_dir) for every top-level folder that contains
    a same-named subfolder, e.g. Stoner.Blues.Rock/Stoner.Blues.Rock."""
    for entry in sorted(os.listdir(root)):
        genre_dir = os.path.join(root, entry)
        if not os.path.isdir(genre_dir) or entry.startswith("."):
            continue
        nested_dir = os.path.join(genre_dir, entry)
        if os.path.isdir(nested_dir):
            yield genre_dir, nested_dir


def collect_filenames(top_dir, skip_dir=None):
    """Set of basenames of every file under top_dir, excluding skip_dir's subtree."""
    names = set()
    for dirpath, dirnames, filenames in os.walk(top_dir):
        if skip_dir and (dirpath == skip_dir or dirpath.startswith(skip_dir + os.sep)):
            dirnames[:] = []
            continue
        names.update(filenames)
    return names


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=os.environ.get("MUSIC_PATH"), help="Music root folder (default: $MUSIC_PATH).")
    parser.add_argument("--flatten", action="store_true",
                        help="Move everything from each nested Genre/Genre folder up into Genre, then remove it")
    parser.add_argument("--apply", action="store_true", help="Actually perform the flatten (default is dry-run preview)")
    args = parser.parse_args()

    if not args.root:
        parser.error("pass --root or set MUSIC_PATH")
    root = os.path.abspath(args.root)
    total_orphans = 0
    dry_run = not args.apply

    for genre_dir, nested_dir in find_nested_pairs(root):
        top_names = collect_filenames(genre_dir, skip_dir=nested_dir)
        orphans = []
        for dirpath, _dirnames, filenames in os.walk(nested_dir):
            for name in filenames:
                if name not in top_names:
                    orphans.append(os.path.join(dirpath, name))

        file_count = sum(len(filenames) for _, _, filenames in os.walk(nested_dir))
        print(f"\n{os.path.relpath(nested_dir, root)}  ({file_count} files total)")
        if orphans:
            print("  Tracks only found in the nested copy (will be moved up, not deleted):")
            for o in orphans:
                print(f"    {os.path.relpath(o, root)}")
            total_orphans += len(orphans)
        else:
            print("  OK: every file here also exists under the real top-level folder.")

        if args.flatten:
            print(f"  {'Would flatten' if dry_run else 'Flattening'} into {os.path.relpath(genre_dir, root)}:")
            merge_dir(nested_dir, genre_dir, dry_run)

    print(f"\nTotal tracks found only in a nested copy: {total_orphans}")


if __name__ == "__main__":
    main()
