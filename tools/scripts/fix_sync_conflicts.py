#!/usr/bin/env python3
"""Recover sync-conflict files (Resilio '.sync-conflict-*' and '_ter_conflict__*').

Finds files named like:
    <name>.sync-conflict-<date>-<time>-<deviceid>.<ext>
    <name>_ter_conflict__<timestamp>.<ext>

For each one, computes the original filename <name>.<ext>.
- If the original does not exist, renames the conflict file back to it.
- If the original exists, renames the conflict file to <name>_to_check.<ext>
  (adding a numeric counter if that also already exists), so nothing is
  ever overwritten or deleted.

A second pass (--resolve-duplicates) cleans up leftover '_to_check' files: if a
'_to_check' file has a fuzzy name match in the same folder with a different
extension, only the higher audio-quality file (flac/wav/etc. over mp3/aac/etc.)
is kept; the lower-quality one is deleted.

A third pass (--dedupe-identical) deletes '_to_check' files that match a
same-extension, fuzzy-name-matching sibling either by exact byte comparison or
within a configurable size tolerance (--size-tolerance-mb, default 2.0 MB).
Files that differ significantly in size are left alone for manual review.

Usage:
    python3 fix_sync_conflicts.py                        # dry run, conflict recovery
    python3 fix_sync_conflicts.py --apply                # apply conflict recovery
    python3 fix_sync_conflicts.py --resolve-duplicates            # dry run, quality cleanup
    python3 fix_sync_conflicts.py --resolve-duplicates --apply    # apply quality cleanup
    python3 fix_sync_conflicts.py --dedupe-identical              # dry run, duplicate cleanup
    python3 fix_sync_conflicts.py --dedupe-identical --apply      # apply duplicate cleanup
    python3 fix_sync_conflicts.py --dedupe-identical --size-tolerance-mb 1.0 --apply
"""
import argparse
import difflib
import filecmp
import os
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

CONFLICT_PATTERNS = [
    re.compile(r"^(?P<name>.+)\.sync-conflict-\d{8}-\d{6}-[A-Za-z0-9]+(?P<ext>\.[^.]+)$"),
    re.compile(r"^(?P<name>.+)_ter_conflict__\d{14}(?P<ext>\.[^.]+)$"),
]

TO_CHECK_RE = re.compile(r"^(?P<name>.+)_to_check(?:_\d+)?(?P<ext>\.[^.]+)$")

# Higher number = higher audio quality tier. Extensions not listed are left alone.
QUALITY_TIER = {
    ".flac": 2, ".wav": 2, ".aiff": 2, ".alac": 2, ".ape": 2, ".wv": 2,
    ".mp3": 1, ".m4a": 1, ".aac": 1, ".ogg": 1, ".opus": 1, ".wma": 1,
}

FUZZY_THRESHOLD = 0.9


def find_conflicts(root: Path):
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        for pattern in CONFLICT_PATTERNS:
            match = pattern.match(path.name)
            if match:
                yield path, match.group("name") + match.group("ext")
                break


def unique_to_check_target(parent: Path, name: str, ext: str) -> Path:
    candidate = parent / f"{name}_to_check{ext}"
    counter = 2
    while candidate.exists():
        candidate = parent / f"{name}_to_check_{counter}{ext}"
        counter += 1
    return candidate


def normalize(name: str) -> str:
    text = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"[\W_]+", "", text) or text.strip()


def names_match(a: str, b: str) -> bool:
    norm_a, norm_b = normalize(a), normalize(b)
    if norm_a == norm_b:
        return True
    return difflib.SequenceMatcher(None, norm_a, norm_b).ratio() >= FUZZY_THRESHOLD


def find_quality_duplicates(root: Path):
    """Find '_to_check' files that have a fuzzy-matching sibling with a different
    extension, and resolve them by keeping only the higher audio-quality file."""
    files_by_dir = defaultdict(list)
    for path in root.rglob("*"):
        if path.is_file():
            files_by_dir[path.parent].append(path)

    for parent, files in files_by_dir.items():
        for path in files:
            match = TO_CHECK_RE.match(path.name)
            if not match:
                continue
            to_check_ext = match.group("ext").lower()
            to_check_tier = QUALITY_TIER.get(to_check_ext)
            if to_check_tier is None:
                continue

            for sibling in files:
                if sibling == path or TO_CHECK_RE.match(sibling.name):
                    continue
                sibling_ext = sibling.suffix.lower()
                if sibling_ext == to_check_ext:
                    continue
                sibling_tier = QUALITY_TIER.get(sibling_ext)
                if sibling_tier is None or sibling_tier == to_check_tier:
                    continue
                if not names_match(match.group("name"), sibling.stem):
                    continue

                if to_check_tier > sibling_tier:
                    yield "delete_sibling", path, sibling, match.group("name") + to_check_ext
                else:
                    yield "delete_to_check", path, sibling, None
                break


def find_identical_duplicates(root: Path, size_tolerance_mb: float = 2.0):
    """Find '_to_check' files that match a same-extension, fuzzy-name-matching
    sibling either exactly or within size_tolerance_mb (default 2.0 MB)."""
    max_bytes = int(size_tolerance_mb * 1024 * 1024)
    files_by_dir = defaultdict(list)
    for path in root.rglob("*"):
        if path.is_file():
            files_by_dir[path.parent].append(path)

    for files in files_by_dir.values():
        for path in files:
            match = TO_CHECK_RE.match(path.name)
            if not match:
                continue
            to_check_ext = match.group("ext").lower()

            for sibling in files:
                if sibling == path or TO_CHECK_RE.match(sibling.name):
                    continue
                if sibling.suffix.lower() != to_check_ext:
                    continue
                if not names_match(match.group("name"), sibling.stem):
                    continue

                exact = filecmp.cmp(path, sibling, shallow=False)
                diff_bytes = abs(path.stat().st_size - sibling.stat().st_size)
                if exact or (max_bytes > 0 and diff_bytes <= max_bytes):
                    yield path, sibling, exact, diff_bytes
                break


def dedupe_identical(root: Path, apply: bool, size_tolerance_mb: float = 2.0):
    removed = 0
    for to_check_path, sibling_path, exact, diff_bytes in find_identical_duplicates(root, size_tolerance_mb):
        if exact:
            reason = f"byte-identical to {sibling_path.name}"
        else:
            diff_kb = diff_bytes / 1024
            reason = f"size diff {diff_kb:.1f} KB (within {size_tolerance_mb} MB tolerance) from {sibling_path.name}"
        print(f"DELETE ({reason}): {to_check_path}")
        if apply:
            to_check_path.unlink()
        removed += 1

    print(f"\n{'Applied' if apply else 'Would apply'}: {removed} duplicate to_check files removed")


def resolve_duplicates(root: Path, apply: bool):
    kept = 0
    removed = 0

    for action, to_check_path, sibling_path, clean_name in find_quality_duplicates(root):
        if action == "delete_sibling":
            target = to_check_path.parent / clean_name
            if target.exists() and target != sibling_path:
                # Clean name already taken by another file (a same-format duplicate);
                # only remove the lower-quality sibling and leave the to_check name as-is.
                print(f"KEEP (higher quality, name unchanged): {to_check_path}")
                print(f"DELETE (lower quality): {sibling_path}")
                if apply:
                    sibling_path.unlink()
                kept += 1
                continue
            print(f"KEEP (higher quality): {to_check_path} -> {target}")
            print(f"DELETE (lower quality): {sibling_path}")
            if apply:
                sibling_path.unlink()
                to_check_path.rename(target)
            kept += 1
        else:
            print(f"DELETE (lower quality duplicate): {to_check_path}")
            print(f"KEEP (higher quality): {sibling_path}")
            if apply:
                to_check_path.unlink()
            removed += 1

    print(f"\n{'Applied' if apply else 'Would apply'}: {kept} kept as higher quality, {removed} lower-quality to_check files removed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Actually perform the renames/deletions")
    parser.add_argument("--root", default=os.environ.get("MUSIC_PATH"), help="Music root folder (default: $MUSIC_PATH).")
    parser.add_argument("--resolve-duplicates", action="store_true",
                         help="Instead of conflict recovery, clean up '_to_check' files that duplicate an existing file at a different quality")
    parser.add_argument("--dedupe-identical", action="store_true",
                         help="Instead of conflict recovery, delete '_to_check' files that match an existing same-extension sibling (within size tolerance)")
    parser.add_argument("--size-tolerance-mb", type=float, default=2.0,
                         help="Maximum file size difference in MB for --dedupe-identical (default: 2.0 MB, set to 0 for exact byte match)")
    args = parser.parse_args()

    if not args.root:
        parser.error("pass --root or set MUSIC_PATH")
    root = Path(args.root).resolve()

    if args.resolve_duplicates:
        resolve_duplicates(root, args.apply)
        return

    if args.dedupe_identical:
        dedupe_identical(root, args.apply, args.size_tolerance_mb)
        return

    recovered = 0
    flagged = 0

    for conflict_path, original_name in find_conflicts(root):
        parent = conflict_path.parent
        original_path = parent / original_name

        if not original_path.exists():
            action = f"RECOVER: {conflict_path} -> {original_path}"
            target = original_path
            recovered += 1
        else:
            stem = Path(original_name).stem
            ext = Path(original_name).suffix
            target = unique_to_check_target(parent, stem, ext)
            action = f"TO_CHECK: {conflict_path} -> {target}"
            flagged += 1

        print(action)
        if args.apply:
            conflict_path.rename(target)

    print(f"\n{'Applied' if args.apply else 'Would apply'}: {recovered} recovered, {flagged} flagged as to_check")


if __name__ == "__main__":
    main()
