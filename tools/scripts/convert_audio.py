#!/usr/bin/env python3
"""
convert_audio.py - Convert .wav and .m4a files to the formats the app handles.

The app and the other scripts handle .flac and .mp3 only. A .wav or .m4a is not
in the MusicBrainz id index, sanitize_tracks.py skips it, and the app cannot
store a recording id in it. What each file becomes:

    .wav                    ->  .flac   the same audio, checked
    .m4a, lossless (ALAC)   ->  .flac   the same audio, checked
    .m4a, lossy (AAC)       ->  .mp3    encoded again, at the quality the app
                                        downloads MP3 files in; a FLAC of a
                                        lossy file would only be bigger

For every such file below --root:

  1. ffmpeg encodes it to a temporary file in the same folder;
  2. the result is checked. For a .flac both files are decoded and compared
     (MD5 of the audio): only an identical result counts, so a WAV FLAC cannot
     hold exactly (32-bit or floating point samples) is left as it is and
     listed. An .mp3 must be as long as its source, within a second;
  3. the tags mutagen can read (the ID3 tag of a WAV, the tags of an M4A: title,
     artist, album, track number, MusicBrainz ids, cover) are written to the
     new file under the names the app uses. A WAV without an ID3 tag keeps the
     tags ffmpeg reads from it (RIFF INFO);
  4. the new file takes the source's name with the new extension, its
     permissions and its owner;
  5. the source is moved to _wav_originals/ or _m4a_originals/ in the music
     folder, at the path it had, and the move is written to moves.tsv there.

Nothing is deleted. A file goes back by moving it from the 'to' column of
moves.tsv to the 'from' column and deleting the converted file.

A file that already has its target next to it (Song.flac for Song.wav) is not
encoded again. When the two pass the same check (an earlier run was
interrupted) the source is moved aside; otherwise both are left alone and
listed. An .m4a with another codec than ALAC or AAC is left alone and listed.

Folders whose name starts with "_" or "." (_quarantine, _review,
_wav_originals) and NAS system folders are never entered.

Needs ffmpeg and mutagen. Set MUSIC_PATH even when --root is one playlist
folder: the originals must land in the music folder, outside the Plex
libraries, or Plex keeps listing them. The app's container has all of it:

    docker exec -i <container> python3 /app/tools/scripts/convert_audio.py

A copy of this file on the host can also be fed to the container, so nothing
has to be installed on the host (options go after the dash):

    docker exec -i <container> python3 - --apply < convert_audio.py

Usage:
    python3 convert_audio.py                  # dry run: counts per folder
    python3 convert_audio.py --list           # dry run: every file
    python3 convert_audio.py --apply          # convert
    python3 convert_audio.py --root "$MUSIC_PATH/Breaks" --apply   # one folder

Afterwards scan the libraries in Plex and empty its trash, so Plex lists the
new files instead of the ones that are gone.

Environment variables:
    MUSIC_PATH - the music folder; default for --root, and where the
                 originals folders are created
    FFMPEG     - path of ffmpeg, when it is not on PATH
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import subprocess
import time

import mutagen
from mutagen import MutagenError
from mutagen.easyid3 import EasyID3
from mutagen.easymp4 import EasyMP4Tags
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, PictureType
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover
from mutagen.wave import WAVE

SOURCE_EXTS = (".wav", ".m4a")
# What ffmpeg is asked for, per target. The MP3 setting is the one the app
# downloads with (yt-dlp --audio-quality 0).
ENCODER_ARGS = {
    ".flac": ("-c:a", "flac", "-f", "flac"),
    ".mp3": ("-c:a", "libmp3lame", "-q:a", "0", "-f", "mp3"),
}
LENGTH_TOLERANCE = 1.0  # seconds an .mp3 may differ in length from its source
# NAS system folders. Folders starting with "." or "_" are skipped too, as the app's
# own id index does: _quarantine, _review, _wav_originals, .stversions.
SKIP_DIRS = {"@eaDir", "#recycle"}
FFMPEG = os.environ.get("FFMPEG", "").strip() or shutil.which("ffmpeg") or ""
FFMPEG_TIMEOUT = 900  # seconds for one ffmpeg run
PROGRESS_EVERY = 10  # files between two progress lines
MAX_FOLDER_ROWS = 20  # rows of the dry run's table

CONVERTED = "converted"
ALREADY_CONVERTED = "already converted"
NAME_TAKEN = "name taken"
NOT_THE_SAME = "not the same"
OTHER_CODEC = "other codec"
FAILED = "failed"
OUTCOMES = (
    CONVERTED,
    ALREADY_CONVERTED,
    NAME_TAKEN,
    NOT_THE_SAME,
    OTHER_CODEC,
    FAILED,
)
EXPLANATIONS = {
    NAME_TAKEN: "a file with the target's name and other audio is next to the "
    "source: listen to both and remove one",
    NOT_THE_SAME: "the new file did not pass the check (FLAC cannot hold 32-bit "
    "or floating point samples exactly): left as they are",
    OTHER_CODEC: "an .m4a that is neither ALAC nor AAC: left as it is",
    FAILED: "see the reason on each line",
}


def originals_folder(source: str) -> str:
    """_wav_originals for a .wav, _m4a_originals for an .m4a."""
    return f"_{os.path.splitext(source)[1][1:].lower()}_originals"


def source_files(root: str, skip: str) -> list[str]:
    """Every .wav and .m4a below root, outside the folders that are never entered."""
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d
            for d in dirnames
            if not d.startswith((".", "_"))
            and d not in SKIP_DIRS
            and os.path.join(dirpath, d) != skip
        ]
        files += [
            os.path.join(dirpath, name)
            for name in filenames
            if name.lower().endswith(SOURCE_EXTS) and not name.startswith(".")
        ]
    return sorted(files)


def target_path(source: str) -> str:
    """Where a source file's converted copy goes: the same name with .flac when
    the audio is lossless (a WAV, an ALAC .m4a), with .mp3 when it is lossy (an
    AAC .m4a). "" for an .m4a that cannot be read or holds another codec."""
    stem, ext = os.path.splitext(source)
    if ext.lower() == ".wav":
        return stem + ".flac"
    try:
        codec = MP4(source).info.codec
    except (MutagenError, OSError):
        return ""
    if codec == "alac":
        return stem + ".flac"
    return stem + ".mp3" if codec.startswith("mp4a") else ""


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


def encode(source: str, part: str, ext: str) -> str:
    """Encode source into the file part, as a .flac or an .mp3 (ext). Returns ""
    when it worked, else the reason. An .m4a's tags are left out here and
    written by write_tags: ffmpeg would add the container's own fields
    (major_brand, compatible_brands) to them."""
    tags = () if source.lower().endswith(".wav") else ("-map_metadata", "-1")
    ok, output = run_ffmpeg(
        "-y", "-i", source, "-map", "0:a:0", *tags, *ENCODER_ARGS[ext], part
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


def audio_length(path: str) -> float:
    """Length of an audio file in seconds, 0 when it cannot be read."""
    try:
        audio = mutagen.File(path)
    except (MutagenError, OSError):
        return 0.0
    return float(getattr(getattr(audio, "info", None), "length", 0) or 0)


def same_audio(source: str, converted: str, ext: str) -> bool:
    """The check a converted file must pass: a .flac decodes to exactly the
    source's samples, an .mp3 is as long as its source."""
    if ext == ".flac":
        md5 = audio_md5(source)
        return bool(md5) and md5 == audio_md5(converted)
    length = audio_length(source)
    return bool(length) and abs(length - audio_length(converted)) <= LENGTH_TOLERANCE


def cover(kind: int, mime: str, desc: str, data: bytes) -> Picture:
    picture = Picture()
    picture.type, picture.mime, picture.desc, picture.data = kind, mime, desc, data
    return picture


def read_tags(source: str) -> tuple[dict[str, list[str]], list[Picture]]:
    """A source file's tags under mutagen's plain names (title, artist,
    musicbrainz_trackid, ...), which are the names the app uses, and its
    covers. Both empty when the file has no tags mutagen can read."""
    try:
        if source.lower().endswith(".wav"):
            raw, getters = WAVE(source).tags, EasyID3.Get
            covers = [
                cover(frame.type, frame.mime, frame.desc, frame.data)
                for frame in (raw.getall("APIC") if raw else [])
            ]
        else:
            raw, getters = MP4(source).tags, EasyMP4Tags.Get
            png = MP4Cover.FORMAT_PNG
            covers = [
                cover(
                    PictureType.COVER_FRONT,
                    "image/png" if image.imageformat == png else "image/jpeg",
                    "",
                    bytes(image),
                )
                for image in (raw.get("covr", []) if raw else [])
            ]
    except (MutagenError, OSError):
        return {}, []
    tags = {}
    for key, getter in getters.items() if raw else ():
        if "*" in key:  # performer:<role>, replaygain_<name>_gain
            continue
        try:
            values = [str(value) for value in getter(raw, key)]
        except (KeyError, ValueError):  # no such tag, or one that cannot be decoded
            continue
        values = [value for value in values if value.strip()]
        if values:
            tags[key] = values
    return tags, covers


def write_tags(
    path: str, ext: str, tags: dict[str, list[str]], covers: list[Picture]
) -> None:
    """Replace the tags of a new .flac or .mp3 (ext) by these tags and covers."""
    if ext == ".flac":
        audio = FLAC(path)
        if audio.tags is None:
            audio.add_tags()
        audio.tags.clear()  # what ffmpeg made of the same tags, under its own names
        for key, values in tags.items():
            audio[key] = values
        # the sources write "10/16" in one tag, FLAC uses one tag for each number
        for key, total in (("tracknumber", "tracktotal"), ("discnumber", "disctotal")):
            number, _, count = tags.get(key, [""])[0].partition("/")
            if count:
                audio[key], audio[total] = [number], [count]
        audio.clear_pictures()
        for picture in covers:
            audio.add_picture(picture)
    else:
        audio = MP3(path)
        if audio.tags is None:
            audio.add_tags()
        audio.tags.clear()
        for key, values in tags.items():
            setter = EasyID3.Set.get(key)  # comment and description have none
            with contextlib.suppress(KeyError, ValueError):  # a value ID3 refuses
                if setter:
                    setter(audio.tags, key, values)
        for picture in covers:
            audio.tags.add(
                APIC(
                    encoding=3,
                    mime=picture.mime,
                    type=picture.type,
                    desc=picture.desc,
                    data=picture.data,
                )
            )
    audio.save()


def copy_owner_and_mode(src: str, dst: str) -> None:
    """Give dst the permissions of src and, when this user may, its owner."""
    shutil.copymode(src, dst)
    st = os.stat(src)
    with contextlib.suppress(OSError):  # only root may give a file away
        os.chown(dst, st.st_uid, st.st_gid)


def move_aside(source: str, base: str, originals: str) -> str:
    """Move a source file below originals, at its path below base. Never
    overwrites. Returns the new path."""
    dst = os.path.join(originals, os.path.relpath(source, base))
    stem, ext = os.path.splitext(dst)
    n = 2
    while os.path.exists(dst):
        dst = f"{stem} ({n}){ext}"
        n += 1
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(source, dst)
    return dst


def log_move(originals: str, source: str, moved: str, target: str) -> None:
    path = os.path.join(originals, "moves.tsv")
    new = not os.path.exists(path)
    # surrogateescape: a file name that is not UTF-8 is logged byte for byte
    with open(path, "a", encoding="utf-8", errors="surrogateescape") as log:
        if new:
            log.write("date\tfrom\tto\treplaced by\n")
        when = time.strftime("%d%m%Y %H:%M:%S")
        log.write("\t".join((when, source, moved, target)) + "\n")


def set_aside(
    source: str, target: str, base: str, originals: str, done: str
) -> tuple[str, str]:
    """Move the source of a finished conversion aside and log it. Returns
    (done, "") or, when the move fails, (FAILED, the reason)."""
    try:
        log_move(originals, source, move_aside(source, base, originals), target)
    except OSError as exc:
        return FAILED, f"the new file is in place, but the source did not move: {exc}"
    return done, ""


def convert(source: str, target: str, base: str, originals: str) -> tuple[str, str]:
    """
    Convert one file into target (see target_path). Returns (outcome, reason):
      CONVERTED          the new file is in place and the source in originals
      ALREADY_CONVERTED  the target was there and passes the check: only the
                         source moved
      NAME_TAKEN         a file with the target's name and other audio is there:
                         nothing touched
      NOT_THE_SAME       the new file did not pass the check: nothing touched
      OTHER_CODEC        an .m4a that is neither ALAC nor AAC: nothing touched
      FAILED             ffmpeg or the file system refused: reason says why
    """
    if not target:
        return OTHER_CODEC, ""
    ext = os.path.splitext(target)[1]
    if os.path.exists(target):
        if not same_audio(source, target, ext):
            return NAME_TAKEN, ""
        return set_aside(source, target, base, originals, ALREADY_CONVERTED)

    part = target + ".part"  # one name per song: a rerun overwrites a killed run's file
    try:
        error = encode(source, part, ext)
        if error:
            return FAILED, error
        if not same_audio(source, part, ext):
            return NOT_THE_SAME, ""
        tags, covers = read_tags(source)
        if tags or covers:
            write_tags(part, ext, tags, covers)
        copy_owner_and_mode(source, part)
        os.replace(part, target)  # the new file appears complete or not at all
    except (MutagenError, OSError) as exc:
        return FAILED, str(exc)
    finally:
        with contextlib.suppress(OSError):
            os.remove(part)
    return set_aside(source, target, base, originals, CONVERTED)


def size_text(size: int) -> str:
    return f"{size / 1e9:.2f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def preview(files: list[str], root: str) -> None:
    """The dry run: counts per folder, and the files that need a look."""
    folders: dict[str, list[int]] = {}
    to = {".flac": 0, ".mp3": 0}
    tagged = with_id = 0
    name_taken, other_codec = [], []
    for source in files:
        rel = os.path.relpath(source, root)
        top = rel.split(os.sep)[0] if os.sep in rel else "."
        row = folders.setdefault(top, [0, 0])
        row[0] += 1
        row[1] += os.path.getsize(source)
        tags, _covers = read_tags(source)
        tagged += bool(tags)
        with_id += "musicbrainz_trackid" in tags
        target = target_path(source)
        if not target:
            other_codec.append(rel)
        elif os.path.exists(target):
            name_taken.append(rel)
        else:
            to[os.path.splitext(target)[1]] += 1

    print(f"  {'files':>5}  {'size':>9}  folder")
    rows = sorted(folders.items())
    for top, (count, size) in rows[:MAX_FOLDER_ROWS]:
        print(f"  {count:>5}  {size_text(size):>9}  {top}")
    if len(rows) > MAX_FOLDER_ROWS:
        print(f"  ... and {len(rows) - MAX_FOLDER_ROWS} more folder(s)")
    if name_taken:
        print(
            "\nAlready have their target next to them (checked with --apply: the "
            "same audio moves the source aside, other audio leaves both):"
        )
        for rel in name_taken:
            print(f"  {rel}")
    if other_codec:
        print(f"\nLeft alone, {EXPLANATIONS[OTHER_CODEC]}:")
        for rel in other_codec:
            print(f"  {rel}")
    print(
        f"\nSummary: would convert {to['.flac'] + to['.mp3']} "
        f"({to['.flac']} to .flac, {to['.mp3']} to .mp3), "
        f"have their target next to them {len(name_taken)}, "
        f"other codec {len(other_codec)}, "
        f"carry tags {tagged} (a MusicBrainz id {with_id})"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert .wav and .m4a files to .flac or .mp3."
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
        help="Where the sources go (default: _wav_originals/ and _m4a_originals/ "
        "in $MUSIC_PATH, or in --root when MUSIC_PATH is not set or does not "
        "hold --root).",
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
    fixed = os.path.abspath(args.originals) if args.originals else ""

    def originals_of(source: str) -> str:
        return fixed or os.path.join(base, originals_folder(source))

    files = source_files(root, fixed)
    total = sum(os.path.getsize(source) for source in files)
    kinds = ", ".join(
        f"{sum(f.lower().endswith(ext) for f in files)} {ext}" for ext in SOURCE_EXTS
    )
    where = " and ".join(sorted({originals_of(f) for f in files}))
    print(f"Folder: {root}")
    print(f"Mode: {'APPLY' if args.apply else 'DRY-RUN (nothing is changed)'}")
    print(f"Found {len(files)} file(s), {size_text(total)}: {kinds}")
    if not files:
        return 0
    print(f"The sources {'go' if args.apply else 'would go'} to {where}")

    if not args.apply:
        if not FFMPEG:
            print(
                "ffmpeg not found here: for --apply run the script in the app's "
                "container (see the top of this file) or set FFMPEG to its path"
            )
        print()
        if args.list:
            for source in files:
                print(f"  [would convert] {os.path.relpath(source, root)}")
            print()
        preview(files, root)
        return 0

    counts = dict.fromkeys(OUTCOMES, 0)
    before = after = 0
    for n, source in enumerate(files, 1):
        size = os.path.getsize(source)
        target = target_path(source)
        outcome, reason = convert(source, target, base, originals_of(source))
        counts[outcome] += 1
        if outcome == CONVERTED:
            before += size
            after += os.path.getsize(target)
        if args.list or outcome in EXPLANATIONS:
            line = f"  [{outcome}] {os.path.relpath(source, root)}"
            print(line + (f": {reason}" if reason else ""), flush=True)
        if n % PROGRESS_EVERY == 0 and n < len(files):
            print(f"  ... {n}/{len(files)} done", flush=True)

    print("\nSummary: " + ", ".join(f"{name} {counts[name]}" for name in OUTCOMES))
    for name, text in EXPLANATIONS.items():
        if counts[name]:
            print(f"  {name}: {text}")
    if counts[CONVERTED]:
        print(f"  {size_text(before)} is now {size_text(after)}")
    if counts[CONVERTED] or counts[ALREADY_CONVERTED]:
        print(
            "  moves.tsv in the originals folder lists every move.\n"
            "  Scan the libraries in Plex and empty its trash."
        )
    return 1 if counts[FAILED] else 0


if __name__ == "__main__":
    raise SystemExit(main())
