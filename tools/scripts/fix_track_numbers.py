#!/usr/bin/env python3
"""
fix_track_numbers.py - One-off fix for "disc-track" number prefixes that an
external downloader prepended to artist names / filenames on multi-disc
compilation albums (e.g. "2-07 Buggles - ...", "1-10 Lina Santiago - ...",
"08-dan_le_sac_vs_scroobius_pip-...").

For every affected file it:
  - strips the leading number prefix from the FILENAME
  - strips the same prefix from the ARTIST / ALBUMARTIST metadata tag
Then renames any ARTIST FOLDER that carries the same prefix.

If the clean filename already exists next to the prefixed file, the two are
compared byte for byte: an identical prefixed copy is deleted as a duplicate,
a different one is left alone for you to check (nothing is overwritten).

Usage:
    python3 fix_track_numbers.py                # dry-run (preview only)
    python3 fix_track_numbers.py --apply        # actually fix
"""

import argparse
import filecmp
import os
import re
import shutil

import mutagen

# "2-07 " (disc-track) and "08-dan_le_sac_..." (downloader slug) prefixes.
# The negative lookahead rejects things like "20-20 (2020)" (a real album
# title, not a disc-track prefix), which never has a digit or "(" right
# after the required whitespace.
TRACK_PREFIX_RE = re.compile(r"^\d{1,3}-\d{1,3}\s(?![\d(])")
# Only matches the downloader's lowercase_slug-style prefix (e.g.
# "08-dan_le_sac_vs_scroobius_pip-Title"), never a real artist name like
# "8-Bit Arcade" (which starts with an uppercase letter after the hyphen).
TRACK_ONLY_RE = re.compile(r"^\d{1,3}-(?=[a-z0-9]+(?:_[a-z0-9]+)*-)")

AUDIO_EXTS = (".flac", ".mp3")


def strip_track_prefix(name):
    if not name:
        return name
    name = str(name).strip()
    name = TRACK_PREFIX_RE.sub("", name)
    name = TRACK_ONLY_RE.sub("", name)
    return name.strip()


def has_track_prefix(name):
    if not name:
        return False
    name = str(name)
    return bool(TRACK_PREFIX_RE.match(name) or TRACK_ONLY_RE.match(name))


def fix_file(path, dry_run):
    """Strip the prefix from filename and artist tags. Returns list of actions."""
    actions = []

    # Fix artist metadata first (on the current path).
    try:
        audio = mutagen.File(path, easy=True)
        if audio is not None:
            artist = (audio.get("artist") or [""])[0]
            new_artist = strip_track_prefix(artist)
            if new_artist and new_artist != artist:
                actions.append(("tag", os.path.basename(path), f"{artist!r} -> {new_artist!r}"))
                if not dry_run:
                    audio["artist"] = new_artist
                    audio["albumartist"] = new_artist
                    audio.save()
    except Exception:
        pass

    # Rename the file, unless the clean name is already taken.
    fn = os.path.basename(path)
    new_fn = strip_track_prefix(fn)
    if new_fn != fn:
        new_path = os.path.join(os.path.dirname(path), new_fn)
        if not os.path.exists(new_path):
            actions.append(("rename", fn, new_fn))
            if not dry_run:
                shutil.move(path, new_path)
        elif filecmp.cmp(path, new_path, shallow=False):
            actions.append(("dupe", fn, new_fn))
            if not dry_run:
                os.remove(path)
        else:
            actions.append(("skip", fn, new_fn))

    return actions


def main():
    parser = argparse.ArgumentParser(description="Strip track-number prefixes from artists/files.")
    parser.add_argument("--root", default=os.environ.get("MUSIC_PATH"), help="Music root folder (default: $MUSIC_PATH).")
    parser.add_argument("--apply", action="store_true", help="Actually fix (default is dry-run).")
    args = parser.parse_args()

    if not args.root:
        parser.error("pass --root or set MUSIC_PATH")
    root = os.path.abspath(args.root)
    dry_run = not args.apply
    if dry_run:
        print(f"DRY-RUN: fixes under {root} (run with --apply to apply):\n")

    total = 0

    # 1. Fix files (filenames + artist tags).
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in sorted(filenames):
            if not fn.lower().endswith(AUDIO_EXTS):
                continue
            if not has_track_prefix(fn):
                continue
            path = os.path.join(dirpath, fn)
            for kind, a, b in fix_file(path, dry_run):
                rel = os.path.relpath(path, root)
                if kind == "tag":
                    print(f"  [tag]    {rel}: {b}")
                elif kind == "rename":
                    print(f"  [rename] {rel} -> {b}")
                elif kind == "dupe":
                    print(f"  [dupe]   {rel}: identical to existing '{b}', {'would delete' if dry_run else 'deleted'} the prefixed copy")
                else:
                    print(f"  [skip]   {rel}: '{b}' already exists and differs, check by hand")
                    continue  # not a fix
                total += 1

    # 2. Fix artist folders (deepest first so nested renames don't clash).
    for dirpath, _dirnames, _filenames in os.walk(root, topdown=False):
        base = os.path.basename(dirpath)
        if not has_track_prefix(base):
            continue
        new_path = os.path.join(os.path.dirname(dirpath), strip_track_prefix(base))
        if os.path.exists(new_path):
            print(f"  [skip]   {os.path.relpath(dirpath, root)} -> {os.path.basename(new_path)} (target exists, merge by hand)")
            continue
        print(f"  [dir]    {os.path.relpath(dirpath, root)} -> {os.path.basename(new_path)}")
        total += 1
        if not dry_run:
            shutil.move(dirpath, new_path)

    print()
    print(f"{'Would apply' if dry_run else 'Applied'} {total} fix(es).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
