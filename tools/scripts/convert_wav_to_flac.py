#!/usr/bin/env python3
"""
convert_wav_to_flac.py - Convert .wav files to .flac without changing the audio.

The app and the other scripts handle .flac and .mp3 only. A .wav is not in the
MusicBrainz id index, sanitize_tracks.py skips it, and the app cannot write a
recording id to it: every cycle fingerprints it again and logs "Could not write
the fingerprint id ... not a Frame instance". FLAC holds the same audio in about
half the space, with the tags the app reads and writes.

For every .wav below --root:

  1. ffmpeg encodes it to a temporary file in the same folder;
  2. the WAV and the new file are both decoded and compared (MD5 of the audio).
     Only an identical result counts: a WAV FLAC cannot hold exactly (32-bit or
     floating point samples) is left as it is and listed;
  3. a WAV with an ID3 tag gets its title, artist, album, MusicBrainz ids and
     cover written to the FLAC under the names the app uses. A WAV without one
     keeps the tags ffmpeg reads from it (RIFF INFO);
  4. the new file takes the WAV's name with .flac, its permissions and owner;
  5. the WAV is moved to _wav_originals/ in the music folder, at the path it
     had, and the move is written to _wav_originals/moves.tsv.

Nothing is deleted. A WAV goes back by moving it from the 'to' column of
moves.tsv to the 'from' column and deleting the .flac.

A .wav that already has a .flac of the same name next to it is not encoded
again. When both hold the same audio (an earlier run was interrupted) the WAV
is moved to _wav_originals/; otherwise both are left alone and listed.

Folders whose name starts with "_" or "." (_quarantine, _review,
_wav_originals) and NAS system folders are never entered.

Needs ffmpeg and mutagen. Set MUSIC_PATH even when --root is one playlist
folder: _wav_originals/ must sit in the music folder, outside the Plex
libraries, or Plex keeps listing the WAV files. The app's container has all of
it, and the host's shell can feed it the script, so nothing has to be installed
on the host or copied into the container (options go after the dash):

    docker exec -i <container> python3 - < convert_wav_to_flac.py
    docker exec -i <container> python3 - --apply < convert_wav_to_flac.py

Usage:
    python3 convert_wav_to_flac.py                  # dry run: counts per folder
    python3 convert_wav_to_flac.py --list           # dry run: every file
    python3 convert_wav_to_flac.py --apply          # convert
    python3 convert_wav_to_flac.py --root "$MUSIC_PATH/Breaks" --apply   # one folder

Afterwards scan the libraries in Plex and empty its trash, so Plex lists the
.flac files instead of the .wav files that are gone.

Environment variables:
    MUSIC_PATH - the music folder; default for --root, and where
                 _wav_originals/ is created
    FFMPEG     - path of ffmpeg, when it is not on PATH
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import subprocess
import time

from mutagen import MutagenError
from mutagen.easyid3 import EasyID3
from mutagen.flac import FLAC, Picture
from mutagen.id3 import ID3
from mutagen.wave import WAVE

ORIGINALS_FOLDER = "_wav_originals"
# NAS system folders. Folders starting with "." or "_" are skipped too, as the app's
# own id index does: _quarantine, _review, _wav_originals, .stversions.
SKIP_DIRS = {"@eaDir", "#recycle"}
FFMPEG = os.environ.get("FFMPEG", "").strip() or shutil.which("ffmpeg") or ""
FFMPEG_TIMEOUT = 900  # seconds for one ffmpeg run
PROGRESS_EVERY = 10  # files between two progress lines
MAX_FOLDER_ROWS = 20  # rows of the dry run's table

CONVERTED = "converted"
ALREADY_CONVERTED = "already converted"
FLAC_EXISTS = "flac exists"
NOT_IDENTICAL = "not identical"
FAILED = "failed"
OUTCOMES = (CONVERTED, ALREADY_CONVERTED, FLAC_EXISTS, NOT_IDENTICAL, FAILED)
EXPLANATIONS = {
    FLAC_EXISTS: "a .flac of the same name with other audio is next to the WAV: "
    "listen to both and remove one",
    NOT_IDENTICAL: "FLAC cannot hold these files exactly (32-bit or floating "
    "point samples): left as they are",
    FAILED: "see the reason on each line",
}


def wav_files(root: str, originals: str) -> list[str]:
    """Every .wav below root, outside the folders that are never entered."""
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if not d.startswith((".", "_"))
            and d not in SKIP_DIRS
            and os.path.join(dirpath, d) != originals
        ]
        files += [
            os.path.join(dirpath, name)
            for name in filenames
            if name.lower().endswith(".wav") and not name.startswith(".")
        ]
    return sorted(files)


def run_ffmpeg(*args: str) -> tuple[bool, str]:
    """Run ffmpeg quietly. Returns (True, its output) or (False, its last error)."""
    try:
        proc = subprocess.run(
            [FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=FFMPEG_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return False, f"ffmpeg did not finish in {FFMPEG_TIMEOUT}s"
    except OSError as exc:
        return False, f"ffmpeg could not be started: {exc}"
    if proc.returncode != 0:
        lines = [line.strip() for line in proc.stderr.splitlines() if line.strip()]
        return False, lines[-1] if lines else f"ffmpeg exit code {proc.returncode}"
    return True, proc.stdout


def encode(wav: str, flac: str) -> str:
    """Encode wav into the file flac. Returns "" when it worked, else the reason."""
    ok, output = run_ffmpeg(
        "-y", "-i", wav, "-map", "0:a:0", "-c:a", "flac", "-f", "flac", flac
    )
    return "" if ok else output


def audio_md5(path: str) -> str:
    """MD5 of a file's decoded audio as 32-bit samples, so 16-bit and 24-bit
    files compare alike. "" when the file cannot be decoded."""
    ok, output = run_ffmpeg(
        "-i", path, "-map", "0:a:0", "-c:a", "pcm_s32le", "-f", "md5", "-"
    )
    output = output.strip()
    return output[4:] if ok and output.startswith("MD5=") else ""


def id3_of(wav: str) -> ID3 | None:
    """The ID3 tag of a WAV file, or None when it has none or cannot be read."""
    try:
        return WAVE(wav).tags or None
    except (MutagenError, OSError):
        return None


def easy_tags(id3: ID3) -> dict[str, list[str]]:
    """The frames of an ID3 tag under mutagen's plain names (title, artist,
    musicbrainz_trackid, ...), which are the FLAC tag names the app uses."""
    tags = {}
    for key, getter in EasyID3.Get.items():
        if "*" in key:  # performer:<role>, replaygain_<name>_gain
            continue
        try:
            values = [str(value) for value in getter(id3, key)]
        except (KeyError, ValueError):  # no such frame, or one that cannot be decoded
            continue
        values = [value for value in values if value.strip()]
        if values:
            tags[key] = values
    # ID3 writes "10/16" in one frame, FLAC uses one tag for each number
    for key, total in (("tracknumber", "tracktotal"), ("discnumber", "disctotal")):
        number, _, count = tags.get(key, [""])[0].partition("/")
        if count:
            tags[key], tags[total] = [number], [count]
    return tags


def copy_tags(id3: ID3, flac_path: str) -> bool:
    """Replace the FLAC's tags by the WAV's ID3 tags and cover. False, and the
    FLAC untouched, when the ID3 tag holds nothing that can be carried over."""
    tags = easy_tags(id3)
    covers = id3.getall("APIC")
    if not tags and not covers:
        return False
    flac = FLAC(flac_path)
    if flac.tags is None:
        flac.add_tags()
    flac.tags.clear()  # what ffmpeg made of the same ID3 tag, under its own names
    for key, values in tags.items():
        flac[key] = values
    flac.clear_pictures()
    for cover in covers:
        picture = Picture()
        picture.type, picture.mime = cover.type, cover.mime
        picture.desc, picture.data = cover.desc, cover.data
        flac.add_picture(picture)
    flac.save()
    return True


def copy_owner_and_mode(src: str, dst: str) -> None:
    """Give dst the permissions of src and, when this user may, its owner."""
    shutil.copymode(src, dst)
    st = os.stat(src)
    with contextlib.suppress(OSError):  # only root may give a file away
        os.chown(dst, st.st_uid, st.st_gid)


def move_aside(wav: str, base: str, originals: str) -> str:
    """Move a WAV below originals, at its path below base. Never overwrites.
    Returns the new path."""
    dst = os.path.join(originals, os.path.relpath(wav, base))
    stem, ext = os.path.splitext(dst)
    n = 2
    while os.path.exists(dst):
        dst = f"{stem} ({n}){ext}"
        n += 1
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(wav, dst)
    return dst


def log_move(originals: str, wav: str, moved: str, flac: str) -> None:
    path = os.path.join(originals, "moves.tsv")
    new = not os.path.exists(path)
    # surrogateescape: a file name that is not UTF-8 is logged byte for byte
    with open(path, "a", encoding="utf-8", errors="surrogateescape") as log:
        if new:
            log.write("date\tfrom\tto\treplaced by\n")
        when = time.strftime("%d%m%Y %H:%M:%S")
        log.write("\t".join((when, wav, moved, flac)) + "\n")


def set_aside(
    wav: str, flac: str, base: str, originals: str, done: str
) -> tuple[str, str]:
    """Move the WAV of a finished conversion aside and log it. Returns
    (done, "") or, when the move fails, (FAILED, the reason)."""
    try:
        log_move(originals, wav, move_aside(wav, base, originals), flac)
    except OSError as exc:
        return FAILED, f"the .flac is in place, but the WAV could not be moved: {exc}"
    return done, ""


def convert(wav: str, base: str, originals: str) -> tuple[str, str]:
    """
    Convert one WAV. Returns (outcome, reason):
      CONVERTED          the FLAC is in place and the WAV in originals
      ALREADY_CONVERTED  a FLAC with the same audio was there: only the WAV moved
      FLAC_EXISTS        a FLAC with other audio is there: nothing touched
      NOT_IDENTICAL      FLAC cannot hold this audio exactly: nothing touched
      FAILED             ffmpeg or the file system refused: reason says why
    """
    flac = os.path.splitext(wav)[0] + ".flac"
    if os.path.exists(flac):
        source = audio_md5(wav)
        if not source or source != audio_md5(flac):
            return FLAC_EXISTS, ""
        return set_aside(wav, flac, base, originals, ALREADY_CONVERTED)

    part = flac + ".part"  # one name per song: a rerun overwrites a killed run's file
    try:
        error = encode(wav, part)
        if error:
            return FAILED, error
        source = audio_md5(wav)
        if not source or source != audio_md5(part):
            return NOT_IDENTICAL, ""
        id3 = id3_of(wav)
        if id3:
            copy_tags(id3, part)
        copy_owner_and_mode(wav, part)
        os.replace(part, flac)  # the .flac appears complete or not at all
    except (MutagenError, OSError) as exc:
        return FAILED, str(exc)
    finally:
        with contextlib.suppress(OSError):
            os.remove(part)
    return set_aside(wav, flac, base, originals, CONVERTED)


def size_text(size: int) -> str:
    return f"{size / 1e9:.2f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def preview(files: list[str], root: str) -> None:
    """The dry run: counts per folder, and the files that need a look."""
    folders: dict[str, list[int]] = {}
    tagged = with_id = 0
    in_the_way = []
    for wav in files:
        rel = os.path.relpath(wav, root)
        top = rel.split(os.sep)[0] if os.sep in rel else "."
        row = folders.setdefault(top, [0, 0])
        row[0] += 1
        row[1] += os.path.getsize(wav)
        tags = easy_tags(id3_of(wav) or ID3())
        tagged += bool(tags)
        with_id += "musicbrainz_trackid" in tags
        if os.path.exists(os.path.splitext(wav)[0] + ".flac"):
            in_the_way.append(rel)

    print(f"  {'files':>5}  {'size':>9}  folder")
    rows = sorted(folders.items())
    for top, (count, size) in rows[:MAX_FOLDER_ROWS]:
        print(f"  {count:>5}  {size_text(size):>9}  {top}")
    if len(rows) > MAX_FOLDER_ROWS:
        print(f"  ... and {len(rows) - MAX_FOLDER_ROWS} more folder(s)")
    if in_the_way:
        print(
            "\nAlready have a .flac of the same name next to them (compared with "
            "--apply: the same audio moves the WAV aside, other audio leaves both):"
        )
        for rel in in_the_way:
            print(f"  {rel}")
    print(
        f"\nSummary: would convert {len(files) - len(in_the_way)}, "
        f"have a .flac next to them {len(in_the_way)}, "
        f"carry tags {tagged} (a MusicBrainz id {with_id})"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert .wav files to .flac without changing the audio."
    )
    parser.add_argument(
        "--root",
        default=os.environ.get("MUSIC_PATH"),
        help="Folder to convert (default: $MUSIC_PATH).",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Convert (default: dry run)."
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Print every file, not only the counts and the files that need a look.",
    )
    parser.add_argument(
        "--originals",
        metavar="DIR",
        help=f"Where the WAV files go (default: {ORIGINALS_FOLDER}/ in $MUSIC_PATH, "
        "or in --root when MUSIC_PATH is not set or does not hold --root).",
    )
    args = parser.parse_args()
    if not args.root:
        parser.error("pass --root or set MUSIC_PATH")
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        parser.error(f"not a folder: {root}")
    if args.apply and not FFMPEG:
        parser.error(
            "ffmpeg not found on PATH. Run the script in the app's container, which "
            "has it (see the top of this file), or set FFMPEG to the program's path"
        )

    music_root = os.path.abspath(os.environ.get("MUSIC_PATH") or root)
    base = music_root if os.path.commonpath([music_root, root]) == music_root else root
    originals = os.path.abspath(args.originals or os.path.join(base, ORIGINALS_FOLDER))

    files = wav_files(root, originals)
    total = sum(os.path.getsize(wav) for wav in files)
    print(f"Folder: {root}")
    if args.apply:
        print(f"Mode: APPLY; the WAV files go to {originals}")
    else:
        print("Mode: DRY-RUN (nothing is changed)")
        print(f"With --apply the WAV files go to {originals}")
        if not FFMPEG:
            print(
                "ffmpeg not found here: for --apply run the script in the app's "
                "container (see the top of this file) or set FFMPEG to its path"
            )
    print(f"Found {len(files)} .wav file(s), {size_text(total)}")
    if not files:
        return 0

    if not args.apply:
        print()
        if args.list:
            for wav in files:
                print(f"  [would convert] {os.path.relpath(wav, root)}")
            print()
        preview(files, root)
        return 0

    counts = dict.fromkeys(OUTCOMES, 0)
    wav_bytes = flac_bytes = 0
    for n, wav in enumerate(files, 1):
        size = os.path.getsize(wav)
        outcome, reason = convert(wav, base, originals)
        counts[outcome] += 1
        if outcome == CONVERTED:
            wav_bytes += size
            flac_bytes += os.path.getsize(os.path.splitext(wav)[0] + ".flac")
        if args.list or outcome in EXPLANATIONS:
            line = f"  [{outcome}] {os.path.relpath(wav, root)}"
            print(line + (f": {reason}" if reason else ""), flush=True)
        if n % PROGRESS_EVERY == 0 and n < len(files):
            print(f"  ... {n}/{len(files)} done", flush=True)

    print("\nSummary: " + ", ".join(f"{name} {counts[name]}" for name in OUTCOMES))
    for name, text in EXPLANATIONS.items():
        if counts[name]:
            print(f"  {name}: {text}")
    if counts[CONVERTED]:
        print(f"  {size_text(wav_bytes)} of WAV is now {size_text(flac_bytes)} of FLAC")
    if counts[CONVERTED] or counts[ALREADY_CONVERTED]:
        print(
            f"  The WAV files are in {originals} (moves.tsv lists every move).\n"
            "  Scan the libraries in Plex and empty its trash."
        )
    return 1 if counts[FAILED] else 0


if __name__ == "__main__":
    raise SystemExit(main())
