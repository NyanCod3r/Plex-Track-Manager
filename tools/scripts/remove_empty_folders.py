#!/usr/bin/env python3
"""
remove_empty_folders.py - One-off cleanup of empty folders left behind after
moving tracks around the music library.

Only removes directories that are EMPTY (os.rmdir fails on non-empty ones, so
nothing with files is ever touched). Walks bottom-up so a parent folder that
becomes empty once its empty children are removed is cleaned too.

Usage:
    python3 remove_empty_folders.py                 # dry-run (preview only)
    python3 remove_empty_folders.py --apply         # actually delete
    python3 remove_empty_folders.py --root /path    # scan a different folder
"""

import argparse
import os


def remove_empty_dirs(root, dry_run=True):
    """Remove (or list) empty directories under `root`, deepest first."""
    removed = []
    root_abs = os.path.abspath(root)
    for dirpath, _dirnames, _filenames in os.walk(root_abs, topdown=False):
        if os.path.abspath(dirpath) == root_abs:
            continue  # never remove the root itself
        if not os.listdir(dirpath):
            if not dry_run:
                try:
                    os.rmdir(dirpath)
                except OSError as e:
                    # Directory changed between the listdir check and rmdir
                    # (e.g. a .DS_Store got written); skip it, don't crash.
                    print(f"  [skip, not empty anymore] {dirpath}: {e}")
                    continue
            removed.append(dirpath)
    return removed


def main():
    parser = argparse.ArgumentParser(description="Remove empty folders in the music library.")
    parser.add_argument("--root", default=os.environ.get("MUSIC_PATH"), help="Music root folder (default: $MUSIC_PATH).")
    parser.add_argument("--apply", action="store_true", help="Actually delete (default is dry-run).")
    args = parser.parse_args()

    if not args.root:
        parser.error("pass --root or set MUSIC_PATH")
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        print("Root does not exist:", root)
        return 1

    dry_run = not args.apply
    if dry_run:
        print(f"DRY-RUN: empty folders under {root} (run with --apply to delete):\n")
    else:
        print(f"Removing empty folders under {root}...\n")

    removed = remove_empty_dirs(root, dry_run=dry_run)

    for d in removed:
        print(f"  {'[would remove]' if dry_run else '[removed]'} {os.path.relpath(d, root)}")

    print()
    print(f"{'Would remove' if dry_run else 'Removed'} {len(removed)} empty folder(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
