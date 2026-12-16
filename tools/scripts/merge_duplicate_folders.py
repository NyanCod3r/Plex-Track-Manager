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
import unicodedata
import shutil


def norm(name):
    """Normalized identity: lowercase, non-alphanumeric removed, trailing
    OS-style copy suffix like '(1)' or ' (2)' stripped."""
    name = re.sub(r"\s*\(\d{1,2}\)$", "", name)
    text = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"[\W_]+", "", text) or text.strip()  # letters of any script count


def score(name):
    """Lower = prefer to keep. Prefer the new convention (no '/' or '_', shorter)."""
    s = len(name)
    if "_" in name:
        s += 1000  # old convention turned "/" into "_"
    if "/" in name:
        s += 2000  # unsanitized
    return s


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
                        help="Folder names that must be the kept side of a merge, e.g. the names your Plex "
                             "libraries point at: --keep H4ck1nG,Pool.Side")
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
            dirs.sort(key=lambda d: (os.path.basename(d) not in keep_names, score(os.path.basename(d))))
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
