#!/usr/bin/env python3
"""
sanitize_tracks.py - Clean up yt-dlp metadata / naming junk in the music library.

1. Walks the music folder and every subfolder looking for audio files (.flac/.mp3).
2. Only proposes a change when a trigger word (default "vevo"/"rhino") is found
   - case-insensitively - in the file NAME or embedded METADATA.
3. Strips a configurable list of junk words ("official video", "official audio",
   "vevo", "rhino", ...) from the names "with nothing".
4. Re-pulls canonical metadata (artist/title/album) from MusicBrainz - the same
   database ListenBrainz references - so tags come from the source, and writes
   the MusicBrainz recording / artist / release-group ids into the tags so Plex
   and other tools can match the file exactly.
5. When a track appears on several releases, lets you choose album vs single.
6. Lets you choose the folder structure, and normalises file/folder names with no
   special characters (AC/DC -> ACDC, rain_dead -> Rain Dead).

Usage:
    python3 sanitize_tracks.py                     # dry-run, interactive
    python3 sanitize_tracks.py --apply             # move + retag
    python3 sanitize_tracks.py --apply --yes       # auto-confirm (still asks albums)
    python3 sanitize_tracks.py --yolo              # no questions at all: apply, auto-confirm,
                                                   # pick the earliest studio album, default layout
    python3 sanitize_tracks.py --structure artist
    python3 sanitize_tracks.py --root /path/to/music  # or set MUSIC_PATH

Requires: mutagen, requests.
"""

import argparse
import json
import logging
import os
import re
import shlex
import unicodedata
import shutil
import sys
import time

import mutagen
import mutagen.easyid3
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import acoustid_client as acoustid  # fingerprints first, names second
except ImportError:  # acoustid_client.py not copied along: names only
    acoustid = None

# ---------------------------------------------------------------------------
# CONFIG - edit these to taste
# ---------------------------------------------------------------------------

# Only propose cleanup when one of these words appears in name or metadata.
# "youtube"/"youtu.be" catch any file that still has the YouTube URL in its
# purl/description/synopsis tags (yt-dlp leaves it there on every download).
TRIGGER_WORDS = [
    "vevo",
    "rhino",
    "official video",
    "official audio",
    "official lyric video",
    "official hd video",
    "official teaser video",
    "official trailer video",
    "youtube",
    "youtu.be",
    "Pt. 1",
    "Pt. 2",
    "Pt. 3"
]

# Words/phrases stripped "with nothing" from titles/artists/albums.
# Longer phrases are matched first automatically.
STRIP_WORDS = [
    "official music video",
    "official lyric video",
    "official audio video",
    "official hd video",
    "official teaser video",
    "official trailer video",
    "official video",
    "official audio",
    "lyric video",
    "music video",
    "vevo",
    "rhino",
    "deluxe",
    "remastered",
    "bonus track",
    "bonus tracks",
    "deluxe edition",
    "remastered edition",
    "original",
    "original edition"
]

AUDIO_EXTS = (".flac", ".mp3")

# Tags that hold YouTube junk (video description / URL) and are cleared on save.
YOUTUBE_JUNK_TAGS = ("comment", "description", "synopsis", "purl")

# Only these tags are searched for trigger words: the ones yt-dlp fills in.
# Tags such as "organization" (the record label, e.g. "Rhino") or "copyright"
# are legitimate and would re-trigger a clean file on every run.
TRIGGER_TAGS = ("title", "artist", "albumartist", "album") + YOUTUBE_JUNK_TAGS

MUSICBRAINZ_API = "https://musicbrainz.org/ws/2"
USER_AGENT = "plex-track-manager-sanitizer/1.0 (https://github.com/NyanCod3r/Plex-Track-Manager)"
MB_RATE_LIMIT = 1.0  # seconds between MusicBrainz requests
MB_MAX_ATTEMPTS = 8  # tries per request while MusicBrainz answers 503 "busy"
MB_MAX_RETRY_WAIT = 10  # seconds; Retry-After is honoured up to this
MB_MAX_CONSECUTIVE_FAILURES = 3  # stop the run when MusicBrainz is down, instead of skipping every file slowly

# Folder structures (relative to the playlist folder the track is in):
FOLDER_STRUCTURES = {
    "artist_album": "Artist/Album/Artist - Title.ext",
    "artist": "Artist/Artist - Title.ext",
    "flat": "Artist - Title.ext",
}

log = logging.getLogger("sanitize")

# MusicBrainz's placeholders: a recording titled or credited like this is no song
# ("Various Artists" by MYTK is a recording on MusicBrainz), so it is never a
# match, by name or by sound. Identical to acoustid_client (parity test).
PLACEHOLDER_ARTIST_IDS = frozenset({
    "89ad4ac3-39f7-470e-963a-56509c546377",  # Various Artists
    "125ec42a-7229-4250-afc5-e057484327fe",  # [unknown]
})
_PLACEHOLDER_KEYS = frozenset({"variousartists", "variousartist", "unknownartist"})
_SPECIAL_PURPOSE = frozenset({"[unknown]", "[anonymous]", "[no artist]", "[traditional]", "[data]", "[dialogue]"})

# Before a file's artist, title or recording id is changed, what it was is kept
# in this tag (newest last, up to PREVIOUS_KEEP entries), and every applied
# change is appended to CHANGE_LOG_NAME in the music root (or $SANITIZE_LOG),
# so what a run did can be read afterwards and a wrong change undone.
PREVIOUS_TAG = "ptm_previous"
PREVIOUS_KEEP = 5
CHANGE_LOG_NAME = ".ptm_changes.jsonl"
try:
    mutagen.easyid3.EasyID3.RegisterTXXXKey(PREVIOUS_TAG, "PTM_PREVIOUS")
except Exception:  # noqa: BLE001 - already registered
    pass


def is_placeholder(name):
    """
    True for a name that stands for "no real artist or song": "Various Artists",
    Plex's "Unknown Artist", or one of MusicBrainz's special-purpose artists
    ("[unknown]", "[anonymous]", "[no artist]", "[traditional]", "[data]",
    "[dialogue]"). Other bracketed names are real: "[dunkelbunt]", "[silence]".
    Identical in result to acoustid_client.is_placeholder (parity test).
    """
    text = unicodedata.normalize("NFKC", str(name or "")).strip()
    if not text:
        return False
    key = re.sub(r"[\W_]+", "", text.casefold()) or text.casefold().strip()
    return text.casefold() in _SPECIAL_PURPOSE or key in _PLACEHOLDER_KEYS


def _placeholder_recording(rec):
    """A MusicBrainz recording that is no real song: titled or credited like a placeholder."""
    if is_placeholder(rec.get("title") or ""):
        return True
    for credit in rec.get("artist-credit") or []:
        if isinstance(credit, dict):
            artist = credit.get("artist") or {}
            if is_placeholder(credit.get("name") or "") or is_placeholder(artist.get("name") or "") \
                    or artist.get("id") in PLACEHOLDER_ARTIST_IDS:
                return True
    return False


def setup_logging(verbose=False):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(levelname)s: %(message)s",
    )


def ask(prompt, default=None):
    """Prompt the user and return the answer (or the default on empty/EOF input)."""
    sys.stdout.write(prompt)
    sys.stdout.flush()
    try:
        raw = input()
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    return raw.strip() if raw.strip() else default


def _smart_title(word):
    """Capitalise a word but preserve all-caps acronyms (ACDC, ABBA, ...).
    The first letter is capitalised even behind punctuation: "(tories" -> "(Tories"."""
    if not word:
        return word
    if word.isupper():
        return word
    m = re.match(r"[^\w]*([^\W\d_])", word)  # first letter, behind punctuation only; "2nd" stays "2nd"
    if not m:
        return word[:1] + word[1:].lower()
    i = m.start(1)
    return word[:i] + word[i].upper() + word[i + 1:].lower()


def sanitize_name(name):
    """
    Make a name safe for a file/folder, with no special characters.
    - "_" becomes a space     -> "rain_dead" -> "Rain Dead"
    - "/" and "\\" are removed -> "AC/DC"    -> "ACDC"
    - "&" "@" "#" "%" are spelled out, "!" is removed
    - other invalid characters are removed and words are title-cased.
    Must stay identical to plex_utils.sanitizeFilename (tests check this).
    """
    if not name:
        return ""
    name = str(name).strip()
    name = name.replace("_", " ")
    name = name.replace("&", "and")
    name = name.replace("@", "at")
    name = name.replace("#", "number")
    name = name.replace("%", "percent")
    name = name.replace("!", "")
    name = name.replace("/", "").replace("\\", "")
    for ch in '<>:"|?*':
        name = name.replace(ch, "")
    words = re.split(r"\s+", name)
    return " ".join(_smart_title(w) for w in words if w)


# A trailing qualifier made only of these words names no other recording:
# "Take Me Into Your Skin - Mix", "Song (Original Mix)", "Song (Album Version)"
# are the plain track. "Club Mix", "Radio Edit", "Remix" are not and stay.
# Identical in app and sanitizer (parity test).
FILLER_WORDS = frozenset({"original", "mix", "version", "album", "official", "audio", "video",
                          "hd", "hq", "full", "lyrics", "edition"})
_QUALIFIER_RE = re.compile(r"^(.*\S)\s*(?:[\(\[]([^\)\]]*)[\)\]]|\s-\s([^-\(\)\[\]]*))\s*$")


def drop_filler_qualifier(title):
    """'Take Me Into Your Skin - Mix' -> 'Take Me Into Your Skin'; 'Song - Club Mix' unchanged."""
    text = str(title or "").strip()
    for _ in range(2):
        m = _QUALIFIER_RE.search(text)
        if not m:
            break
        qualifier = m.group(2) if m.group(2) is not None else (m.group(3) or "")
        words = re.findall(r"[a-z0-9]+", qualifier.lower())
        if not words or not all(w in FILLER_WORDS for w in words) or not m.group(1).strip(" -"):
            break
        text = m.group(1).strip(" -")
    return text


# A trailing qualifier that is a featured-artist or producer credit, not a variant.
_CREDIT_QUALIFIER_RE = re.compile(r"^\s*(?:feat\.?|ft\.?|featuring|with|prod\.?(?:\s+by)?)\b", re.IGNORECASE)


def title_candidates(title):
    """
    The asked title, then the title with its trailing qualifiers dropped one
    at a time, each with the list of qualifiers dropped so far:
    'Puercos (Pigs) - Spanish Version' -> [('Puercos (Pigs) - Spanish Version', []),
    ('Puercos (Pigs)', ['Spanish Version']), ('Puercos', ['Spanish Version', 'Pigs'])].
    Identical in app and sanitizer (parity test).
    """
    text = str(title or "").strip()
    out = [(text, [])]
    dropped = []
    for _ in range(3):
        m = _QUALIFIER_RE.search(text)
        if not m:
            break
        qualifier = (m.group(2) if m.group(2) is not None else (m.group(3) or "")).strip()
        base = m.group(1).strip(" -")
        if not base or not qualifier:
            break
        dropped = dropped + [qualifier]
        text = base
        out.append((text, dropped))
    return out


def qualifier_explained(qualifier, rec):
    """
    True when the words dropped from the asked title do not point at another
    recording than this hit: a featured-artist credit, filler words only, or
    words the hit's own title or disambiguation carries ("Pigs", "Spanish"
    both appear in 'spanish edit of "Pigs"'). "Club Mix", "Radio Edit" and
    the like are explained by nothing and so never match the plain song.
    """
    if _CREDIT_QUALIFIER_RE.search(qualifier or ""):
        return True
    words = [w for w in re.findall(r"[a-z0-9]+", str(qualifier or "").lower()) if w not in FILLER_WORDS]
    if not words:
        return True
    carried = set(re.findall(r"[a-z0-9]+", f"{rec.get('title') or ''} {rec.get('disambiguation') or ''}".lower()))
    return any(len(w) >= 3 and w in carried for w in words)


def strip_words(text):
    """Remove YouTube junk words/phrases from a name and clean up leftovers.

    A phrase ("official video", "lyric video") is junk wherever it stands. A
    single word ("remastered", "deluxe", "vevo", "rhino") is junk only inside a
    bracketed group ("Vol. 4 (2009 Remastered Version)" -> "Vol. 4"), at the end
    of the name ("Song - Remastered" -> "Song") or glued to a channel name
    ("KyussVEVO" -> "Kyuss"): never from inside a title. "Original Sin",
    "Rhino Bucket" and "The Originals" are names, not junk.
    """
    if not text:
        return text
    text = str(text)
    for word in sorted(STRIP_WORDS, key=len, reverse=True):
        w = r"\b" + re.escape(word) + r"\b"
        # a bracketed group that contains a junk word goes entirely
        text = re.sub(r"\s*[\(\[][^\)\]]*" + w + r"[^\)\]]*[\)\]]", "", text, flags=re.IGNORECASE)
        if " " in word:
            text = re.sub(w, "", text, flags=re.IGNORECASE)
        else:
            text = re.sub(r"\s+" + w + r"\s*$", "", text, flags=re.IGNORECASE)  # a word alone is a name
    text = re.sub(r"(?<=\w)vevo\b", "", text, flags=re.IGNORECASE)  # channel suffix: "KyussVEVO"
    text = re.sub(r"[\(\[]\s*[\)\]]", "", text)
    text = re.sub(r"\s*-\s*$", "", text)
    text = re.sub(r"^\s*-\s*", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text
    text = str(text)
    for word in sorted(STRIP_WORDS, key=len, reverse=True):
        # a bracketed group that contains a junk word goes entirely: "Vol. 4 (2009 Remastered Version)" -> "Vol. 4"
        text = re.sub(r"\s*[\(\[][^\)\]]*" + re.escape(word) + r"[^\)\]]*[\)\]]", "", text, flags=re.IGNORECASE)
        text = re.sub(re.escape(word), "", text, flags=re.IGNORECASE)
    text = re.sub(r"[\(\[]\s*[\)\]]", "", text)
    text = re.sub(r"\s*-\s*$", "", text)
    text = re.sub(r"^\s*-\s*", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


# Album names that are not a real album. These are auto-corrected to "Single"
# (so the folder becomes Artist/Single/...) without asking.
SINGLE_ALIASES = {
    "standalone recordings",
    "standalone recording",
    "non-album tracks",
    "non-album track",
    "unknown album",
    "unknownalbum",
}


def normalize_album(album):
    """Return 'Single' when the album is missing or a known placeholder (rule M9).
    Must stay identical to plex_utils.normalize_album (tests check this)."""
    if not album:
        return "Single"
    key = str(album).strip().strip("[]").strip().lower()
    if key in SINGLE_ALIASES:
        return "Single"
    return str(album).strip()


_COMMON_WORDS = {
    "the", "a", "an", "and", "of", "in", "on", "at", "to", "for",
    "is", "are", "it", "with", "feat", "ft", "vs",
}


def _significant_words(text):
    """Lowercase word tokens after stripping junk, minus common filler words."""
    words = set(re.findall(r"[^\W_]+", strip_words(text or "").lower()))
    return words - _COMMON_WORDS


def radical_mismatch(old_artist, old_title, new_artist, new_title):
    """
    True when the original artist/title share no meaningful words with the
    corrected values - a strong sign the downloaded audio is a different video
    than the requested track (e.g. a news clip instead of the song).
    """
    old_a = _significant_words(old_artist)
    old_t = _significant_words(old_title)
    new_a = _significant_words(new_artist)
    new_t = _significant_words(new_title)
    return not (old_a & new_a) and not (old_t & new_t)


# ---------------------------------------------------------------------------
# Tag reading / writing
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Live-recording detection (M16: identical in app and sanitizer)
#
# YouTube's best "Artist - Title" hit is often a concert upload. Its title says
# so: "Metallica: Orion (Turin, Italy - February 10, 2018)", "(Live at Wembley
# 1986)", "@ Wacken 2019". Such a file must not be filed and tagged as the
# studio recording.
# ---------------------------------------------------------------------------
MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
LIVE_MARKERS = [
    r"\blive\b", r"\bunplugged\b", r"\btour\b", r"\bfestival\b", r"\bconcert\b",
    r"\brehearsals?\b", r"\bsoundcheck\b", r"\bbootleg\b",
    # "February 10, 2018" / "10 February 2018"
    r"\b" + MONTHS + r"\s+\d{1,2}(?:st|nd|rd|th)?,?\s+(?:19|20)\d{2}\b",
    r"\b\d{1,2}(?:st|nd|rd|th)?\s+" + MONTHS + r",?\s+(?:19|20)\d{2}\b",
    # 10/02/2018, 10.02.18, 2018-02-10
    r"\b\d{1,2}[./-]\d{1,2}[./-](?:\d{2}|(?:19|20)\d{2})\b",
    r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b",
    # "(Turin, Italy - ...2018)" / "@ Wacken 2019": a place plus a year
    r"[\(\[][^\)\]]*,\s*[A-Za-z .]+\s*[-\u2013|][^\)\]]*(?:19|20)\d{2}[^\)\]]*[\)\]]",
    r"@\s*[A-Za-z][^()\[\]]*(?:19|20)\d{2}",
]
_LIVE_RE = re.compile("|".join(LIVE_MARKERS), re.IGNORECASE)


def looks_live(text, expected_title=""):
    """
    True when text (a YouTube or tag title) describes a live recording while
    the track asked for is not itself a live track ("Live Wire" stays fine).
    """
    if not text or not _LIVE_RE.search(str(text)):
        return False
    if expected_title and _LIVE_RE.search(str(expected_title)):
        return False
    return True


def read_tags(path):
    try:
        audio = mutagen.File(path, easy=True)
    except Exception as exc:
        log.warning("Could not read '%s': %s", path, exc)
        return None
    if audio is None:
        return {}
    tags = {}
    try:
        for key in audio.keys():
            tags[key] = audio.get(key, [])
    except Exception:
        for key in ("title", "artist", "album", "albumartist", "comment", "description"):
            try:
                tags[key] = audio.get(key, [])
            except Exception:
                pass
    return tags


def _first_tag(audio, key):
    try:
        return str((audio.get(key) or [""])[0])
    except Exception:  # noqa: BLE001
        return ""


def _remember_previous(path, audio, artist, title, mb_ids):
    """Keep what the file was in PREVIOUS_TAG when its artist, title or recording id is about to change."""
    old = {"artist": _first_tag(audio, "artist"), "title": _first_tag(audio, "title"),
           "album": _first_tag(audio, "album"), "albumartist": _first_tag(audio, "albumartist"),
           "mbid": _first_tag(audio, "musicbrainz_trackid")}
    new_mbid = (mb_ids or {}).get("musicbrainz_trackid") or old["mbid"]
    if (old["artist"], old["title"], old["mbid"]) == (artist, title, new_mbid) or not any(old.values()):
        return
    old["file"] = "/".join(os.path.normpath(path).split(os.sep)[-3:])  # the old artist/album folders and name
    old["date"] = time.strftime("%Y-%m-%d %H:%M")
    try:
        history = [str(v) for v in (audio.get(PREVIOUS_TAG) or [])]
        audio[PREVIOUS_TAG] = (history + [json.dumps(old, ensure_ascii=False, sort_keys=True)])[-PREVIOUS_KEEP:]
    except Exception as exc:  # noqa: BLE001
        log.debug("Cannot keep the previous identity of '%s': %s", path, exc)


def change_log_path(root):
    return os.environ.get("SANITIZE_LOG") or os.path.join(root, CHANGE_LOG_NAME)


def log_change(root, old_path, new_path, tags, artist, title, album, mbid, source):
    """Append one applied change to the change log (JSON lines), so a run can be reviewed and undone."""
    def first(key):
        return str((tags.get(key) or [""])[0])
    entry = {"date": time.strftime("%Y-%m-%d %H:%M:%S"), "from": old_path, "to": new_path, "source": source,
             "old": {"artist": first("artist"), "title": first("title"), "album": first("album"),
                     "mbid": first("musicbrainz_trackid")},
             "new": {"artist": artist, "title": title, "album": album, "mbid": mbid}}
    target = change_log_path(root)
    try:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as exc:
        log.warning("Could not write the change log %s: %s", target, exc)


def write_tags(path, artist, title, album, mb_ids=None):
    """Write clean tags. mb_ids: {musicbrainz_trackid, musicbrainz_artistid, musicbrainz_releasegroupid};
    only the ids that were found are written, an existing id is never blanked. What the file was
    called before is kept in PREVIOUS_TAG when its artist, title or recording id changes."""
    try:
        audio = mutagen.File(path, easy=True)
        if audio is None:
            log.warning("Unsupported file, cannot tag: '%s'", path)
            return False
        _remember_previous(path, audio, artist, title, mb_ids)
        audio["title"] = title
        audio["artist"] = artist
        audio["albumartist"] = artist
        if album:
            audio["album"] = album
        for key, value in (mb_ids or {}).items():
            if value:
                try:
                    audio[key] = value
                except Exception as exc:
                    log.debug("Cannot write %s to '%s': %s", key, path, exc)
        for key in YOUTUBE_JUNK_TAGS:
            try:
                audio.pop(key, None)
            except Exception:
                pass
        audio.save()
        return True
    except Exception as exc:
        log.warning("Failed to write tags for '%s': %s", path, exc)
        return False


# ---------------------------------------------------------------------------
# Trigger detection + query derivation
# ---------------------------------------------------------------------------


def find_triggers(path, tags):
    """Return [(word, source), ...] for every trigger word found in name or tags."""
    hits = []
    fn = os.path.basename(path).lower()
    for word in TRIGGER_WORDS:
        if word.lower() in fn:
            hits.append((word, "filename"))
    for key, values in tags.items():
        if key.lower() not in TRIGGER_TAGS:
            continue
        for value in values:
            low = str(value).lower()
            for word in TRIGGER_WORDS:
                if word.lower() in low:
                    hits.append((word, f"tag '{key}'"))
    return hits


def already_clean(path, new_path, tags, artist, title, album, mb_ids):
    """
    True when the file already carries exactly what the sanitizer would write
    and sits where it would be moved: nothing to do, whatever triggered it
    (a legit "Pt. 1" title, a label called Rhino...).
    """
    if os.path.abspath(new_path) != os.path.abspath(path):
        return False
    if any(tags.get(k) for k in YOUTUBE_JUNK_TAGS):
        return False

    def first(key):
        return (tags.get(key) or [""])[0]

    if (first("artist"), first("title"), first("albumartist")) != (artist, title, artist):
        return False
    if album and first("album") != album:
        return False
    for key, value in (mb_ids or {}).items():
        if value and first(key) != value:
            return False
    return True


_TRACK_NUMBER_RE = re.compile(r"^(?:[A-Da-d]?\d{1,2}|\d{1,2}[-.]\d{1,2})$")


def is_track_number(text):
    """'26', '01', 'A1', '1-02': a track number from a ripped album, never an artist. '311' and '207' are bands."""
    return bool(_TRACK_NUMBER_RE.match(str(text or "").strip()))


def derive_query(path, tags):
    """
    Return a (artist, title) tuple to feed MusicBrainz.
    The filename is usually already clean ("Artist - Title.ext"), so prefer it;
    a ripped album's "26 - Out Of Time.flac" is not Artist - Title, there the
    tags are used (title from the file name when the tags have none);
    otherwise fall back to the tags.
    """
    stem = os.path.splitext(os.path.basename(path))[0]
    tag_artist = strip_words((tags.get("artist") or [""])[0] or "") or strip_words((tags.get("albumartist") or [""])[0] or "")
    tag_title = strip_words((tags.get("title") or [""])[0] or "")
    if " - " in stem:
        artist, title = [part.strip() for part in stem.split(" - ", 1)]
        title = drop_filler_qualifier(strip_words(title.replace("_", " ")))
        if is_track_number(artist):
            return tag_artist, drop_filler_qualifier(tag_title) or title
        # "Original" is a junk word, so "Song - Original Mix" came out as "Song - Mix": drop such leftovers.
        return strip_words(artist.replace("_", " ")), title

    artist = strip_words((tags.get("artist") or [""])[0] or "")
    title = strip_words((tags.get("title") or [""])[0] or "")
    # Tags often contain "Artist - Title (Official Video)"; drop the artist prefix.
    if artist and title.lower().startswith(artist.lower() + " - "):
        title = title[len(artist) + 3:].strip()
    return artist, drop_filler_qualifier(title)


# ---------------------------------------------------------------------------
# MusicBrainz lookups (the canonical source ListenBrainz references)
# ---------------------------------------------------------------------------

_last_mb_request = 0.0
_last_mb_error = ""
_canonical_cache = {}


def _mb_get(path, params):
    """GET from MusicBrainz. Returns the JSON, or None after MB_MAX_ATTEMPTS
    failed attempts with the reason in _last_mb_error.

    MusicBrainz sheds load with 503 "busy" answers (X-RateLimit-Zone: global)
    even for clients that stay under 1 req/s; it says how long to wait in
    Retry-After (usually 1s). Those are honoured, with a gentle increase, so a
    shed request is simply tried again a moment later instead of waiting 30s."""
    global _last_mb_request, _last_mb_error
    _last_mb_error = ""
    for attempt in range(MB_MAX_ATTEMPTS):
        elapsed = time.time() - _last_mb_request
        if elapsed < MB_RATE_LIMIT:
            time.sleep(MB_RATE_LIMIT - elapsed)
        wait = min(1 + attempt, MB_MAX_RETRY_WAIT)
        try:
            resp = requests.get(
                f"{MUSICBRAINZ_API}{path}",
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=25,
            )
            _last_mb_request = time.time()
            if resp.status_code == 404:
                return {}
            if resp.status_code in (429, 503) or resp.status_code >= 500:
                _last_mb_error = f"HTTP {resp.status_code}, MusicBrainz busy"
                try:
                    wait = min(max(int(resp.headers.get("Retry-After", 1)), 1), MB_MAX_RETRY_WAIT) + attempt
                except ValueError:
                    pass
            else:
                resp.raise_for_status()
                return resp.json()
        except Exception as exc:
            _last_mb_request = time.time()
            _last_mb_error = str(exc)
        log.debug("MusicBrainz request failed (attempt %d/%d, %s): %s, waiting %ds",
                  attempt + 1, MB_MAX_ATTEMPTS, path, _last_mb_error, wait)
        time.sleep(wait)
    log.warning("MusicBrainz: %s after %d attempts", _last_mb_error, MB_MAX_ATTEMPTS)
    return None


def _search_recordings(query, limit=10):
    """List of recordings, [] when nothing matched, None when MusicBrainz could not be reached."""
    data = _mb_get(
        "/recording/",
        # The search endpoint ignores "inc": artist credits and releases
        # (with release groups) are part of every search result anyway.
        {"query": query, "fmt": "json", "limit": limit},
    )
    if data is None:
        return None
    return [rec for rec in data.get("recordings", []) if not _placeholder_recording(rec)]


def _first_artist_name(rec):
    ac = rec.get("artist-credit") or []
    if ac:
        return ac[0].get("name") or (ac[0].get("artist") or {}).get("name") or ""
    return ""


def _first_artist_id(rec):
    ac = rec.get("artist-credit") or []
    if ac:
        return (ac[0].get("artist") or {}).get("id") or ""
    return ""


def _release_group_key(rec_release):
    rg = rec_release.get("release-group") or {}
    return _folder_key(rg.get("title") or rec_release.get("title") or "")


_SPELLED = (("&", "and"), ("+", "and"), ("@", "at"), ("#", "number"), ("%", "percent"))


def _normalize_text(text):
    """Lowercase words only. Symbols are spelled as sanitize_name spells them in file
    names and accents are dropped, so a title matches its file, its Plex title and its
    MusicBrainz spelling ("Supa Scoopa & Mighty Scoop" is "supa scoopa and mighty scoop")."""
    text = str(text or "").lower()
    for sym, word in _SPELLED:
        text = text.replace(sym, word)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", text).strip()  # letters of any script count


# Words that mark a recording as a variant of the song, not the song itself.
_VARIANT_WORDS = re.compile(r"\b(demo|instrumental|edit|edited|mix|remix|version|rehearsal|take|outtake|acoustic|"
                            r"radio|karaoke|a cappella|acapella|alternate|rough|early)\b", re.IGNORECASE)


def _is_live_recording(rec, asked_title=""):
    """A concert recording: says so in title or disambiguation, or only exists on live releases (M16)."""
    if looks_live(rec.get("title") or "", asked_title):
        return True
    if "live" in _normalize_text(rec.get("disambiguation") or "").split():
        return True
    types = [{str(t).lower() for t in ((rel.get("release-group") or {}).get("secondary-types") or [])}
             for rel in rec.get("releases") or []]
    return bool(types) and all("live" in t for t in types)


def _recording_rank(rec, title):
    """
    How well a recording stands for *the* studio recording of title (higher is
    better): exact title, no "demo"/"edit" disambiguation, an official release
    on a plain studio album/single/EP rather than only a compilation.
    Must stay identical to listenbrainz_utils._recording_rank (parity test).
    """
    rank = 0
    rec_title = rec.get("title") or ""
    if _normalize_text(rec_title) == _normalize_text(title):
        rank += 4
    elif _VARIANT_WORDS.search(rec_title) and not _VARIANT_WORDS.search(title):
        rank -= 4
    disambiguation = rec.get("disambiguation") or ""
    if not disambiguation:
        rank += 2
    elif _VARIANT_WORDS.search(disambiguation):
        rank -= 4
    best = 0
    for rel in rec.get("releases") or []:
        if (rel.get("status") or "Official") != "Official":
            continue
        rg = rel.get("release-group") or {}
        if rg.get("primary-type") in ("Album", "Single", "EP"):
            best = max(best, 1 if rg.get("secondary-types") else 3)
    return rank + best


def _pick_recording(recs, album_hint, title=""):
    """
    The recording whose releases include the album the file is filed under;
    else the best studio recording (never a concert one, M16; the plain album
    version before demos, edits and compilation-only variants).
    """
    # A recording with exactly this title always beats a variant ("Japan" over
    # "Japan (instrumental)"), whatever release the album hint points at.
    exact = [rec for rec in recs if _normalize_text(rec.get("title") or "") == _normalize_text(title)]
    pool = exact or recs
    if album_hint:
        hint = _folder_key(_bare_album(album_hint))
        for rec in pool:
            for rel in rec.get("releases", []):
                if (rel.get("status") or "Official") == "Official" and _release_group_key(rel) == hint:
                    return rec
    studio = [rec for rec in pool if not _is_live_recording(rec, title)] or pool
    return max(studio, key=lambda rec: _recording_rank(rec, title))


_TYPE_ORDER = {"Album": 0, "Single": 1, "EP": 2}


def _collect_release_groups(recordings):
    """
    Deduped, ordered list of {album, type, date, secondary} release groups for
    the recordings, Official releases only. Release groups with a secondary type
    (Live, Compilation, Soundtrack, Remix, Demo, ...) are only offered when no
    plain studio release exists at all, so bootlegs never bury the real album.
    """
    plain, other = [], []
    seen = {}
    for rec in recordings:
        for rel in rec.get("releases", []):
            if (rel.get("status") or "Official") != "Official":
                continue
            rg = rel.get("release-group") or {}
            album = rg.get("title") or rel.get("title") or ""
            ptype = rg.get("primary-type") or ""
            secondary = rg.get("secondary-types") or []
            date = (rg.get("first-release-date") or rel.get("date") or "")[:4]
            if not album or ptype not in _TYPE_ORDER:
                continue
            if normalize_album(album) == "Single":
                album, ptype = "Single", "Single"
            key = rg.get("id") or (album.lower(), ptype)
            if key in seen:
                # search results only carry per-release dates: keep the earliest one for the group
                if date and (not seen[key]["date"] or date < seen[key]["date"]):
                    seen[key]["date"] = date
                continue
            opt = {"album": album, "type": ptype, "date": date, "secondary": secondary, "rg_id": rg.get("id") or ""}
            seen[key] = opt
            (other if secondary else plain).append(opt)
    options = plain or other
    options.sort(key=lambda o: (_TYPE_ORDER.get(o["type"], 9), o["date"] or "9999"))
    return options


# "Queen Official", "MUDDYWATERSVEVO": a channel word at the end, after a space or glued to at least five letters.
_CHANNEL_SUFFIX = re.compile(r"(?:\s+|(?<=[A-Za-z0-9]{5}))(?:vevo|official|tv|records|music|channel|topic|hd|hq)\s*$",
                             re.IGNORECASE)


def _looks_like_channel(artist):
    """Identical to the app: one long word ("MUDDYWATERSVEVO") or a channel suffix ("Queen Official")."""
    text = str(artist or "").strip()
    return bool(text) and ((" " not in text and len(_folder_key(text)) >= 8) or bool(_CHANNEL_SUFFIX.search(text)))


def _channel_artist(artist):
    """'Queen Official' -> 'Queen', 'MUDDYWATERSVEVO' -> 'MUDDYWATERS'; "" when nothing was stripped."""
    bare = _CHANNEL_SUFFIX.sub("", str(artist or "")).strip(" -_|")
    return bare if bare and bare != str(artist or "").strip() else ""


def canonical_metadata(artist, title, album_hint=""):
    """
    Resolve {artist, title, options, mbid, artist_id} from MusicBrainz (the
    database ListenBrainz references).
    Returns None when MusicBrainz knows no such recording, and {"error": why}
    when MusicBrainz could not be reached (not cached, so a later file retries).
    """
    title = drop_filler_qualifier(title)
    key = (artist.lower(), title.lower())
    if key in _canonical_cache:
        return _canonical_cache[key]

    # One search, maximum page size: a well-covered song has dozens of live
    # recordings and the studio album must not fall off the end of the page.
    recs = _search_recordings(f'recording:"{title}" AND artist:"{artist}" AND NOT secondarytype:live', limit=100)
    if recs == []:
        # Same looser fallback the app uses; keep only hits that are really this song.
        loose = _search_recordings(f"{title} {artist}", limit=100)
        if loose is None:
            recs = None
        else:
            t_key, a_key = _folder_key(title), _artist_key(artist)
            recs = [r for r in loose
                    if _folder_key(r.get("title") or "") == t_key and _artist_key(_first_artist_name(r)) == a_key]
            if recs == []:
                # "Puercos (Pigs) - Spanish Version" is MusicBrainz's "Puercos": ask for the
                # title without its qualifiers, accept a hit that explains every dropped one.
                candidates = title_candidates(title)
                if len(candidates) > 1:
                    base = _search_recordings(
                        f'recording:"{candidates[-1][0]}" AND artist:"{artist}" AND NOT secondarytype:live', limit=100)
                    if base is None:
                        recs = None
                    else:
                        for cand, dropped in candidates[1:]:
                            c_key = _folder_key(cand)
                            recs = [r for r in base
                                    if _folder_key(r.get("title") or "") == c_key
                                    and _artist_key(_first_artist_name(r)) == a_key
                                    and not _is_live_recording(r, cand)
                                    and all(qualifier_explained(q, r) for q in dropped)]
                            if recs:
                                break
            if recs == [] and _looks_like_channel(artist):
                # "Queen Official", "MUDDYWATERSVEVO": the artist tag is a YouTube
                # channel name. Same as the app: the name without its channel
                # suffix as the artist, then the title alone with the artist
                # spelled inside the channel name.
                bare = _channel_artist(artist)
                if bare:
                    recs = _search_recordings(f'recording:"{title}" AND artist:"{bare}" AND NOT secondarytype:live', limit=100)
                    if recs:
                        b_key = _artist_key(bare)
                        recs = [r for r in recs if _folder_key(r.get("title") or "") == t_key
                                and _artist_key(_first_artist_name(r)) == b_key]
                if recs == []:
                    by_title = _search_recordings(f'recording:"{title}" AND NOT secondarytype:live', limit=100)
                    if by_title is None:
                        recs = None
                    else:
                        recs = [r for r in by_title
                                if _folder_key(r.get("title") or "") == t_key
                                and len(_folder_key(_first_artist_name(r))) >= 5
                                and _folder_key(_first_artist_name(r)) in a_key
                                and not _is_live_recording(r, title)]
    if recs is None:
        return {"error": _last_mb_error or "request failed"}

    result = None
    if recs:
        rec = _pick_recording(recs, album_hint, title)
        canon_artist = _first_artist_name(rec) or next((_first_artist_name(r) for r in recs if _first_artist_name(r)), "")
        result = {
            "artist": canon_artist or artist,
            "title": rec.get("title") or title,
            "options": _collect_release_groups(recs),
            "mbid": rec.get("id") or "",
            "artist_id": _first_artist_id(rec),
        }

    _canonical_cache[key] = result
    return result


_recording_cache = {}


def canonical_from_recording(mbid):
    """
    canonical_metadata's result for a recording id that is already known (one
    MusicBrainz lookup, cached): {artist, title, options, mbid, artist_id}.
    None when MusicBrainz has no such recording, {"error": why} when it could
    not be reached (not cached, so a later file retries), {"placeholder": True,
    "mbid", "name"} when the recording is a placeholder, no song.
    """
    if mbid in _recording_cache:
        return _recording_cache[mbid]
    data = _mb_get(f"/recording/{mbid}", {"inc": "artist-credits+releases+release-groups", "fmt": "json"})
    if data is None:
        return {"error": _last_mb_error or "request failed"}
    result = None
    if data.get("id") and _placeholder_recording(data):
        result = {"placeholder": True, "mbid": data["id"],
                  "name": f"{_first_artist_name(data)} - {data.get('title') or ''}"}
    elif data.get("id"):
        result = {
            "artist": _first_artist_name(data),
            "title": data.get("title") or "",
            "options": _collect_release_groups([data]),
            "mbid": data["id"],
            "artist_id": _first_artist_id(data),
        }
    _recording_cache[mbid] = result
    return result


def fingerprinting():
    """True when files can be identified by sound (acoustid_client present, key set, fpcalc installed)."""
    return acoustid is not None and acoustid.enabled()


def fingerprint_metadata(path, hint_artist="", hint_title=""):
    """
    What the file's audio is, by AcoustID fingerprint (the main way a file is
    identified; names are only used when this finds nothing).
    {"fingerprint", "acoustid_id", "score", "canon"}: canon is
    canonical_metadata's result for the recording the fingerprint matched with
    a score of acoustid.MIN_SCORE or better, None when it matched nothing that
    well (the fingerprint is still returned so it can be stored in the file).
    {"error": why} when AcoustID or MusicBrainz could not be reached. None when
    fingerprinting is off or the file could not be fingerprinted.
    """
    if not fingerprinting():
        return None
    ident = acoustid.identify(path, hint_artist, hint_title)
    if ident is None:
        return None
    if ident["error"]:
        return {"error": ident["error"]}
    out = {"fingerprint": ident["fingerprint"], "acoustid_id": "", "score": 0.0, "canon": None}
    match = ident["match"]
    if match:
        canon = canonical_from_recording(match["mbid"])
        if canon and canon.get("error"):
            return canon
        if canon and canon.get("placeholder"):
            return out  # MusicBrainz's "Various Artists" / "[unknown]": no song, so no match
        if canon is None:  # MusicBrainz no longer has the recording: AcoustID's own names
            canon = {"artist": match["artist"], "title": match["title"], "options": [],
                     "mbid": match["mbid"], "artist_id": match["artist_id"]}
        out.update(acoustid_id=match["acoustid_id"], score=match["score"], canon=canon,
                   artists=match.get("artists") or [match.get("artist", "")], sources=match.get("sources", 0))
    return out


def fingerprint_trusted(fp, names):
    """
    Whether a fingerprint match may name the file. One of the (artist, title)
    pairs the file is called by (its file name, its tags) must agree with it
    (same artist, same song: acoustid.agrees) and none may contradict it (by
    the match's artist but another song or recording: the studio "Banjo
    Odyssey" for "Banjo Odyssey (Live at Rockpalast)"). A pair without a title
    confirms nothing, and neither does the recording id in the file: since
    v0.13 such ids may themselves come from AcoustID links. AcoustID's links
    are submitted by its users and some are wrong ("Various Artists" by MYTK
    for The Dead South's "Banjo Odyssey"), so a match that is not confirmed is
    reported with the set_track_id.py command that applies it, never applied.
    """
    canon = (fp or {}).get("canon") or {}
    if acoustid is None or not canon.get("mbid"):
        return False
    if is_placeholder(canon.get("title")) or is_placeholder(canon.get("artist")):
        return False
    match = {"artists": [n for n in list(fp.get("artists") or []) + [canon.get("artist") or ""] if n],
             "title": canon.get("title") or ""}
    titled = [(artist, title) for artist, title in names if artist and title]
    return any(acoustid.agrees(match, a, t) for a, t in titled) and not any(acoustid.contradicts(match, a, t) for a, t in titled)


SET_TRACK_ID = os.path.join(os.path.dirname(os.path.abspath(__file__)), "set_track_id.py")


def set_track_id_command(path, root, mbid="<recording id>"):
    """The command that tags a file as a recording by hand, filed under the same root as this run."""
    return f"python3 {shlex.quote(SET_TRACK_ID)} {shlex.quote(path)} {mbid} --root {shlex.quote(root)} --apply"


def report_suggestion(path, root, suggestion, old_artist, old_title, stats, old_mbid=""):
    """Print a fingerprint match that was not applied, and how to apply it by hand."""
    rel = os.path.relpath(path, root)
    said = f"'{suggestion['artist']} - {suggestion['title']}'"
    print(f"\n  {rel}")
    if old_mbid and suggestion["mbid"] == old_mbid:
        print(f"  ⚠️  the recording id in the file is {said}, and AcoustID links the sound to it too, but the "
              f"file is called '{old_artist} - {old_title}'. That id may have come from AcoustID itself: check the audio.")
        why = f"its id is {said} ({old_mbid}), not what it is called"
    else:
        print(f"  ⚠️  AcoustID says this is {said} (score {suggestion.get('score', 0):.2f}, linked by "
              f"{suggestion.get('sources', 0)} AcoustID user(s)); the file is '{old_artist} - {old_title}'. "
              "Not applied: AcoustID's links are sometimes wrong.")
        why = f"AcoustID says {said} ({suggestion['mbid']}), not applied"
    print("      Listen to it. To tag it as AcoustID says:")
    print(f"      {set_track_id_command(path, root, suggestion['mbid'])}")
    stats["disagreed"] = stats.get("disagreed", 0) + 1
    stats.setdefault("review", []).append((rel, why))


def fingerprint_tags(fp):
    """The tags that store a fingerprint_metadata result in the file."""
    if not fp or fp.get("error"):
        return {}
    tags = {acoustid.FINGERPRINT_TAG: fp["fingerprint"]}
    if fp.get("acoustid_id"):
        tags[acoustid.ID_TAG] = fp["acoustid_id"]
    return tags


# ---------------------------------------------------------------------------
# Interactive choice helpers
# ---------------------------------------------------------------------------


def choose_structure(default="artist_album"):
    print("\nChoose a folder structure (relative to each playlist folder):")
    for i, (key, desc) in enumerate(FOLDER_STRUCTURES.items(), 1):
        print(f"  {i}. {key:<13} -> {desc}")
    print("     (artist_album is the current Artist/Album/Track layout)")
    while True:
        ans = ask(f"Structure [{default}]: ", default)
        if ans in FOLDER_STRUCTURES:
            return ans
        if ans.isdigit() and 1 <= int(ans) <= len(FOLDER_STRUCTURES):
            return list(FOLDER_STRUCTURES)[int(ans) - 1]
        print("  Invalid choice.")


_album_choice_cache = {}
MAX_ALBUM_OPTIONS = 15
AUTO_PICK_ALBUM = False  # --yolo: take the first option (earliest studio album) instead of asking


def choose_album(options, current_album, artist, title):
    """
    Pick the album for a track. Returns (album, type).

    If the track already has a meaningful album (from its tag or folder) it is
    kept unchanged. Only when there is no existing album do we consult
    MusicBrainz and, if genuinely ambiguous, ask to choose album vs single.
    An answer is remembered for the run, so the same song in several files or
    formats is asked once.
    """
    cur = strip_words(current_album) or ""
    if cur:
        return cur, "keep"

    if not options:
        return "Single", "single"
    if len(options) == 1:
        opt = options[0]
        return opt["album"], opt["type"]

    key = (artist.lower(), title.lower())
    if key in _album_choice_cache:
        return _album_choice_cache[key]

    options = options[:MAX_ALBUM_OPTIONS]
    if AUTO_PICK_ALBUM:
        # Options are sorted album > EP > single, earliest first, studio releases
        # before live/compilation ones, so the first is the best guess.
        opt = options[0]
        others = ", ".join(o["album"] for o in options[1:4]) + (", ..." if len(options) > 4 else "")
        print(f"  Auto-picked album '{opt['album']}' [{opt['type']}{', ' + opt['date'] if opt['date'] else ''}]"
              f" over: {others}")
        result = (opt["album"], opt["type"])
        _album_choice_cache[key] = result
        return result
    print(f"\n  Ambiguous - '{artist} - {title}' has no album and matches several releases:")
    for i, opt in enumerate(options, 1):
        kind = ", ".join([opt["type"]] + opt.get("secondary", []))
        date = f", {opt['date']}" if opt["date"] else ""
        print(f"    {i}. {opt['album']}  [{kind}{date}]")
    print("    s. Treat as a single (goes to Artist/Single/)")
    print("    c. Enter a custom album name")
    while True:
        ans = ask("  Choose album: ", "1").lower()
        if ans == "s":
            result = ("Single", "single")
        elif ans == "c":
            custom = ask("  Album name: ", "")
            result = (strip_words(custom) or "Single", "custom")
        elif ans.isdigit() and 1 <= int(ans) <= len(options):
            opt = options[int(ans) - 1]
            result = (opt["album"], opt["type"])
        else:
            print("    Invalid choice.")
            continue
        _album_choice_cache[key] = result
        return result


# ---------------------------------------------------------------------------
# Path building / file moves
# ---------------------------------------------------------------------------


def _folder_key(name):
    text = unicodedata.normalize("NFKC", sanitize_name(name)).casefold()
    return re.sub(r"[\W_]+", "", text) or text.strip()


def _artist_key(name):
    """Artist names compared without a leading article: 'Rolling Stones' is 'The Rolling Stones'."""
    return _folder_key(re.sub(r"^\s*the\s+", "", str(name or ""), flags=re.IGNORECASE))


def _bare_album(album):
    """Album name without junk words and without any bracketed qualifier:
    'Vol. 4 (2009 Remastered Version)' -> 'Vol. 4'."""
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", strip_words(album or "")).strip()


def canonical_album(current_album, options):
    """The MusicBrainz release group whose title is the file's current album (ignoring
    bracketed qualifiers and junk words), or None when it is not one of the options."""
    key = _folder_key(_bare_album(current_album))
    if not key:
        return None
    for opt in options:
        if _folder_key(opt["album"]) == key:
            return opt
    return None


PLAYLIST_ROOT = None  # set once per run by main() from root_is_playlist(); None = unknown
# Folders that only the music folder holds, next to the playlist folders: the app's quarantine
# (MUSIC_PATH/_quarantine) and the _quarantine and _review of dedupe_across_albums.py.
MUSIC_FOLDER_MARKS = ("_quarantine", "_review")


def root_is_playlist(root, files=None):
    """
    Tell, once for the whole run, which layout the folder `root` has:
      True   <root>/<artist>/<album>/<file>              root is one playlist folder
      False  <root>/<playlist>/<artist>/<album>/<file>   root is the music folder
      None   there is no audio file below it
    A folder that holds _quarantine or _review is the music folder, and a folder next to
    one is a playlist folder, whatever its files look like ('MixMashUP' holds mash-ups in
    folders of every depth). Only without them do the files tell, three signs, the strongest first:
      1. The music folder's subfolders are playlists, each with songs by many artists:
         when most of three or more subfolders hold files of three or more artists, it is
         the music folder (in a real library 33 of the music folder's 34 subfolders do, and
         at most 3 of any playlist's).
      2. In a playlist folder most files sit in the folder of their own artist
         ('Limp Bizkit/Significant Other/Limp Bizkit - Re-Arranged.flac').
      3. Otherwise the depth decides, for a playlist of album folders ('Nine Inch Nails/
         Bad Witch/...') or a mixed one: <playlist>/<artist>/<album>/<file> lies four
         folders deep below the music folder, a playlist's files three or less. A tie
         counts as the music folder, the layout every script handled before this check.
    Deciding it once keeps a file lying loose in a playlist folder, or one in a folder that
    is not its artist ('Baseline/Hazchem - Overrider.mp3'), in that playlist instead of
    reading its folder as a playlist.
    """
    here = os.path.abspath(root)
    if any(os.path.isdir(os.path.join(here, mark)) for mark in MUSIC_FOLDER_MARKS):
        return False
    if any(os.path.isdir(os.path.join(os.path.dirname(here), mark)) for mark in MUSIC_FOLDER_MARKS):
        return True
    if files is None:
        files = [os.path.join(d, f) for d, _dirs, names in os.walk(root) for f in names
                 if f.lower().endswith(AUDIO_EXTS)]
    artists, depths, named, matched = {}, {}, 0, 0
    for path in files:
        parts = os.path.relpath(path, root).split(os.sep)
        if parts[0] in (".", ".."):
            continue
        depths[len(parts)] = depths.get(len(parts), 0) + 1
        stem = os.path.splitext(parts[-1])[0]
        if len(parts) < 2 or " - " not in stem:
            continue
        artist = _artist_key(stem.split(" - ", 1)[0])
        artists.setdefault(parts[0], set()).add(artist)
        named += 1
        matched += artist == _artist_key(parts[0])
    if not depths:
        return None
    if len(artists) >= 3 and sum(len(names) >= 3 for names in artists.values()) * 2 >= len(artists):
        return False
    if named >= 3 and matched * 2 >= named:
        return True
    usual_depth = max(depths, key=lambda d: (depths[d], d))
    return usual_depth < 4


def locate(root, path, artist_names, playlist_root=None):
    """
    Work out where a file sits and return (playlist_base, album_folder).

    Two layouts are recognised:
      <root>/<playlist>/<artist>/<album>/<file>   root is the music folder
      <root>/<artist>/<album>/<file>              root is one playlist folder
    `playlist_root` (else PLAYLIST_ROOT, which main() sets from root_is_playlist())
    says which one root is, for every file alike, so `--root /music/Punk.Pool.Party`
    works as well as `--root /music`. When that is unknown, the file's own top folder
    decides: it is the playlist unless it is the track's artist. A file lying directly
    in root always has root as its base.
    album_folder is '' when the file is not inside an album folder.
    """
    rel = os.path.relpath(path, root)
    parts = rel.split(os.sep)
    if parts[0] in (".", ".."):
        return os.path.dirname(path), ""
    if playlist_root is None:
        playlist_root = PLAYLIST_ROOT
    if playlist_root is None:
        wanted = {_folder_key(a) for a in artist_names if a}
        playlist_root = len(parts) < 2 or _folder_key(parts[0]) in wanted
    if playlist_root or len(parts) < 2:
        return root, (parts[-2] if len(parts) >= 3 else "")
    return os.path.join(root, parts[0]), (parts[-2] if len(parts) >= 4 else "")


def _existing_spelling(parent, name):
    """
    The folder in `parent` that already holds `name` spelled another way ('LORN' for
    'Lorn', 'D‐operation Drop' with a Unicode hyphen for 'D-operation Drop'), when that
    spelling is itself a clean name under the naming rules; else `name`. A track joins
    the folder its artist or album already has instead of starting a second one next
    to it, which merge_duplicate_folders.py would only merge back. A folder whose name
    breaks the rules ('Church of the Fallen Reverend') is not joined: the track gets the
    clean name, and merge_duplicate_folders.py moves the rest of that folder there.
    """
    if not name:
        return name
    try:
        if os.path.isdir(os.path.join(parent, name)):
            return name
        key = _folder_key(name)
        for entry in sorted(os.listdir(parent)):
            if (_folder_key(entry) == key and sanitize_name(entry) == entry
                    and os.path.isdir(os.path.join(parent, entry))):
                return entry
    except OSError:  # parent does not exist (yet): nothing to join
        pass
    return name


def build_new_path(base, structure, artist, title, album, ext):
    artist = sanitize_name(artist) or "Unknown Artist"
    title = sanitize_name(title) or "Unknown Title"
    filename = f"{artist} - {title}{ext}"
    if structure == "flat":
        return os.path.join(base, filename)
    artist_dir = _existing_spelling(base, artist)
    if structure == "artist":
        return os.path.join(base, artist_dir, filename)
    album = sanitize_name(normalize_album(album))  # never "Unknown Album", never no folder (M9)
    return os.path.join(base, artist_dir, _existing_spelling(os.path.join(base, artist_dir), album), filename)


def remove_empty_parents(path, stop_at):
    """Remove `path` and its parents while they are empty, never going above `stop_at`."""
    stop_at = os.path.abspath(stop_at)
    current = os.path.abspath(path)
    while current != stop_at and current.startswith(stop_at + os.sep):
        try:
            os.rmdir(current)  # fails on non-empty folders, so nothing with files is touched
        except OSError:
            return
        current = os.path.dirname(current)


def move_file(src, dst, base=None):
    """Move src to dst. Raises FileExistsError when dst is already another file:
    two files that sanitise to the same name are the same track, and the caller
    decides what to do with the duplicate. A "name (1).flac" copy is never made."""
    if os.path.abspath(src) == os.path.abspath(dst):
        return src
    if os.path.exists(dst):
        raise FileExistsError(dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(src, dst)
    if base:
        remove_empty_parents(os.path.dirname(src), base)
    return dst


# ---------------------------------------------------------------------------
# Per-track processing + main loop
# ---------------------------------------------------------------------------


def process_track(path, root, structure, apply_changes, auto_yes, stats):
    ext = os.path.splitext(path)[1].lower()
    tags = read_tags(path)
    if tags is None:
        stats["unreadable"] += 1
        return None

    q_artist, q_title = derive_query(path, tags)
    tag_artist, tag_title = (tags.get("artist") or [""])[0], (tags.get("title") or [""])[0]
    if is_placeholder(q_title) or is_placeholder(q_artist):
        # "MYTK - Various Artists": neither the file name nor the tags name a
        # real song, only MusicBrainz's placeholder. Nothing here can tell
        # what the audio is; say so on every run instead of passing it as clean.
        rel = os.path.relpath(path, root)
        print(f"\n  {rel}")
        print(f"  ⚠️  it is called '{q_artist} - {q_title}', a MusicBrainz placeholder, not a song or an artist.")
        print("      Not touched. Find the recording on musicbrainz.org and run:")
        print(f"      {set_track_id_command(path, root)}")
        stats["flagged"] += 1
        stats.setdefault("review", []).append((rel, f"named after a placeholder: '{q_artist} - {q_title}'"))
        return None

    hits = find_triggers(path, tags)
    if is_placeholder(tag_title) or is_placeholder(tag_artist):
        # 'Various Artists' / 'Unknown Artist' in the tags, the song in the file name: fixed by name.
        hits.append(("placeholder tags", "tags"))
    old_mbid = (tags.get("musicbrainz_trackid") or [""])[0]
    if not old_mbid:
        # Files the app downloaded carry no YouTube junk (it is stripped on
        # download) but, before v0.11, no MusicBrainz id either: that alone is
        # a reason to look the track up, so the app can match it by id.
        hits.append(("no MusicBrainz id", "tags"))
    if fingerprinting() and not (tags.get(acoustid.FINGERPRINT_TAG) or [""])[0]:
        # Identified by sound once, then the fingerprint lives in the file.
        hits.append(("no fingerprint", "tags"))
    if not hits:
        return None
    triggered = {}
    for word, source in hits:
        triggered.setdefault(word, source)

    old_artist = (tags.get("artist") or [""])[0]
    old_title = (tags.get("title") or [""])[0]

    # The fingerprint first, but it only confirms: a match by the artist and of
    # the song the file is called (or with the id it already has) names the
    # file; a match that says another song is reported, never applied.
    fp = fingerprint_metadata(path, q_artist, q_title)
    if fp and fp.get("error"):
        print(f"\n  {os.path.relpath(path, root)}")
        print(f"  -> skipped, {fp['error']}; rerun later")
        stats["mb_failed"] += 1
        stats["mb_failed_run"] = stats.get("mb_failed_run", 0) + 1
        if stats["mb_failed_run"] >= MB_MAX_CONSECUTIVE_FAILURES:
            return "mb_down"
        return None
    canon = fp["canon"] if fp else None
    suggestion = None
    if canon and not fingerprint_trusted(fp, ((q_artist, q_title), (old_artist, old_title))):
        suggestion = dict(canon, score=fp.get("score", 0.0), sources=fp.get("sources", 0), acoustid_id=fp.get("acoustid_id", ""))
        fp = dict(fp, acoustid_id="", canon=None)  # the fingerprint is the file's own, the link is not trusted
        canon = None
    elif canon and old_mbid and canon.get("mbid") != old_mbid:
        # Name and sound agree on a recording other than the id in the file. If that id is the same
        # song by the same artist (MusicBrainz artist id; a remaster), the file keeps it, with that
        # recording's names. If it is another song or another artist (a cover an old name lookup
        # found), it is replaced; the old id stays in the ptm_previous tag.
        old_rec = canonical_from_recording(old_mbid)
        if old_rec and old_rec.get("error"):
            print(f"\n  {os.path.relpath(path, root)}")
            print(f"  -> skipped, MusicBrainz could not be reached ({old_rec['error']}); rerun later")
            stats["mb_failed"] += 1
            stats["mb_failed_run"] = stats.get("mb_failed_run", 0) + 1
            return "mb_down" if stats["mb_failed_run"] >= MB_MAX_CONSECUTIVE_FAILURES else None
        if old_rec and not old_rec.get("placeholder") and old_rec.get("artist_id") \
                and old_rec["artist_id"] == canon.get("artist_id") and acoustid.same_title(old_rec.get("title"), canon.get("title")):
            canon = old_rec
    identified = bool(canon)

    if not identified and old_mbid and set(triggered) == {"no fingerprint"}:
        # Already tagged and clean by name; the sound did not confirm another
        # recording well enough to overrule that. Just store the fingerprint.
        if apply_changes:
            write_tags(path, old_artist, old_title, (tags.get("album") or [""])[0], fingerprint_tags(fp))
        if suggestion:
            report_suggestion(path, root, suggestion, old_artist, old_title, stats, old_mbid)
            print(f"  + fingerprint stored, existing id kept: {os.path.relpath(path, root)}")
        else:
            print(f"  + fingerprint stored, no AcoustID match, existing id kept: {os.path.relpath(path, root)}")
        stats["fingerprinted"] += 1
        return None

    if not identified and not q_title:
        if suggestion:
            report_suggestion(path, root, suggestion, old_artist, old_title, stats, old_mbid)
        log.warning("Skipping '%s' (could not derive a title)", path)
        stats["skipped"] += 1
        return None

    # The YouTube title (kept in the title tag or the filename) often says the
    # audio is a concert recording. Never file that as the studio track. (A
    # fingerprint match knows which recording the audio is, so it is exempt.)
    stem = os.path.splitext(os.path.basename(path))[0]
    live_hint = "" if identified else next((t for t in (old_title, stem) if looks_live(t, q_title)), "")
    if live_hint:
        print("\n" + "=" * 78)
        print(f"  {os.path.relpath(path, root)}")
        print(f"  Triggered by: {', '.join(f'{w} (in {src})' for w, src in triggered.items())}")
        print(f"  OLD  title : {old_title}")
        print(f"  \u26A0\uFE0F  WARNING: this looks like a LIVE recording ('{live_hint}'),")
        print(f"      not the studio track '{q_artist} - {q_title}'. Not retagged; delete it or")
        print("      rate it 1 star in Plex so the app removes it.")
        print("  -> skipped (live recording?)")
        if suggestion:
            report_suggestion(path, root, suggestion, old_artist, old_title, stats, old_mbid)
        stats["flagged"] += 1
        return None

    _, folder_album = locate(root, path, (q_artist, old_artist))
    raw_album = (tags.get("album") or [""])[0] or folder_album

    if not identified:
        canon = canonical_metadata(q_artist, q_title, raw_album)
    if canon and canon.get("error"):
        print(f"\n  {os.path.relpath(path, root)}")
        print(f"  -> skipped, MusicBrainz could not be reached ({canon['error']}); rerun later")
        stats["mb_failed"] += 1
        stats["mb_failed_run"] = stats.get("mb_failed_run", 0) + 1
        if stats["mb_failed_run"] >= MB_MAX_CONSECUTIVE_FAILURES:
            return "mb_down"
        return None
    stats["mb_failed_run"] = 0
    if suggestion:
        if canon and canon.get("mbid") == suggestion["mbid"]:
            fp = dict(fp, acoustid_id=suggestion["acoustid_id"])  # the name found the same recording: confirmed
        else:
            report_suggestion(path, root, suggestion, old_artist, old_title, stats, old_mbid)
    mb_ids = {}
    if canon and canon.get("artist") and canon.get("title"):
        artist = canon["artist"]
        title = canon["title"]
        options = canon["options"]
        src = f"AcoustID fingerprint (score {fp['score']:.2f}) + MusicBrainz" if identified else "MusicBrainz (by name)"
        mb_ids = {"musicbrainz_trackid": canon.get("mbid", ""), "musicbrainz_artistid": canon.get("artist_id", "")}
    else:
        artist = q_artist
        title = q_title
        options = []
        src = "local (MusicBrainz has no such recording)"
    mb_ids.update(fingerprint_tags(fp))

    if not artist or (is_track_number(artist) and not is_track_number(old_artist)):
        # Never file a track under a number: the artist is unknown, leave the file alone.
        print(f"\n  {os.path.relpath(path, root)}")
        print(f"  -> skipped: no artist could be determined ('{artist or '(none)'}' is not one); fix the artist tag")
        stats["skipped"] += 1
        return None

    base, folder_album = locate(root, path, (artist, q_artist, old_artist))
    raw_album = (tags.get("album") or [""])[0] or folder_album
    # Empty -> "" here (not "Single") so choose_album still consults MusicBrainz for album-less files.
    current_album = normalize_album(raw_album) if raw_album else ""
    album, album_type = choose_album(options, current_album, artist, title)
    chosen = canonical_album(album, options) if options else None
    if chosen:
        album, album_type = chosen["album"], ("verified" if album_type == "keep" else album_type)
        mb_ids["musicbrainz_releasegroupid"] = chosen.get("rg_id", "")
    album = normalize_album(album)

    new_path = build_new_path(base, structure, artist, title, album, ext)
    if already_clean(path, new_path, tags, artist, title, album, mb_ids):
        print(f"  = already clean: {os.path.relpath(path, root)}")
        stats["clean"] += 1
        return None
    # Placeholder tags ("MYTK - Various Artists") say nothing: compare with what the file name says instead.
    was_artist = q_artist if is_placeholder(old_artist) or not old_artist else old_artist
    was_title = q_title if is_placeholder(old_title) or not old_title else old_title
    mismatch = radical_mismatch(was_artist, was_title, artist, title)
    reidentified = identified and mismatch
    mismatch = mismatch and not identified  # the fingerprint knows what the audio is

    print("\n" + "=" * 78)
    print(f"  {os.path.relpath(path, root)}")
    trigger_desc = ", ".join(f"{w} (in {src})" for w, src in triggered.items())
    print(f"  Triggered by: {trigger_desc}")
    print(f"  Metadata source: {src}")
    print(f"  OLD  artist: {old_artist}")
    print(f"  OLD  title : {old_title}")
    print(f"  OLD  album : {raw_album}")
    print(f"  OLD  MBID  : {old_mbid or '(none)'}")
    print(f"  NEW  artist: {artist}")
    print(f"  NEW  title : {title}")
    print(f"  NEW  album : {album}  [{album_type}]")
    print(f"  NEW  MBID  : {mb_ids.get('musicbrainz_trackid') or '(none found, existing tag kept)'}")
    print(f"  NEW  path  : {os.path.relpath(new_path, root)}")
    if mismatch:
        print("  \u26A0\uFE0F  WARNING: original artist/title share no words with this track -")
        print("      the audio may be the WRONG video (e.g. a news clip), not this song.")
        print("      Re-tagging is skipped; verify or delete this file manually.")
    if reidentified:
        print(f"  \u26A0\uFE0F  NOTE: the tags said '{old_artist} - {old_title}'; the file name and its fingerprint agree")
        print(f"      on '{artist} - {title}'. Retagged as that; the old tags are kept in its {PREVIOUS_TAG} tag.")
        stats["reidentified"] += 1

    if not apply_changes:
        stats["preview"] += 1
        return None

    if mismatch:
        stats["flagged"] += 1
        print("  -> skipped (possible wrong audio - verify/delete manually)")
        return None

    if not auto_yes:
        ans = ask("  Apply? [y]es / [n]o / [s]kip / [q]uit: ", "n").lower()
        if ans == "q":
            return "quit"
        if ans != "y":
            stats["skipped"] += 1
            return None

    if not write_tags(path, artist, title, album, mb_ids):
        stats["errors"] += 1
        print("  -> tag write failed: the file is left where and as it was")
        return None
    new_mbid = mb_ids.get("musicbrainz_trackid") or old_mbid
    try:
        moved = move_file(path, new_path, base)
    except FileExistsError:
        log_change(root, path, path, tags, artist, title, album, new_mbid, src)
        stats["duplicates"] += 1
        print(f"  -> not moved: '{os.path.relpath(new_path, root)}' already exists, this file is a duplicate of it"
              " (dedupe_music.py removes duplicates)")
        return None
    except Exception as exc:
        log_change(root, path, path, tags, artist, title, album, new_mbid, src)
        log.warning("Failed to move '%s': %s", path, exc)
        stats["errors"] += 1
        return None

    log_change(root, path, moved, tags, artist, title, album, new_mbid, src)
    stats["applied"] += 1
    rel_dst = os.path.relpath(moved, root)
    if os.path.abspath(moved) == os.path.abspath(path):
        print(f"  -> tags cleaned (no move needed): {rel_dst}")
    else:
        print(f"  -> tagged and moved to: {rel_dst}")
    return None


def main():
    parser = argparse.ArgumentParser(description="Sanitise yt-dlp metadata/naming junk in the music library.")
    parser.add_argument("--root", default=os.environ.get("MUSIC_PATH"),
                        help="Music root folder (default: $MUSIC_PATH).")
    parser.add_argument("--structure", choices=list(FOLDER_STRUCTURES),
                        help="Folder structure (default: ask interactively).")
    parser.add_argument("--apply", action="store_true", help="Apply changes (default is dry-run).")
    parser.add_argument("--yes", action="store_true", help="Auto-confirm non-ambiguous changes.")
    parser.add_argument("--yolo", action="store_true",
                        help="No questions: implies --apply --yes, picks the earliest studio album when a "
                             "track has none, and uses --structure artist_album unless given.")
    parser.add_argument("--verbose", action="store_true", help="Debug logging.")
    args = parser.parse_args()
    if args.yolo:
        global AUTO_PICK_ALBUM
        args.apply = args.yes = AUTO_PICK_ALBUM = True
        args.structure = args.structure or "artist_album"

    setup_logging(args.verbose)
    if not args.root:
        parser.error("pass --root or set MUSIC_PATH")
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        log.error("Music root does not exist: %s", root)
        return 1

    structure = args.structure or choose_structure()
    mode = "YOLO (apply everything, no questions)" if args.yolo else "APPLY" if args.apply else "DRY-RUN (no changes written)"
    print(f"\nRoot: {root}")
    print(f"Structure: {structure}  ->  {FOLDER_STRUCTURES[structure]}")
    print(f"Mode: {mode}")
    print(f"Trigger words: {', '.join(TRIGGER_WORDS)}; a file without a MusicBrainz id is always processed")
    if fingerprinting():
        print(f"AcoustID: on; the sound confirms names and ids (matches of {acoustid.MIN_SCORE:.2f} or better); a match "
              "that names another song is reported with the command to apply it, never applied; a file without a "
              "fingerprint tag is processed")
    else:
        print("AcoustID: off (set ACOUSTID_KEY and install fpcalc to identify files by sound); names only")
    if not args.apply:
        print("Hint: run with --apply to actually move + retag files.\n")

    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        # Files set aside wait there at their path in the playlist; they are not part of it.
        dirnames[:] = [d for d in dirnames if d not in MUSIC_FOLDER_MARKS]
        for fn in filenames:
            if fn.lower().endswith(AUDIO_EXTS):
                files.append(os.path.join(dirpath, fn))
    files.sort()
    global PLAYLIST_ROOT
    PLAYLIST_ROOT = root_is_playlist(root, files)
    print({True: "Layout: one playlist folder (<artist>/<album>/<file> below it)",
           False: "Layout: the music folder (<playlist>/<artist>/<album>/<file> below it)",
           None: "Layout: not clear from the file names; each file's top folder decides"}[PLAYLIST_ROOT])

    stats = {"applied": 0, "preview": 0, "skipped": 0, "flagged": 0, "unreadable": 0, "errors": 0, "mb_failed": 0,
             "clean": 0, "fingerprinted": 0, "reidentified": 0, "duplicates": 0, "disagreed": 0, "review": []}
    print(f"Scanning {len(files)} audio file(s)...\n")

    for path in files:
        try:
            outcome = process_track(path, root, structure, args.apply, args.yes, stats)
            if outcome == "quit":
                print("\nQuit requested.")
                break
            if outcome == "mb_down":
                print(f"\nMusicBrainz or AcoustID failed {MB_MAX_CONSECUTIVE_FAILURES} times in a row: stopping. "
                      "Nothing was changed for those files; rerun later.")
                break
        except KeyboardInterrupt:
            print("\nInterrupted.")
            break
        except Exception as exc:
            log.error("Error processing '%s': %s", path, exc)
            stats["errors"] += 1

    print("\n" + "=" * 78)
    print("Summary")
    print("=" * 78)
    if args.apply:
        print(f"  Applied : {stats['applied']}")
    else:
        print(f"  Previewed (dry-run): {stats['preview']}")
    print(f"  Skipped : {stats['skipped']}")
    print(f"  Already clean: {stats['clean']}")
    if stats["fingerprinted"]:
        print(f"  Fingerprint stored only: {stats['fingerprinted']} (existing id kept)")
    if stats["reidentified"]:
        print(f"  Retagged after the file name and sound (the tags said another song): {stats['reidentified']} "
              f"(the old tags are in the {PREVIOUS_TAG} tag)")
    if stats["disagreed"]:
        print(f"  AcoustID disagreed with the name: {stats['disagreed']} file(s); its answer was not applied (listed below)")
    print(f"  Flagged : {stats['flagged']}")
    if stats["duplicates"]:
        print(f"  Duplicates: {stats['duplicates']} file(s) whose clean name is already taken; not moved, run dedupe_music.py")
    print(f"  Errors  : {stats['errors']}")
    if stats["unreadable"]:
        print(f"  Unreadable files: {stats['unreadable']}")
    if stats["mb_failed"]:
        print(f"  MusicBrainz/AcoustID unreachable: {stats['mb_failed']} file(s) not touched, rerun later")
    if args.apply and stats["applied"]:
        print(f"  Every change made is listed in {change_log_path(root)}")
    if stats["review"]:
        print(f"\nFiles to check by hand ({len(stats['review'])}):")
        for rel, why in stats["review"]:
            print(f"  {rel}\n      {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
