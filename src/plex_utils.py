"""
plex_utils.py - Plex integration and download logic for Plex-Track-Manager

Handles:
- Ensuring local files exist for a given track list (downloading via yt-dlp)
- YouTube search and yt-dlp download with FLAC/MP3 preference
- Track existence checks (filename + metadata matching)
- Plex 1-star track retrieval and deletion
- Sync statistics tracking 
"""

from typing import List, Dict, Optional
from common_utils import createFolder, step_failures, SYNC_STATE_FILE
from plexapi.server import PlexServer
from youtubesearchpython import VideosSearch

import warnings
warnings.filterwarnings("ignore", module="eyed3.id3.frames")

import difflib
import json
import logging
import os
import re
import unicodedata
import shutil
import subprocess
import sys
import time
import mutagen

import acoustid_client as acoustid  # identify audio by sound before trusting names

SUPPORTED_FORMATS = [".flac", ".mp3"]
youtube_url_cache = {}


# Words/phrases that yt-dlp's --embed-metadata injects from YouTube titles and
# uploader names (e.g. "Official Video", "VEVO", "RHINO"). These are stripped
# from title/artist/album before tagging.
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
    "original edition",
]

# Album placeholders that mean "no real album". These are written as "Single"
# (so the folder becomes Artist/Single/...).
SINGLE_ALIASES = {
    "standalone recordings",
    "standalone recording",
    "non-album tracks",
    "non-album track",
    "unknown album",
    "unknownalbum",
}

# YouTube-specific tags (video description / URL) that are cleared after download.
YOUTUBE_JUNK_TAGS = ("comment", "description", "synopsis", "purl")

# Minimum title-match score (0..1) required to accept a YouTube search result.
YOUTUBE_MIN_SCORE = 0.7

# Allowed difference (seconds) between expected and actual audio duration before
# a download is considered the wrong video. Configurable via DURATION_TOLERANCE
# (default 300s, to allow radio-edit vs album-version length differences).
try:
    DURATION_TOLERANCE = float(os.environ.get("DURATION_TOLERANCE", "") or 0) or None
except ValueError:
    DURATION_TOLERANCE = None


def duration_tolerance(expected: float) -> float:
    """Seconds a download may differ from the expected length. DURATION_TOLERANCE when
    set; else a quarter of the track, at least 45s: a 4-minute song accepts 3:00-5:00
    (single edit vs album version) but not the 8-minute concert or extended mix."""
    if DURATION_TOLERANCE:
        return DURATION_TOLERANCE
    return max(45.0, 0.25 * float(expected or 0))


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


def normalize_album(album: str) -> str:
    """Return 'Single' when the album is missing or a known placeholder."""
    if not album:
        return "Single"
    key = str(album).strip().strip("[]").strip().lower()
    if key in SINGLE_ALIASES:
        return "Single"
    return str(album).strip()


TRACK_PREFIX_RE = re.compile(r"^\d{1,3}-\d{1,3}\s")   # "2-07 " (disc-track)
TRACK_ONLY_RE = re.compile(r"^\d{1,3}-(?![0-9])")     # "08-"  (single track number)
TRACK_NUM_SPACE_RE = re.compile(r"^\d{1,3}\s+(.+)$")  # "30 "  (number + space)


# Known artist names loaded from the library folder layout. Used to decide
# whether a leading number is a track-number prefix or part of the artist name.
_known_artists = set()
_known_artists_path = None


def _normalize_artist_name(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip().lower())


def load_known_artists(music_path: str) -> None:
    """Populate the known-artist set from <music_path>/<playlist>/<artist> folders."""
    global _known_artists, _known_artists_path
    if _known_artists_path == music_path:
        return
    _known_artists.clear()
    _known_artists_path = music_path
    if not music_path or not os.path.isdir(music_path):
        return
    for playlist in os.listdir(music_path):
        pl = os.path.join(music_path, playlist)
        if not os.path.isdir(pl):
            continue
        for artist in os.listdir(pl):
            if os.path.isdir(os.path.join(pl, artist)):
                _known_artists.add(_normalize_artist_name(artist))


def strip_track_prefix(name: str) -> str:
    """
    Strip a leading track-number prefix from a name.

    "disc-track" ("2-07 ") and "track-" ("08-") prefixes are stripped
    unconditionally. A "number + space" prefix ("30 ") is stripped only when
    the remainder is a known artist, so legit names like "50 Cent" survive.
    """
    if not name:
        return name
    name = str(name).strip()
    name = TRACK_PREFIX_RE.sub("", name)
    name = TRACK_ONLY_RE.sub("", name)
    m = TRACK_NUM_SPACE_RE.match(name)
    if m and _normalize_artist_name(m.group(1)) in _known_artists:
        name = m.group(1).strip()
    return name.strip()


_COMMON_WORDS = {
    "the", "a", "an", "and", "of", "in", "on", "at", "to", "for",
    "is", "are", "it", "with", "feat", "ft", "vs",
}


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


def _significant_words(text: str) -> set:
    """
    Lowercase word tokens after stripping junk, minus common filler words.
    Hyphenated and apostrophe'd words are added joined as well, so "Na-no"
    matches "NANO" and "D'Andrea" matches "DAndrea".
    """
    text = fold_for_matching(strip_words(text or ""))
    words = set(re.findall(r"[^\W_]+", text))
    words |= set(re.findall(r"[^\W_]+", re.sub(r"[-'\u2019]", "", text)))
    return words - _COMMON_WORDS


def _metadata_mismatch(old_artist: str, old_title: str, new_artist: str, new_title: str) -> bool:
    """
    True when the embedded artist/title share no meaningful words with the
    requested track - a strong signal that the wrong video was downloaded.
    """
    old_a = _significant_words(old_artist)
    old_t = _significant_words(old_title)
    new_a = _significant_words(new_artist)
    new_t = _significant_words(new_title)
    if not old_a and not old_t:
        return False  # nothing embedded to compare against
    return not (old_a & new_a) and not (old_t & new_t)


def _best_youtube_candidate(candidates: list, artist_name: str, track_name: str) -> tuple:
    """
    Pick the best (key, title) from YouTube search candidates by title score.
    Titles that describe a live recording are skipped (unless the track asked
    for is itself live). Returns (key, title, score), key None when nothing fits.
    """
    best_key, best_title, best_score = None, None, 0.0
    for key, title in candidates:
        if looks_live(title, track_name):
            logging.debug(f"\U0001F3A4 [YOUTUBE] Skipping live recording: '{title}'")
            continue
        score = _youtube_title_score(title, artist_name, track_name)
        if score > best_score:
            best_key, best_title, best_score = key, title, score
    return best_key, best_title, best_score


def _youtube_title_score(title: str, artist_name: str, track_name: str) -> float:
    """Score (0..1) how well a YouTube title matches the requested artist/track."""
    t = normalize_for_matching(title)
    a = normalize_for_matching(artist_name)
    tr = normalize_for_matching(track_name)
    if not tr:
        return 0.0

    def spaced(text):  # punctuation as a word break: "Kyuss-Green Machine", "Green Machine/Kyuss"
        return " ".join(re.sub(r"[^\w\s]|_", " ", fold_for_matching(text)).split())

    def has(needle, needle_raw):
        # whole words: the title "One" is not in "Someone Like You", the artist "Kiss" is not in "Kissing"
        return bool(re.search(r"\b" + re.escape(needle) + r"\b", t)
                    or re.search(r"\b" + re.escape(spaced(needle_raw)) + r"\b", spaced(title)))

    score = 0.7 if has(tr, track_name) else 0.35 * difflib.SequenceMatcher(None, tr, t).ratio()
    if a:
        score += 0.3 if has(a, artist_name) else 0.15 * difflib.SequenceMatcher(None, a, t).ratio()
    return score


def _audio_duration(filepath: str):
    try:
        info = mutagen.File(filepath).info
        return getattr(info, "length", None)
    except Exception:
        return None


def _read_embedded_artist_title(filepath: str):
    try:
        audio = mutagen.File(filepath, easy=True)
        if audio is None:
            return "", ""
        return (audio.get("artist") or [""])[0], (audio.get("title") or [""])[0]
    except Exception:
        return "", ""


def _download_is_valid(filepath: str, artist_name: str, track_name: str, expected_duration) -> tuple:
    """
    Return (ok, reason). ok=False means the downloaded file looks like the
    wrong video/audio and should be quarantined instead of tagged.
    """
    if expected_duration:
        actual = _audio_duration(filepath)
        if actual is not None and abs(actual - expected_duration) > duration_tolerance(expected_duration):
            return False, f"duration mismatch (expected ~{expected_duration:.0f}s, got ~{actual:.0f}s)"
    emb_artist, emb_title = _read_embedded_artist_title(filepath)
    if _metadata_mismatch(emb_artist, emb_title, artist_name, track_name):
        return False, f"metadata mismatch (got '{emb_artist} - {emb_title}')"
    if looks_live(emb_title, track_name):
        return False, f"live recording (got '{emb_title}')"
    return True, ""


# A qualifier that makes a recording another performance of the song, not another release of it.
_OTHER_RECORDING_RE = re.compile(r"\b(live|remix|remixed|instrumental|karaoke|cover|demo|acoustic|rehearsal|a ?cappella)\b", re.IGNORECASE)


def _same_song(found_title: str, wanted_title: str) -> bool:
    """
    The recording a fingerprint found is the song that was asked for: same
    title once bracketed or trailing qualifiers are dropped ("Orion (2002
    remaster)" is "Orion"), unless the qualifier says live, remix,
    instrumental, karaoke, cover, demo, acoustic: those are other recordings.
    """
    def bare(t):
        return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]|\s-\s[^-]*$", "", str(t or "")).strip()
    if normalize_for_matching(found_title) == normalize_for_matching(wanted_title):
        return True
    if looks_live(found_title, wanted_title):
        return False
    qualifier = str(found_title or "")[len(bare(found_title)):]
    if _OTHER_RECORDING_RE.search(qualifier) and not _OTHER_RECORDING_RE.search(str(wanted_title or "")):
        return False
    return normalize_for_matching(bare(found_title)) == normalize_for_matching(bare(wanted_title))


def _fingerprint_check(filepath: str, artist_name: str, track_name: str, mb_ids: dict = None) -> tuple:
    """
    Identify a download by its sound (AcoustID). Returns (ok, reason, tags):
    ok is False when the fingerprint names another song than the one asked
    for (a wrong video, or a concert recording, M10/M16); tags hold the
    fingerprint (and AcoustID id) to store in the file. Nothing is concluded
    when AcoustID is off, unreachable, or has no match of acoustid.MIN_SCORE.
    """
    ident = acoustid.identify(filepath, artist_name, track_name)
    if not ident or ident.get("error") or not ident.get("fingerprint"):
        return True, "", {}
    tags = {acoustid.FINGERPRINT_TAG: ident["fingerprint"]}
    match = ident.get("match")
    if not match:
        return True, "", tags
    tags[acoustid.ID_TAG] = match["acoustid_id"]
    if match["mbid"] == (mb_ids or {}).get("musicbrainz_trackid", ""):
        return True, "", tags
    if _same_song(match["title"], track_name):
        return True, "", tags  # the song on another release or remaster: the id the playlist asked for is kept
    return False, f"fingerprint says '{match['artist']} - {match['title']}' (AcoustID score {match['score']:.2f})", tags


_sound_refused: set = set()  # files whose fingerprint named another song than their name: not asked again this run


def identify_file_by_sound(path: str, artist: str = "", title: str = "", write: bool = True) -> str:
    """
    Give a file that has no recording id one by its fingerprint, when the
    fingerprint confirms the file's artist and title (acoustid.agrees). The
    recording and artist ids and the fingerprint are written to its tags; names
    are left to the sanitizer. Returns the recording id, or "" when AcoustID is
    off, unreachable, not sure enough (acoustid.MIN_SCORE), or names another
    song: AcoustID's links are user-submitted and some are wrong, so a
    disagreement leaves the file to the name lookup instead.
    Only a .flac or .mp3 is asked about: the id cannot be stored in another
    format, so such a file would be fingerprinted again every cycle.
    write=False (a dry run) returns the id and leaves the file as it is.
    """
    if path in _sound_refused:
        return ""
    if not path.lower().endswith(AUDIO_EXTS):
        _sound_refused.add(path)
        logging.info(f"\U0001F3B5 [MBID] '{os.path.basename(path)}': not a .flac or .mp3, so no id can be stored in it "
                     "and it is looked up by name; tools/scripts/convert_audio.py converts such files")
        return ""
    ident = acoustid.identify(path, artist, title)
    match = (ident or {}).get("match")
    if not match:
        return ""
    if not acoustid.agrees(match, artist, title):
        _sound_refused.add(path)
        logging.info(f"\U0001F3B5 [MBID] '{os.path.basename(path)}': AcoustID says '{match['artist']} - {match['title']}', "
                     f"the file is '{artist} - {title}': not trusted, no id written")
        return ""
    if not write:
        return match["mbid"]
    try:
        audio = mutagen.File(path, easy=True)
        if audio is None:
            return ""
        audio["musicbrainz_trackid"] = match["mbid"]
        if match.get("artist_id"):
            audio["musicbrainz_artistid"] = match["artist_id"]
        audio[acoustid.FINGERPRINT_TAG] = ident["fingerprint"]
        audio[acoustid.ID_TAG] = match["acoustid_id"]
        audio.save()
    except Exception as exc:
        logging.warning(f"\u26A0\uFE0F  [MBID] Could not write the fingerprint id to '{path}': {exc}")
        return ""
    register_file_mbid(path, match["mbid"])
    logging.info(f"\U0001F3B5 [MBID] '{os.path.basename(path)}' identified by sound as '{match['artist']} - {match['title']}' "
                 f"(AcoustID score {match['score']:.2f})")
    return match["mbid"]


def _quarantine_file(filepath: str, quarantine_dir: str, reason: str) -> str:
    """Move a mismatched download into the quarantine folder. Returns new path or None."""
    try:
        os.makedirs(quarantine_dir, exist_ok=True)
        dest = os.path.join(quarantine_dir, os.path.basename(filepath))
        if os.path.exists(dest):
            base, ext = os.path.splitext(dest)
            i = 1
            while os.path.exists(f"{base} ({i}){ext}"):
                i += 1
            dest = f"{base} ({i}){ext}"
        shutil.move(filepath, dest)
        logging.warning(f"\U0001F6AB [DOWNLOAD] Quarantined '{os.path.basename(filepath)}' ({reason}) -> {dest}")
        return dest
    except Exception as exc:
        logging.error(f"\U0000274C [DOWNLOAD] Failed to quarantine '{filepath}': {exc}")
        return None


def sanitizeFolderName(name: str) -> str:
    """Filesystem-safe folder name that preserves original case and dots.

    Playlist names are user-defined (e.g. 'Punk.Pool.Party', 'Cringe.80') and
    must NOT be title-cased, unlike artist/title/album metadata. Only strip the
    characters that are invalid in filenames.
    """
    if not name:
        return ""
    name = str(name).strip()
    for char in '<>:"/\\|?*':
        name = name.replace(char, "")
    return name


def _is_quarantined(quarantine_dir: str, safe_artist: str, safe_track: str) -> bool:
    """Return True if a previously-quarantined copy of this track already exists."""
    if not quarantine_dir or not os.path.isdir(quarantine_dir):
        return False
    prefix = f"{safe_artist} - {safe_track}"
    for fn in os.listdir(quarantine_dir):
        stem = os.path.splitext(fn)[0]
        if stem == prefix or stem.startswith(prefix + " ("):
            return True
    return False


# Where tools/scripts/dedupe_across_albums.py puts a playlist's extra copies and
# other versions: MUSIC_PATH/_quarantine/<playlist>/ and MUSIC_PATH/_review/<playlist>/.
SET_ASIDE_FOLDERS = ("_quarantine", "_review")


def _is_set_aside(
    music_path: str, safe_playlist: str, safe_artist: str, safe_track: str
) -> bool:
    """True when a copy of this track was set aside for this playlist. Only the
    playlist's own folders count, so the song can still be downloaded for another."""
    for folder in SET_ASIDE_FOLDERS:
        top = os.path.join(music_path, folder, safe_playlist)
        for dirpath, _dirnames, _filenames in os.walk(top):
            if _is_quarantined(dirpath, safe_artist, safe_track):
                return True
    return False


def _find_under_artist(artist_folder: str, album_folder: str, track_title: str) -> Optional[str]:
    """The file for this title in the expected album folder, else in any other album
    folder of the same artist (same playlist), else None."""
    if os.path.isdir(album_folder):
        found = find_track_in_directory(album_folder, track_title)
        if found:
            return found
    if not os.path.isdir(artist_folder):
        return None
    for entry in sorted(os.listdir(artist_folder)):
        folder = os.path.join(artist_folder, entry)
        if os.path.isdir(folder) and folder != album_folder:
            found = find_track_in_directory(folder, track_title)
            if found:
                return found
    return find_track_in_directory(artist_folder, track_title)


def ensure_local_files(tracks: list, playlist_name: str, music_path: str):
    """
    Ensure all tracks in the list are downloaded locally.

    File structure: MUSIC_PATH/<Playlist>/<Artist>/<Album>/<Artist - Track>.flac|mp3

    Tracks may carry MusicBrainz ids (mbid, artist_mbid, release_mbid,
    release_group_mbid). A track whose recording id is already in a local
    file's tags is never downloaded again, wherever that file lives; the ids
    are written to every new download and backfilled into name-matched files.
    """
    if not music_path:
        logging.error("\U0000274C [DOWNLOAD] MUSIC_PATH not specified.")
        return

    load_known_artists(music_path)
    if _mbid_index_root != music_path:
        load_mbid_index(music_path)

    logging.debug(f"\U0001F4C2 [{playlist_name}] Checking local files for {len(tracks)} tracks...")

    download_queue = []
    queued_paths = set()
    safe_playlist = sanitizeFolderName(playlist_name)
    playlist_folder = os.path.join(music_path, safe_playlist)
    quarantine_dir = os.environ.get("QUARANTINE_PATH", "").strip() or os.path.join(music_path, "_quarantine")

    for track in tracks:
        if acoustid.is_placeholder(track.get("title")) or acoustid.is_placeholder(track.get("artist")):
            # "MYTK - Various Artists" on a ListenBrainz playlist is MusicBrainz's placeholder, no song:
            # a YouTube search for it can only download something random.
            logging.info(f"\u23ED\uFE0F  [{playlist_name}] Not downloading '{track.get('artist')} - {track.get('title')}': "
                         "a MusicBrainz placeholder, not a song")
            continue
        track_name = strip_track_prefix(strip_words(clean_track_title(track.get("title", "")))) or "Unknown Track"
        artist_name = strip_track_prefix(strip_words(track.get("artist", ""))) or "Unknown Artist"
        album_name = normalize_album(strip_words(track.get("album", "")))

        safe_artist = sanitizeFilename(artist_name)
        safe_album = sanitizeFilename(album_name)
        safe_track = sanitizeFilename(track_name)

        artist_folder = os.path.join(playlist_folder, safe_artist)
        album_folder = os.path.join(artist_folder, safe_album)

        prefer_flac = (os.environ.get("PREFER_FLAC") or "true").lower() in ["true", "1", "yes"]
        file_ext = "flac" if prefer_flac else "mp3"
        expected_filename = f"{safe_artist} - {safe_track}.{file_ext}"
        expected_filepath = os.path.join(album_folder, expected_filename)

        if _is_quarantined(quarantine_dir, safe_artist, safe_track):
            logging.debug(f"[{playlist_name}] Skipping previously-quarantined: '{safe_artist} - {safe_track}'")
            download_stats["quarantine_skipped"].append({"playlist": playlist_name, "artist": artist_name, "track": track_name})
            continue
        if _is_set_aside(music_path, safe_playlist, safe_artist, safe_track):
            logging.debug(
                f"[{playlist_name}] Skipping, a copy is set aside in _quarantine or "
                f"_review: '{safe_artist} - {safe_track}'"
            )
            download_stats["set_aside_skipped"].append(
                {"playlist": playlist_name, "artist": artist_name, "track": track_name}
            )
            continue

        # 1. By MusicBrainz id: exact, and finds the file wherever it lives under MUSIC_PATH.
        mb_ids = track_mb_ids(track)
        existing = find_by_mbid(mb_ids.get("musicbrainz_trackid", ""))
        if existing:
            logging.debug(f"\U00002705 [{playlist_name}] Already exists (MusicBrainz id): "
                          f"'{os.path.relpath(existing, music_path)}'")
            continue

        # 2. By name anywhere under this artist in the playlist: the expected album folder first,
        #    then the artist's other albums (the source may name the album differently from the
        #    folder the file is in). Backfill the id so step 1 finds it next time.
        found = _find_under_artist(artist_folder, album_folder, safe_track)
        if found:
            logging.debug(f"\U00002705 [{playlist_name}] Already exists: '{os.path.relpath(found, music_path)}'")
            if mb_ids:
                ensure_mbid_tag(found, mb_ids, track_name)
            continue

        if expected_filepath in queued_paths:
            logging.debug(f"[{playlist_name}] Duplicate in playlist, queued once: '{safe_artist} - {safe_track}'")
            continue
        queued_paths.add(expected_filepath)
        logging.debug(f"\U00002B07\uFE0F  [{playlist_name}] Missing track, queued for download: '{safe_artist} - {safe_track}'")
        duration = track.get("duration")
        download_queue.append((album_folder, track_name, artist_name, album_name, expected_filepath, duration, mb_ids))

    if download_queue:
        logging.info(f"\U0001F4E5 [{playlist_name}] Downloading {len(download_queue)} missing tracks...")
        download_delay = float(os.environ.get("DOWNLOAD_DELAY", "") or "0.1")
        for idx, (output_folder, track_name, artist_name, album_name, expected_filepath, duration, mb_ids) in enumerate(download_queue, 1):
            createFolder(output_folder)
            if not download_track(output_folder, track_name, artist_name, expected_filepath, playlist_name, album_name, duration, quarantine_dir, mb_ids):
                for folder in (output_folder, os.path.dirname(output_folder)):  # leave no empty Artist/Album behind
                    try:
                        os.rmdir(folder)
                    except OSError:
                        break
            if idx < len(download_queue):
                time.sleep(download_delay)
        logging.debug(f"\U00002705 [{playlist_name}] Download batch complete ({len(download_queue)} tracks processed)")
    else:
        logging.info(f"\U00002705 [{playlist_name}] All {len(tracks)} tracks already present")


def search_youtube_for_track(artist_name: str, track_name: str) -> Optional[str]:
    """
    Search YouTube for a track and return the URL of the top result.
    Uses an in-memory cache to avoid duplicate queries.
    """
    if not artist_name or not track_name:
        logging.error(f"\U0000274C [YOUTUBE] Invalid input: artist_name='{artist_name}', track_name='{track_name}'")
        return None

    safe_artist = str(artist_name).strip()
    safe_track = clean_track_title(str(track_name).strip())
    search_query = f"{safe_artist} - {safe_track}"

    if search_query in youtube_url_cache:
        cached = youtube_url_cache[search_query]
        if cached:
            logging.debug(f"\U0001F4BE [YOUTUBE] Cache hit for '{search_query}'")
        return cached

    logging.debug(f"\U0001F50D [YOUTUBE] Searching for '{search_query}'...")

    try:
        search_cmd = [
            sys.executable, "-m", "yt_dlp",
            "--no-playlist",
            "--print", "%(id)s\t%(title)s",
            f"ytsearch8:{search_query}",
        ]
        proc = subprocess.run(search_cmd, capture_output=True, text=True, timeout=30)

        if proc.returncode == 0 and proc.stdout.strip():
            candidates = []
            for line in proc.stdout.strip().split("\n"):
                if "\t" in line:
                    vid, title = line.split("\t", 1)
                    vid, title = vid.strip(), title.strip()
                    if vid and title:
                        candidates.append((vid, title))
            if candidates:
                best_id, best_title, best_score = _best_youtube_candidate(candidates, safe_artist, safe_track)
                if best_id and best_score >= YOUTUBE_MIN_SCORE:
                    url = f"https://www.youtube.com/watch?v={best_id}"
                    logging.debug(f"\U00002705 [YOUTUBE] Found via yt-dlp: {url} ('{best_title}', score={best_score:.2f})")
                    youtube_url_cache[search_query] = url
                    return url
                logging.debug(f"\u26A0\uFE0F  [YOUTUBE] yt-dlp results failed title match for '{search_query}' (best score {best_score:.2f})")

        logging.debug("\U0001F504 [YOUTUBE] Trying YoutubeSearchPython fallback...")
        videos_search = VideosSearch(safe_artist + " " + safe_track, limit=5)
        search_result = videos_search.result()
        if search_result and isinstance(search_result, dict):
            results = search_result.get("result", [])
            candidates = [(video["link"], video.get("title", "") or "") for video in results
                          if video and isinstance(video, dict) and video.get("link")]
            best_url, best_title, best_score = _best_youtube_candidate(candidates, safe_artist, safe_track)
            if best_url and best_score >= YOUTUBE_MIN_SCORE:
                logging.debug(f"\U00002705 [YOUTUBE] Found via YoutubeSearchPython: {best_url} ('{best_title}', score={best_score:.2f})")
                youtube_url_cache[search_query] = best_url
                return best_url

        logging.warning(f"\U0000274C [YOUTUBE] No good match for '{search_query}'")
        youtube_url_cache[search_query] = None
        return None

    except subprocess.TimeoutExpired:
        logging.error(f"\U0000274C [YOUTUBE] Search timeout for '{search_query}'")
        return None  # not cached: a timeout says nothing about the track
    except TypeError as e:
        logging.error(f"\U0000274C [YOUTUBE] Type error for '{search_query}': {e}")
        youtube_url_cache[search_query] = None
        return None
    except Exception as e:
        logging.error(f"\U0000274C [YOUTUBE] Search error for '{search_query}': {e}")
        return None  # not cached: tried again next cycle


_SPELLED = (("&", "and"), ("+", "and"), ("@", "at"), ("#", "number"), ("%", "percent"))


def fold_for_matching(text: str) -> str:
    """Spell symbols the way file names do (sanitizeFilename: "&" -> "and", "@" -> "at",
    "#" -> "number", "%" -> "percent") and drop accents, so "Supa Scoopa & Mighty Scoop",
    "Track #1" and "Mötley Crüe" match the files, Plex titles and videos spelled
    "and", "Number1" and "Motley Crue"."""
    text = str(text or "").lower()
    for sym, word in _SPELLED:
        text = text.replace(sym, word)
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def normalize_for_matching(text: str) -> str:
    """
    Normalize text for fuzzy matching by lowering case and removing
    common separators and punctuation.
    """
    if not text:
        return ""
    normalized = fold_for_matching(text)
    normalized = re.sub(r"[^\w\s]", "", normalized)
    for char in '/\\-_.,:;()[]\'\"':
        normalized = normalized.replace(char, "")
    return " ".join(normalized.split())


def clean_track_title(title: str) -> str:
    """Strip MusicBrainz-style trailing disambiguation, e.g. '(from "Scarface" soundtrack)'."""
    if not title:
        return ""
    cleaned = re.sub(r"\s*[\(\[]from\s.*?[\)\]]\s*$", "", title, flags=re.IGNORECASE).strip()
    return cleaned or title.strip()


def build_plex_track_set(plex) -> set:
    """
    Load every track from all Plex music libraries into a set of
    normalized (artist, title) tuples.  Call once per cycle and pass
    the result to functions that need to check track presence.
    """
    track_set: set = set()
    try:
        music_sections = [s for s in plex.library.sections() if s.type == "artist"]
        for section in music_sections:
            for track in section.searchTracks():
                artist = normalize_for_matching(getattr(track, "grandparentTitle", "") or "")
                title = normalize_for_matching(track.title or "")
                if artist or title:
                    track_set.add((artist, title))
        logging.info(f"[PLEX] Built track set: {len(track_set)} tracks across {len(music_sections)} library section(s)")
    except Exception as exc:
        logging.warning(f"[PLEX] Could not build track set: {exc}")
    return track_set


def trigger_plex_scan(plex, music_path: str) -> None:
    """
    Ask Plex to scan the folders that received downloads this cycle, so new
    files show up without waiting for Plex's own detection (which often misses
    changes on Docker volumes and network shares).

    Libraries are picked by matching their folder locations against the music
    folder as Plex sees it: PLEX_MUSIC_PATH when set (Plex and this container
    usually mount the music under different paths), else MUSIC_PATH. As a
    last resort PLEX_SCAN_LIBRARIES names the libraries to scan in full.
    """
    playlists = {e["playlist"] for e in download_stats["downloaded_tracks"]}
    if not playlists:
        logging.info("[PLEX] No new files this cycle, no scan needed")
        return
    plex_root = (os.environ.get("PLEX_MUSIC_PATH") or music_path).rstrip("/")
    folders = [os.path.join(plex_root, sanitizeFolderName(p)).rstrip("/") for p in playlists]
    scan_plex_folders(plex, folders, music_path)


def scan_plex_folders(plex, folders: list, music_path: str = "") -> list:
    """
    Ask Plex to scan these folders, given as Plex sees them (e.g. '/music/Metal').
    A library located at or inside a folder is scanned in full, a library that
    contains it is scanned for that folder only. PLEX_SCAN_LIBRARIES names
    libraries to scan in full instead. Returns what was scanned.
    """
    folders = [f.rstrip("/") for f in folders if f]
    wanted = [n.strip() for n in (os.environ.get("PLEX_SCAN_LIBRARIES") or "").split(",") if n.strip()]
    scanned = []
    if not folders and not wanted:
        return scanned
    try:
        sections = [s for s in plex.library.sections() if s.type == "artist"]
        if wanted:
            for section in sections:
                if section.title in wanted:
                    section.update()
                    scanned.append(section.title)
            for name in set(wanted) - set(scanned):
                logging.warning(f"[PLEX] PLEX_SCAN_LIBRARIES names '{name}' but no music library has that name")
        else:
            for section in sections:
                full_scan = False
                partial = []
                for location in section.locations:
                    location = location.rstrip("/")
                    for folder in folders:
                        if folder == location or location.startswith(folder + "/"):
                            full_scan = True                # library is the playlist folder, or inside it
                        elif folder.startswith(location + "/"):
                            partial.append(folder)          # library contains the playlist folder
                if full_scan:
                    section.update()
                    scanned.append(section.title)
                else:
                    for folder in sorted(set(partial)):
                        section.update(path=folder)
                        scanned.append(f"{section.title} ({os.path.basename(folder)})")
        if scanned:
            logging.info(f"[PLEX] Scan requested: {', '.join(scanned)}")
        else:
            known = "; ".join(f"'{s.title}': {', '.join(s.locations)}" for s in sections) or "none"
            logging.warning(
                f"[PLEX] No music library has a folder under {', '.join(folders)}, so Plex was not told about the "
                f"changed files. Plex music libraries are at: {known}. Set PLEX_MUSIC_PATH to the folder among these "
                f"that holds the music in MUSIC_PATH ('{music_path}'), or PLEX_SCAN_LIBRARIES to library name(s) to scan in full."
            )
    except Exception as exc:
        logging.warning(f"[PLEX] Could not trigger library scan: {exc}")
    return scanned


def track_in_plex_library(plex, artist: str, title: str) -> bool:
    """
    Check whether a track exists in any Plex music library by artist and title.
    Uses Plex library search and normalizes both sides for fuzzy matching.
    Returns True if a matching track is found.
    """
    norm_artist = normalize_for_matching(artist)
    norm_title = normalize_for_matching(title)
    try:
        results = plex.library.search(title, mediatype="track")
        for track in results:
            if (normalize_for_matching(track.title) == norm_title and
                    normalize_for_matching(getattr(track, "grandparentTitle", "") or "") == norm_artist):
                return True
    except Exception as exc:
        logging.warning(f"\u26A0\uFE0F  [PLEX] Library search failed for '{artist} - {title}': {exc}")
    return False



# ---------------------------------------------------------------------------
# MusicBrainz id index of the local files
#
# Every file the app downloads gets its MusicBrainz recording id written to the
# musicbrainz_trackid tag (sanitize_tracks.py does the same for older files).
# The index maps those ids to paths under MUSIC_PATH, so "do we have this
# track?" is answered by id instead of by fuzzy name matching whenever the
# source knows the id (ListenBrainz playlists, Discover Weekly, Release Radar).
#
# Tag reads are cached in MBID_INDEX_FILE keyed by path + mtime + size, so a
# refresh only opens files that are new or changed since the last cycle.
# ---------------------------------------------------------------------------
MBID_INDEX_FILE = os.environ.get("MBID_INDEX_FILE", "") or os.path.join(
    os.path.dirname(SYNC_STATE_FILE) or ".", "mbid_index.json")
MB_TAG_KEYS = ("musicbrainz_trackid", "musicbrainz_artistid", "musicbrainz_albumid", "musicbrainz_releasegroupid",
               acoustid.FINGERPRINT_TAG, acoustid.ID_TAG)
AUDIO_EXTS = (".flac", ".mp3")

_mbid_index: dict = {}        # relpath -> {"mbid": str, "mtime": float, "size": int}
_mbid_to_path: dict = {}      # recording mbid -> relpath
_mbid_index_root: Optional[str] = None


def _read_file_mbid(path: str) -> str:
    """Return the musicbrainz_trackid tag of an audio file, or '' when absent/unreadable."""
    try:
        audio = mutagen.File(path, easy=True)
        if not audio:
            return ""
        values = audio.get("musicbrainz_trackid") or []
        return str(values[0]).strip() if values else ""
    except Exception:
        return ""


def _load_mbid_index_file() -> dict:
    try:
        with open(MBID_INDEX_FILE, "r") as fh:
            data = json.load(fh)
        files = data.get("files", {}) if isinstance(data, dict) else {}
        return files if isinstance(files, dict) else {}
    except Exception:
        return {}


def _save_mbid_index_file() -> None:
    try:
        folder = os.path.dirname(MBID_INDEX_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = MBID_INDEX_FILE + ".tmp"
        with open(tmp, "w") as fh:
            json.dump({"root": _mbid_index_root, "files": _mbid_index}, fh)
        os.replace(tmp, MBID_INDEX_FILE)
    except Exception as exc:
        logging.warning(f"\u26A0\uFE0F  [MBID] Could not save index to '{MBID_INDEX_FILE}': {exc}")


def load_mbid_index(music_path: str) -> None:
    """
    Build (or refresh) the recording-id index of every .flac/.mp3 under
    music_path. Call once per cycle: it re-reads tags only for files that are
    new or whose size/mtime changed, and forgets files that are gone.
    """
    global _mbid_index, _mbid_to_path, _mbid_index_root
    if not music_path or not os.path.isdir(music_path):
        _mbid_index, _mbid_to_path, _mbid_index_root = {}, {}, music_path
        return
    cached = _load_mbid_index_file() if _mbid_index_root != music_path else _mbid_index
    fresh: dict = {}
    reused = read = 0
    for dirpath, dirnames, filenames in os.walk(music_path):
        dirnames[:] = [d for d in dirnames if not d.startswith((".", "_"))]
        for name in filenames:
            if not name.lower().endswith(AUDIO_EXTS):
                continue
            full = os.path.join(dirpath, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, music_path)
            entry = cached.get(rel)
            if entry and entry.get("mtime") == st.st_mtime and entry.get("size") == st.st_size:
                fresh[rel] = entry
                reused += 1
                continue
            fresh[rel] = {"mbid": _read_file_mbid(full), "mtime": st.st_mtime, "size": st.st_size}
            read += 1
            if read % 1000 == 0:
                logging.info(f"[MBID] Reading tags... {read} files so far")
    _mbid_index, _mbid_index_root = fresh, music_path
    _mbid_to_path = {e["mbid"]: rel for rel, e in fresh.items() if e.get("mbid")}
    if read or set(fresh) != set(cached) or not os.path.exists(MBID_INDEX_FILE):
        _save_mbid_index_file()
    tagged = len(_mbid_to_path)
    logging.info(f"[MBID] Local index: {len(fresh)} file(s), {tagged} with a MusicBrainz id "
                 f"({read} tag(s) read, {reused} from cache)")
    if fresh and tagged < len(fresh) // 2:
        logging.info("[MBID] Most files have no MusicBrainz id yet: run tools/scripts/sanitize_tracks.py "
                     "once to tag them, new downloads are tagged automatically")


def find_by_mbid(mbid: str) -> Optional[str]:
    """Absolute path of the local file carrying this recording id, or None."""
    if not mbid or not _mbid_index_root:
        return None
    rel = _mbid_to_path.get(mbid)
    if not rel:
        return None
    full = os.path.join(_mbid_index_root, rel)
    if os.path.exists(full):
        return full
    _mbid_to_path.pop(mbid, None)
    _mbid_index.pop(rel, None)
    return None


def local_mbid_set() -> set:
    """All recording ids found in local file tags."""
    return set(_mbid_to_path)


def register_file_mbid(path: str, mbid: str) -> None:
    """Record a (just written) file in the index so the same cycle does not fetch it twice."""
    if not mbid or not _mbid_index_root:
        return
    try:
        st = os.stat(path)
    except OSError:
        return
    rel = os.path.relpath(path, _mbid_index_root)
    _mbid_index[rel] = {"mbid": mbid, "mtime": st.st_mtime, "size": st.st_size}
    _mbid_to_path[mbid] = rel
    _save_mbid_index_file()


def track_mb_ids(track: dict) -> dict:
    """
    Map a source track dict ({mbid, artist_mbid, release_mbid,
    release_group_mbid}) to the tag names mutagen understands. Empty ids are
    left out so an existing tag is never blanked.
    """
    pairs = (
        ("musicbrainz_trackid", track.get("mbid")),
        ("musicbrainz_artistid", track.get("artist_mbid")),
        ("musicbrainz_albumid", track.get("release_mbid")),
        ("musicbrainz_releasegroupid", track.get("release_group_mbid")),
    )
    return {k: str(v).strip() for k, v in pairs if v and str(v).strip()}


def _apply_mb_ids(audio, mb_ids: dict) -> None:
    for key in MB_TAG_KEYS:
        value = (mb_ids or {}).get(key)
        if value:
            audio[key] = value


def ensure_mbid_tag(path: str, mb_ids: dict, track_name: str = "") -> bool:
    """
    Backfill MusicBrainz ids into a file that already exists but was downloaded
    before ids were written (or came from elsewhere). Returns True when the
    file was changed. Never overwrites an existing recording id, and never
    gives the studio recording's id to a file whose own title tag says it is a
    concert recording (M16): that file is a wrong download to be replaced.
    """
    mbid = (mb_ids or {}).get("musicbrainz_trackid", "")
    if not mbid or not path or not os.path.isfile(path):
        return False
    try:
        audio = mutagen.File(path, easy=True)
        if audio is None:
            return False
        current = audio.get("musicbrainz_trackid") or []
        if current and str(current[0]).strip():
            register_file_mbid(path, str(current[0]).strip())
            return False
        emb_title = str((audio.get("title") or [""])[0])
        if looks_live(emb_title, track_name):
            logging.warning(f"\u26A0\uFE0F  [MBID] Not tagging '{os.path.basename(path)}' with the studio id: its title "
                            f"'{emb_title}' says it is a live recording. Run tools/scripts/sync_playlists_to_lb.py "
                            "to replace it, or rate it 1 star in Plex.")
            return False
        _apply_mb_ids(audio, mb_ids)
        audio.save()
        register_file_mbid(path, mbid)
        logging.debug(f"\U0001F3F7\uFE0F  [MBID] Tagged existing file with MusicBrainz id: '{os.path.basename(path)}'")
        return True
    except Exception as exc:
        logging.warning(f"\u26A0\uFE0F  [MBID] Could not tag '{path}': {exc}")
        return False


def find_track_in_directory(folder: str, track_title: str) -> Optional[str]:
    """
    Return the path of the file matching the track title inside folder
    (FLAC first, then MP3; filename match, then title-tag match), or None.
    """
    try:
        normalized_track = normalize_for_matching(track_title)

        for ext in AUDIO_EXTS:
            for filename in os.listdir(folder):
                if not filename.lower().endswith(ext):
                    continue
                filepath = os.path.join(folder, filename)
                if " - " in filename:
                    fn_track = filename.split(" - ", 1)[1].rsplit(".", 1)[0]
                    if normalize_for_matching(fn_track) == normalized_track:
                        logging.debug(f"Found existing {ext.upper()} by filename: '{filename}'")
                        return filepath
                try:
                    af = mutagen.File(filepath, easy=True)
                    if af:
                        tag_title = af.get("title", [None])[0]
                        if tag_title and normalize_for_matching(tag_title) == normalized_track:
                            logging.debug(f"Found existing {ext.upper()} by metadata: '{filename}'")
                            return filepath
                except Exception:
                    pass
    except FileNotFoundError:
        return None
    return None


def track_exists_in_directory(folder: str, track_title: str) -> bool:
    """
    Check FLAC first, then MP3 for the track (filename + metadata match).
    """
    return find_track_in_directory(folder, track_title) is not None


def find_and_rename_track_by_tag(folder: str, artist_name: str, track_title: str, expected_filepath: str) -> bool:
    """
    Scan audio files, match by metadata, and rename if found.
    """
    try:
        normalized_artist = normalize_for_matching(artist_name)
        normalized_track = normalize_for_matching(track_title)

        for filename in os.listdir(folder):
            if not (filename.lower().endswith(".flac") or filename.lower().endswith(".mp3")):
                continue
            current = os.path.join(folder, filename)
            try:
                af = mutagen.File(current, easy=True)
                if not af:
                    continue
            except Exception:
                continue

            tag_artist = af.get("artist", [None])[0]
            tag_title = af.get("title", [None])[0]
            if tag_artist and tag_title:
                if (normalize_for_matching(tag_artist) == normalized_artist and
                        normalize_for_matching(tag_title) == normalized_track):
                    logging.debug(f"Found track by metadata tag: '{filename}'")
                    if current != expected_filepath:
                        logging.warning(f"Renaming '{filename}' to '{os.path.basename(expected_filepath)}'")
                        os.rename(current, expected_filepath)
                    return True
    except FileNotFoundError:
        return False
    except Exception as e:
        logging.error(f"Error processing metadata in '{folder}': {e}")
    return False


def write_audio_metadata(filepath: str, artist: str, title: str, album: str = "", mb_ids: dict = None) -> bool:
    """
    Overwrite the embedded tags of a downloaded audio file with clean,
    source-of-truth metadata so Plex does not pick up YouTube junk such as
    "Official Video", "VEVO" or "RHINO".

    - Strips YouTube junk words from artist/title/album.
    - Maps missing/placeholder albums ("Unknown Album", "[standalone
      recordings]", ...) to "Single".
    - Clears YouTube-specific tags (synopsis, purl, comment, description).
    - Writes the MusicBrainz ids in mb_ids (see track_mb_ids) when given, so
      the file can be found by id afterwards.
    """
    if not artist and not title:
        return False
    artist = strip_track_prefix(strip_words(artist))
    title = strip_track_prefix(strip_words(title))
    album = normalize_album(strip_words(album))
    try:
        audio = mutagen.File(filepath, easy=True)
        if audio is None:
            logging.warning(f"\u26A0\uFE0F  [METADATA] Unsupported file for tagging: '{filepath}'")
            return False
        audio["title"] = title
        audio["artist"] = artist
        audio["albumartist"] = artist
        audio["album"] = album
        for key in YOUTUBE_JUNK_TAGS:
            try:
                audio.pop(key, None)
            except Exception:
                pass
        _apply_mb_ids(audio, mb_ids)
        audio.save()
        if mb_ids and mb_ids.get("musicbrainz_trackid"):
            register_file_mbid(filepath, mb_ids["musicbrainz_trackid"])
        logging.debug(f"\U0001F3F7\uFE0F  [METADATA] Tagged '{os.path.basename(filepath)}': {artist} - {title}"
                      + (f" [mbid {mb_ids['musicbrainz_trackid']}]" if mb_ids and mb_ids.get("musicbrainz_trackid") else ""))
        return True
    except Exception as exc:
        logging.warning(f"\u26A0\uFE0F  [METADATA] Failed to tag '{filepath}': {exc}")
        return False


def _ytdlp_error(proc) -> str:
    """The last ERROR line yt-dlp printed, shortened, or "" when it succeeded.
    This is what the failure list shows ("Video unavailable", "Sign in to confirm
    you're not a bot", "Requested format is not available"...)."""
    if proc.returncode == 0:
        return ""
    lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
    errors = [ln for ln in lines if ln.startswith("ERROR")] or lines
    if not errors:
        return f"yt-dlp exit code {proc.returncode}"
    msg = re.sub(r"^ERROR:\s*(\[[^\]]*\]\s*)?([A-Za-z0-9_-]{11}:\s*)?", "", errors[-1])  # drop "ERROR: [youtube] id: "
    return msg[:120]


def download_track(output_folder: str, track_name: str, artist_name: str, expected_filepath: str, playlist_name: str = "Unknown", album_name: str = "", expected_duration=None, quarantine_dir: str = None, mb_ids: dict = None):
    """
    Download a single track using YouTube search + yt-dlp.
    Format is determined by PREFER_FLAC (default: true).

    Validates the download (title match at search time, plus duration and
    embedded-metadata checks after download) and quarantines wrong videos.
    """
    download_stats["downloads_attempted"] += 1
    ytdlp_log_level = (os.environ.get("LOG_LEVEL") or "INFO").upper()
    prefer_flac = (os.environ.get("PREFER_FLAC") or "true").lower() in ["true", "1", "yes"]

    if not quarantine_dir:
        quarantine_dir = os.path.join(output_folder, "_quarantine")

    files_before = set()
    if os.path.exists(output_folder):
        files_before = set(os.listdir(output_folder))

    logging.debug(f"\U0001F50D [{playlist_name}] Searching YouTube for '{artist_name} - {track_name}'...")

    youtube_url = search_youtube_for_track(artist_name, track_name)
    if not youtube_url:
        logging.error(f"\U0000274C [{playlist_name}] No YouTube result for '{artist_name} - {track_name}'")
        track_download_failure(playlist_name, artist_name, track_name, "no YouTube video matched the title")
        return False

    last_error = ""
    try:
        output_filename = f"{sanitizeFilename(artist_name)} - {sanitizeFilename(track_name)}.%(ext)s"
        output_path = os.path.join(output_folder, output_filename)

        if prefer_flac:
            fmt = "bestaudio[ext=flac]/bestaudio[acodec*=flac]/bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best[height<=480]"
            audio_format = "flac"
        else:
            fmt = "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best[height<=480]"
            audio_format = "mp3"

        cmd = _build_ytdlp_cmd(fmt, audio_format, output_path, ytdlp_log_level)
        cmd.append(youtube_url)

        logging.debug(f"\U0001F4E5 [{playlist_name}] Downloading '{artist_name} - {track_name}'...")
        capture = ytdlp_log_level != "DEBUG"
        proc = subprocess.run(cmd, capture_output=capture, text=True, timeout=300)
        last_error = _ytdlp_error(proc)

        if proc.returncode == 0:
            new_audio = _check_new_audio_files(output_folder, files_before)
            if new_audio:
                for f in new_audio:
                    filepath = os.path.join(output_folder, f)
                    ok, reason = _download_is_valid(filepath, artist_name, track_name, expected_duration)
                    fp_tags = {}
                    if ok:
                        ok, reason, fp_tags = _fingerprint_check(filepath, artist_name, track_name, mb_ids)
                    if not ok:
                        _quarantine_file(filepath, quarantine_dir, reason)
                        track_download_failure(playlist_name, artist_name, track_name, f"quarantined: {reason}")
                        return False
                    write_audio_metadata(filepath, artist_name, track_name, album_name, dict(mb_ids or {}, **fp_tags))
                    logging.debug(f"\U00002705 [{playlist_name}] Downloaded: {f}")
                track_download_success(playlist_name, artist_name, track_name)
                return True

        if prefer_flac:
            logging.debug(f"\U0001F504 [{playlist_name}] FLAC failed, trying MP3 fallback for '{artist_name} - {track_name}'...")
            cmd_mp3 = _build_ytdlp_cmd(
                "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best[height<=480]",
                "mp3", output_path, ytdlp_log_level
            )
            cmd_mp3.append(youtube_url)
            proc_mp3 = subprocess.run(cmd_mp3, capture_output=capture, text=True, timeout=300)
            last_error = _ytdlp_error(proc_mp3) or last_error
            if proc_mp3.returncode == 0:
                new_audio = _check_new_audio_files(output_folder, files_before)
                if new_audio:
                    for f in new_audio:
                        filepath = os.path.join(output_folder, f)
                        ok, reason = _download_is_valid(filepath, artist_name, track_name, expected_duration)
                        fp_tags = {}
                        if ok:
                            ok, reason, fp_tags = _fingerprint_check(filepath, artist_name, track_name, mb_ids)
                        if not ok:
                            _quarantine_file(filepath, quarantine_dir, reason)
                            track_download_failure(playlist_name, artist_name, track_name, f"quarantined: {reason}")
                            return False
                        write_audio_metadata(filepath, artist_name, track_name, album_name, dict(mb_ids or {}, **fp_tags))
                        logging.debug(f"\U00002705 [{playlist_name}] Downloaded (MP3 fallback): {f}")
                    track_download_success(playlist_name, artist_name, track_name)
                    return True

    except subprocess.TimeoutExpired:
        logging.error(f"\U0000274C [{playlist_name}] Download timeout for '{artist_name} - {track_name}'")
        last_error = "download timed out after 300s"
    except Exception as e:
        logging.error(f"\U0000274C [{playlist_name}] Download error for '{artist_name} - {track_name}': {e}")
        last_error = f"error: {e}"

    logging.error(f"\U0000274C [{playlist_name}] All download methods failed for '{artist_name} - {track_name}'"
                  + (f": {last_error}" if last_error else ""))
    track_download_failure(playlist_name, artist_name, track_name, last_error or "yt-dlp produced no audio file")
    return False


def _build_ytdlp_cmd(fmt: str, audio_format: str, output_path: str, log_level: str) -> list:
    cmd = [
        sys.executable, "-m", "yt_dlp",
        "--format", fmt,
        "--extract-audio",
        "--audio-format", audio_format,
        "--audio-quality", "0",
        "--output", output_path,
        "--no-playlist",
        "--embed-metadata",
        "--ignore-errors",
        "--no-post-overwrites",
        "--prefer-free-formats",
    ]
    try:
        ffmpeg_result = subprocess.run(["which", "ffmpeg"], capture_output=True, text=True)
        if ffmpeg_result.returncode == 0:
            cmd.extend(["--ffmpeg-location", ffmpeg_result.stdout.strip()])
    except Exception:
        pass

    if log_level == "DEBUG":
        cmd.append("--verbose")
    elif log_level in ("ERROR", "WARNING"):
        cmd.append("--quiet")
    else:
        cmd.append("--no-warnings")
    return cmd


def _check_new_audio_files(folder: str, files_before: set) -> list:
    if not os.path.exists(folder):
        return []
    files_after = set(os.listdir(folder))
    new_files = files_after - files_before
    return [f for f in new_files if f.lower().endswith(".flac") or f.lower().endswith(".mp3")]


def _smart_title(word: str) -> str:
    """Capitalize a word, preserving all-caps acronyms (ACDC, ABBA).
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


def sanitizeFilename(name: str) -> str:
    """Filesystem-safe name matching sanitize_tracks.py (AC/DC -> ACDC, rain_dead -> Rain Dead)."""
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
    for char in '<>:"|?*':
        name = name.replace(char, "")
    words = re.split(r"\s+", name)
    return " ".join(_smart_title(w) for w in words if w)


def get_one_star_tracks(plex: PlexServer, library_name: str) -> List[Dict]:
    """
    Retrieve all tracks from a Plex library section that have a 1-star rating.
    """
    logging.debug(f"\U0001F5D1\uFE0F  [CLEANUP] Scanning library '{library_name}' for 1-star tracks...")
    one_star_tracks = []
    try:
        music_library = plex.library.section(library_name)
        for track in music_library.searchTracks():
            if hasattr(track, "userRating") and track.userRating in [1.0, 2.0]:
                one_star_tracks.append({
                    "plex_track": track,
                    "title": track.title,
                    "artist": track.artist().title if track.artist() else "Unknown",
                })
        logging.debug(f"\U0001F5D1\uFE0F  [CLEANUP] Found {len(one_star_tracks)} 1-star tracks in '{library_name}'")
    except Exception as e:
        logging.error(f"\U0000274C [CLEANUP] Error scanning library '{library_name}': {e}")
    return one_star_tracks


def delete_plex_track(track, playlist_name: str = "Unknown") -> bool:
    """
    Delete a track from the Plex library and filesystem. Returns True on success.
    """
    track_title = track.title
    artist_name = track.artist().title if hasattr(track, 'artist') and track.artist() else "Unknown"
    try:
        track.delete()
        logging.debug(f"\U0001F5D1\uFE0F  [CLEANUP] Deleted from Plex: '{track_title}'")
        track_deletion_success(playlist_name, artist_name, track_title)
        return True
    except Exception as e:
        logging.error(f"\U0000274C [CLEANUP] Failed to delete '{track_title}': {e}")
        track_deletion_failure()
        return False


download_stats = {
    "downloads_attempted": 0,
    "downloads_successful": 0,
    "downloads_failed": 0,
    "tracks_deleted": 0,
    "delete_failures": 0,
    "downloaded_tracks": [],
    "deleted_tracks": [],
    "failed_tracks": [],
    "quarantine_skipped": [],
    "set_aside_skipped": [],
}


def reset_stats():
    global download_stats
    step_failures.clear()
    download_stats = {
        "downloads_attempted": 0,
        "downloads_successful": 0,
        "downloads_failed": 0,
        "tracks_deleted": 0,
        "delete_failures": 0,
        "downloaded_tracks": [],
        "deleted_tracks": [],
        "failed_tracks": [],
        "quarantine_skipped": [],
        "set_aside_skipped": [],
    }


def track_download_success(playlist="", artist="", track=""):
    download_stats["downloads_successful"] += 1
    if playlist and artist and track:
        download_stats["downloaded_tracks"].append({"playlist": playlist, "artist": artist, "track": track})


def track_download_failure(playlist="", artist="", track="", reason=""):
    download_stats["downloads_failed"] += 1
    if playlist and artist and track:
        download_stats["failed_tracks"].append({"playlist": playlist, "artist": artist, "track": track,
                                                "reason": reason})


def track_deletion_success(library="", artist="", track=""):
    download_stats["tracks_deleted"] += 1
    if library and artist and track:
        download_stats["deleted_tracks"].append({"library": library, "artist": artist, "track": track})


def track_deletion_failure():
    download_stats["delete_failures"] += 1


def print_sync_recap(elapsed: float = None):
    sep = "=" * 52
    lines = [
        "",
        f"\U0001F4CA {sep}",
        "\U0001F4CA  SYNC CYCLE RECAP" + (f"  ({int(elapsed) // 60}m {int(elapsed) % 60:02d}s)" if elapsed is not None else ""),
        f"\U0001F4CA {sep}",
        f"  \U0001F4E5 Downloads:  {download_stats['downloads_successful']}/{download_stats['downloads_attempted']} successful",
        f"  \U0001F5D1\uFE0F  Deleted:    {download_stats['tracks_deleted']} tracks",
    ]
    if download_stats["downloads_attempted"] > 0:
        rate = (download_stats["downloads_successful"] / download_stats["downloads_attempted"]) * 100
        lines.append(f"  \U0001F3AF Success Rate: {rate:.1f}%")

    if download_stats["downloaded_tracks"]:
        lines.append("")
        by_playlist = {}
        for entry in download_stats["downloaded_tracks"]:
            by_playlist.setdefault(entry["playlist"], []).append(entry)
        for playlist, entries in by_playlist.items():
            lines.append(f"  \U00002705 [{playlist}] Downloaded:")
            for e in entries:
                lines.append(f"     - {e['artist']} - {e['track']}")

    if download_stats["failed_tracks"]:
        lines.append("")
        by_playlist = {}
        for entry in download_stats["failed_tracks"]:
            by_playlist.setdefault(entry["playlist"], []).append(entry)
        for playlist, entries in by_playlist.items():
            lines.append(f"  \U0000274C [{playlist}] Failed:")
            for e in entries:
                why = f"  ({e['reason']})" if e.get("reason") else ""
                lines.append(f"     - {e['artist']} - {e['track']}{why}")

    if download_stats["quarantine_skipped"]:
        lines.append("")
        lines.append(f"  \U0001F6AB Not retried, a wrong download of it sits in quarantine ({len(download_stats['quarantine_skipped'])}); "
                     "delete that file from the quarantine folder to try again:")
        for e in download_stats["quarantine_skipped"]:
            lines.append(f"     - [{e['playlist']}] {e['artist']} - {e['track']}")

    if download_stats["set_aside_skipped"]:
        set_aside_count = len(download_stats["set_aside_skipped"])
        lines.append("")
        lines.append(
            f"  \U0001F6AB Not downloaded, a copy of it is set aside in the playlist's "
            f"_quarantine or _review folder ({set_aside_count}):"
        )
        for e in download_stats["set_aside_skipped"]:
            lines.append(f"     - [{e['playlist']}] {e['artist']} - {e['track']}")

    if download_stats["deleted_tracks"]:
        lines.append("")
        by_library = {}
        for entry in download_stats["deleted_tracks"]:
            by_library.setdefault(entry["library"], []).append(entry)
        for library, entries in by_library.items():
            lines.append(f"  \U0001F5D1\uFE0F  [CLEANUP] Deleted from '{library}':")
            for e in entries:
                lines.append(f"     - {e['artist']} - {e['track']}")

    if step_failures:
        # A step that failed did not check anything: never report that as "up to date".
        lines.append("")
        lines.append(f"  \u26A0\uFE0F  Not finished this cycle, tried again in the next one ({len(step_failures)}):")
        for step, reason in step_failures:
            lines.append(f"     - {step}: {reason}")
    elif not any([download_stats["downloaded_tracks"], download_stats["failed_tracks"], download_stats["deleted_tracks"]]):
        lines.append("")
        lines.append("  \U00002705 Nothing to do - all playlists up to date.")

    lines.append(f"\U0001F4CA {sep}")
    logging.info("\n".join(lines))
