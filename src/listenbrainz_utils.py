"""
listenbrainz_utils.py - ListenBrainz API integration for Plex-Track-Manager

Handles:
- Syncing Plex playlists (from JSON + live server) to ListenBrainz
- Checking LB playlists for tracks missing from Plex
- Removing 1-star tracks from all ListenBrainz playlists they appear in
- Sending Plex play history (listens) and loved tracks to ListenBrainz
- Building Discover Weekly and Release Radar from ListenBrainz recommendations
"""

import json
import logging
import re
import unicodedata
import os
import time
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

import musicbrainzngs
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from acoustid_client import PLACEHOLDER_ARTIST_IDS, is_placeholder, is_special_purpose
from common_utils import (
    load_sync_state,
    save_sync_state,
    filter_already_recommended,
    record_recommended_tracks,
    record_step_failure,
)

# musicbrainzngs refuses requests until a user agent is set; lastfm_utils sets its own too.
musicbrainzngs.set_useragent("Plex-Track-Manager", "0.7", "https://github.com/NyanCod3r/Plex-Track-Manager")
logging.getLogger("musicbrainzngs").setLevel(logging.WARNING)

LB_API_BASE = "https://api.listenbrainz.org"
MB_API_BASE = "https://musicbrainz.org/ws/2"
MB_USER_AGENT = "plex-track-manager/1.0 (https://github.com/NyanCod3r/Plex-Track-Manager)"
MAX_TRACKS_PER_ADD = 100
MB_RATE_LIMIT = 1.0
MB_MAX_INTERVAL = 16.0       # widest gap between requests while MusicBrainz is busy
MB_SEARCH_LIMIT = 25  # hits per search: the plain album version must be on the page, after demos, edits and promos
MB_MAX_ATTEMPTS = 3          # tries per search when MusicBrainz answers 503/429 or the network fails
MB_MAX_RETRY_WAIT = 10       # seconds; Retry-After is honoured up to this
MB_TRIP_AFTER = 3            # consecutive failed searches before lookups are paused
MB_COOL_OFF = 1800           # seconds lookups stay paused once tripped
MB_MISS_MAX_AGE = 30 * 24 * 3600  # seconds a checked "no such recording" is trusted
MB_MISS_PREFIX = "miss\x1e"  # cache-file key of a checked miss; value: time checked
LISTENS_PER_REQUEST = 100
LB_NOT_JSON_WAITS = (10, 20, 30)  # seconds before a GET is asked again when its answer is not JSON

_mb_cache: dict = {}         # (artist, title) -> mbid, or "" when MusicBrainz has no such recording
_mb_miss_checked: dict = {}  # (artist, title) -> time a "" in _mb_cache was checked
# Studio recordings found for concert tracks live in the same cache under a
# prefixed key, so they persist (a miss too, as STUDIO_MISS) without counting
# as "this recording is in Plex": the whole point is that it is not yet.
STUDIO_KEY_PREFIX = "studio\x1e"
STUDIO_MISS = "-"
_mb_last_request: float = 0.0
_mb_interval: float = MB_RATE_LIMIT  # doubles on every busy answer, halves on every hit
_mb_consecutive_failures = 0
_mb_down_until: float = 0.0
mb_stats = {"unreachable": 0}   # lookups skipped this cycle because MusicBrainz could not be reached


def _make_session() -> requests.Session:
    """
    Create a requests.Session with retry-on-connection-reset behaviour. Only
    GETs are re-sent: a POST the server may already have applied must not be
    repeated (/item/delete removes by position, so a repeat deletes the next
    song; /item/add appends, so a repeat adds the tracks twice).
    """
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=2,
        status_forcelist=[500, 502, 504],
        allowed_methods=["GET"],
        other=0,  # errors urllib3 cannot classify (TLS errors while reading the answer) ignore allowed_methods
        raise_on_status=False,
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


_session: requests.Session = _make_session()


def _load_mb_cache(path: str) -> None:
    """Load the persistent MB MBID cache from a JSON file into memory."""
    global _mb_cache, _mb_miss_checked
    if not path or not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        # A plain empty value may be a real "no such recording" or a lookup that
        # failed in an older version, so it is not trusted. A miss this version
        # checked is stored with the time of the check under MB_MISS_PREFIX and
        # trusted until it is MB_MISS_MAX_AGE old; then it is looked up again.
        now = time.time()
        hits, misses = {}, {}
        for k, v in raw.items():
            if k.startswith(MB_MISS_PREFIX):
                if isinstance(v, (int, float)) and now - v < MB_MISS_MAX_AGE:
                    misses[tuple(k[len(MB_MISS_PREFIX):].split("\x1f", 1))] = v
            elif v:
                hits[tuple(k.split("\x1f", 1))] = v
        _mb_cache = {**hits, **{key: "" for key in misses}}
        _mb_miss_checked = misses
        logging.debug(f"[LB] Loaded {len(_mb_cache)} MB cache entries from {path}")
    except Exception as exc:
        logging.warning(f"[LB] Could not load MB cache from '{path}': {exc}")


def _save_mb_cache(path: str) -> None:
    """Persist the in-memory MB MBID cache to a JSON file."""
    if not path:
        return
    try:
        serializable = {f"{k[0]}\x1f{k[1]}": v for k, v in _mb_cache.items() if v}
        for k, checked in _mb_miss_checked.items():
            if _mb_cache.get(k) == "":
                serializable[f"{MB_MISS_PREFIX}{k[0]}\x1f{k[1]}"] = checked
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(serializable, fh)
    except Exception as exc:
        logging.warning(f"[LB] Could not save MB cache to '{path}': {exc}")


def get_plex_mbid_set() -> set:
    """
    Return the set of all non-empty MBIDs in the MB cache.
    Every MBID here corresponds to a Plex track that was resolved during a
    previous sync cycle, so if an LB track's MBID is in this set, it is
    already present in the Plex library.
    """
    return {v for k, v in _mb_cache.items() if v and not k[0].startswith(STUDIO_KEY_PREFIX)}


def _save_unmatched(unmatched_dir: str, playlist_name: str, tracks: list) -> None:
    """Write unmatched tracks for a single playlist to <unmatched_dir>/<playlist_name>.json."""
    if not unmatched_dir or not tracks:
        return
    try:
        os.makedirs(unmatched_dir, exist_ok=True)
        safe_name = playlist_name.replace("/", "_").replace("\\", "_")
        path = os.path.join(unmatched_dir, f"{safe_name}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(tracks, fh, indent=2)
        logging.debug(f"[LB] Saved {len(tracks)} unmatched tracks to {path}")
    except Exception as exc:
        logging.warning(f"[LB] Could not save unmatched tracks for '{playlist_name}': {exc}")


def _lb_headers(lb_token: str) -> dict:
    return {
        "Authorization": f"Token {lb_token}",
        "Content-Type": "application/json",
    }


def _normalize(text: str) -> str:
    """Lower-case words only: punctuation goes, typographic or not ("Surfin’ Bird" == "Surfin' Bird")."""
    if not text:
        return ""
    t = str(text).lower().replace("_", "")
    for sym, word in (("&", "and"), ("+", "and"), ("@", "at"), ("#", "number"), ("%", "percent")):
        t = t.replace(sym, word)  # as file names spell them (sanitizeFilename)
    t = unicodedata.normalize("NFKD", t)
    t = re.sub(r"[^\w\s]+", "", "".join(c for c in t if not unicodedata.combining(c)))
    return " ".join(t.split())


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


def _bare(text: str) -> str:
    """Normalized text without bracketed qualifiers: 'Snowblind (2009 Remaster)' -> 'snowblind'."""
    return _normalize(re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", text or ""))


def _credit_names(rec: dict) -> list:
    """Every way the artist credit of a recording can be read: each credited artist and the whole credit."""
    credit = rec.get("artist-credit") or []
    names = []
    for c in credit:
        if isinstance(c, dict):
            names.append(c.get("name") or "")
            names.append((c.get("artist") or {}).get("name") or "")
    names.append("".join((c.get("name") or "") + (c.get("joinphrase") or "") for c in credit if isinstance(c, dict)))
    return [n for n in names if n]


def _is_this_song(rec: dict, artist: str, title: str) -> bool:
    """True when the recording's title and artist credit are the ones asked for (ignoring case,
    punctuation and bracketed qualifiers), so a cover or a different song never passes."""
    if _bare(rec.get("title") or "") != _bare(title):
        return False
    want = _artist_key(artist)
    return any(_artist_key(n) == want for n in _credit_names(rec))


def _artist_key(name: str) -> str:
    """Artist names compared without a leading article: 'Rolling Stones' is 'The Rolling Stones'."""
    return _normalize(re.sub(r"^\s*the\s+", "", str(name or ""), flags=re.IGNORECASE))


def _is_live_recording(rec: dict, asked_title: str = "") -> bool:
    """
    True when a MusicBrainz recording is a concert recording: its title or
    disambiguation says so, or every release it appears on is a live release
    (release-group secondary type "Live"). asked_title keeps a song that is
    itself called "Live Wire" from counting.
    """
    from plex_utils import looks_live
    if looks_live(rec.get("title") or "", asked_title):
        return True
    if "live" in _normalize(rec.get("disambiguation") or "").split():
        return True
    types = []
    for rel in rec.get("releases") or []:
        rg = rel.get("release-group") or {}
        types.append({str(t).lower() for t in (rg.get("secondary-types") or [])})
    return bool(types) and all("live" in t for t in types)


# Words that mark a recording as a variant of the song, not the song itself.
_VARIANT_WORDS = re.compile(r"\b(demo|instrumental|edit|edited|mix|remix|version|rehearsal|take|outtake|acoustic|"
                            r"radio|karaoke|a cappella|acapella|alternate|rough|early)\b", re.IGNORECASE)


def _recording_rank(rec: dict, title: str) -> int:
    """
    How well a MusicBrainz recording stands for *the* studio recording of
    title (higher is better): the exact title rather than "Orion (instrumental)",
    no disambiguation such as "1985 demo" or "bootleg edited version", and an
    official release on a plain studio album, single or EP rather than only on
    a compilation. Search order alone puts demos and bootleg edits first.
    Must stay identical to sanitize_tracks._recording_rank (parity test).
    """
    rank = 0
    rec_title = rec.get("title") or ""
    if _normalize(rec_title) == _normalize(title):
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


def _pick_qualified_recording(recs: list, artist: str, candidates: list) -> str:
    """
    The best studio recording whose title is the asked title with some of its
    trailing qualifiers dropped, each dropped qualifier being explained by the
    hit (qualifier_explained). Shorter titles are tried last. "" when none.
    """
    for cand, dropped in candidates[1:]:
        ok = [rec for rec in recs
              if _is_this_song(rec, artist, cand) and not _is_live_recording(rec, cand)
              and all(qualifier_explained(q, rec) for q in dropped)]
        if ok:
            return max(ok, key=lambda rec: _recording_rank(rec, cand)).get("id", "")
    return ""


def _pick_recording(recs: list, artist: str, title: str, exact_only: bool, studio_only: bool = False) -> str:
    """
    The MBID of the recording that is really this song, preferring a studio
    recording over a concert one (M16) and, among those, the plain album
    version over demos, edits and compilation-only variants (_recording_rank).
    With exact_only False the first hit is accepted when none matches exactly
    (a strict artist-filtered query); with studio_only True only a studio
    recording is ever returned.
    """
    exact = [rec for rec in recs if _is_this_song(rec, artist, title)]
    studio = [rec for rec in exact if not _is_live_recording(rec, title)]
    if studio:
        return max(studio, key=lambda rec: _recording_rank(rec, title)).get("id", "")
    if studio_only:
        return ""
    if exact:
        return exact[0].get("id", "")
    if exact_only or not recs:
        return ""
    return recs[0].get("id", "")


def _placeholder_recording(rec: dict) -> bool:
    """A MusicBrainz recording that is no real song: titled or credited like a placeholder ("Various Artists"
    by MYTK, anything by "[unknown]"). Identical to sanitize_tracks._placeholder_recording (parity test)."""
    if is_placeholder(rec.get("title") or ""):
        return True
    for credit in rec.get("artist-credit") or []:
        if isinstance(credit, dict):
            artist = credit.get("artist") or {}
            if is_placeholder(credit.get("name") or "") or is_placeholder(artist.get("name") or "") \
                    or artist.get("id") in PLACEHOLDER_ARTIST_IDS:
                return True
    return False


def _mb_search(query: str) -> Optional[list]:
    """
    Execute one MusicBrainz recording search.
    Returns the recordings (possibly []), or None when MusicBrainz could not be
    reached (503 "busy", 429, 5xx, network error) after MB_MAX_ATTEMPTS tries.
    A None must never be cached as a miss. Placeholder recordings are dropped.
    """
    global _mb_last_request, _mb_consecutive_failures, _mb_down_until, _mb_interval
    now = time.time()
    if now < _mb_down_until:
        return None
    for attempt in range(MB_MAX_ATTEMPTS):
        elapsed = time.time() - _mb_last_request
        if elapsed < _mb_interval:
            time.sleep(_mb_interval - elapsed)
        wait = min(2 * (attempt + 1), MB_MAX_RETRY_WAIT)
        try:
            resp = _session.get(
                f"{MB_API_BASE}/recording/",
                params={"query": query, "fmt": "json", "limit": MB_SEARCH_LIMIT},
                headers={"User-Agent": MB_USER_AGENT},
                timeout=15,
            )
            _mb_last_request = time.time()
            if resp.status_code == 200:
                _mb_consecutive_failures = 0
                _mb_interval = max(MB_RATE_LIMIT, _mb_interval / 2)
                return [rec for rec in (resp.json().get("recordings", []) or []) if not _placeholder_recording(rec)]
            if resp.status_code in (429, 503) or resp.status_code >= 500:
                # MusicBrainz says how long to wait; its servers shed load with 503s.
                # Every busy answer also doubles the gap before any next request.
                _mb_interval = min(_mb_interval * 2, MB_MAX_INTERVAL)
                try:
                    wait = min(max(int(resp.headers.get("Retry-After", 1)), 1), MB_MAX_RETRY_WAIT) + attempt
                except ValueError:
                    pass
                reason = f"HTTP {resp.status_code}"
            else:
                # 400 etc.: the query itself is rejected, retrying will not help.
                logging.debug(f"[MB] Search rejected ({resp.status_code}) for {query!r}")
                _mb_consecutive_failures = 0
                return []
        except requests.RequestException as exc:
            _mb_last_request = time.time()
            reason = str(exc)
        log = logging.info if attempt >= 2 else logging.debug  # a long stall must show in the normal log
        log(f"[MB] MusicBrainz {reason}, attempt {attempt + 1}/{MB_MAX_ATTEMPTS} for {query!r}, waiting {wait}s")
        time.sleep(wait)
    _mb_consecutive_failures += 1
    if _mb_consecutive_failures >= MB_TRIP_AFTER:
        _mb_down_until = time.time() + MB_COOL_OFF
        _mb_consecutive_failures = 0
        logging.warning(f"[MB] MusicBrainz unreachable ({reason}) {MB_TRIP_AFTER} times in a row: "
                        f"pausing lookups for {MB_COOL_OFF // 60} min, affected tracks are retried next cycle")
    return None


def _strict_query(artist: str, title: str) -> str:
    """
    The artist-filtered recording search. Unless the title itself asks for a
    concert recording ("Orion (Live)", not "Live Wire"), recordings that only
    exist on live releases are excluded in the query: a well-known song has
    dozens of concert recordings that outrank its studio version, so a page of
    hits may otherwise hold no studio recording at all (M16).
    """
    query = f'recording:"{title}" AND artist:"{artist}"'
    if not _live_qualified(title, artist):
        query += " AND NOT secondarytype:live"
    return query


def _lookup_mbid(artist: str, title: str) -> Optional[str]:
    """
    Look up a MusicBrainz recording MBID for the given artist and title.
    Tries a strict artist-filtered search first, preferring the hit whose title
    is exactly this song; then a looser full-text fallback whose hits are only
    accepted when both title and artist credit match, so a cover or a different
    song by a similar name is never returned.
    Rate-limited to 1 request/second. Results cached in memory.
    Returns the MBID, "" when MusicBrainz has no such recording (cached), or
    None when MusicBrainz could not be reached (not cached, counted in
    mb_stats["unreachable"], so the next cycle tries again).
    """
    if is_placeholder(artist) or is_placeholder(title):
        return ""  # "Various Artists" (a compilation's album artist), "Unknown Artist": no song can be looked up by it
    cache_key = (_normalize(artist), _normalize(title))
    checked = _mb_miss_checked.get(cache_key)
    fresh = checked is None or time.time() - checked < MB_MISS_MAX_AGE
    if cache_key in _mb_cache and fresh:
        return _mb_cache[cache_key]
    title = drop_filler_qualifier(title)  # "Song - Mix", "Song (Original Mix)": ask for "Song"

    recs = _mb_search(_strict_query(artist, title))
    if recs is None:
        mb_stats["unreachable"] += 1
        return None
    mbid = _pick_recording(recs, artist, title, exact_only=False)
    if not mbid:
        loose = _mb_search(f'{title} {artist}')
        if loose is None:
            mb_stats["unreachable"] += 1
            return None
        mbid = _pick_recording(loose, artist, title, exact_only=True)
        if loose and not mbid:
            logging.debug(f"[MB] Loose search for '{artist} - {title}' only found other songs, treating as no match")

    if not mbid:
        # "Puercos (Pigs) - Spanish Version" is MusicBrainz's "Puercos" ('spanish
        # edit of "Pigs"'), "Highway 49 (feat. Eric Clapton)" its "Highway 49":
        # ask for the title without its qualifiers and accept a hit only when
        # every dropped qualifier is explained by it.
        candidates = title_candidates(title)
        if len(candidates) > 1:
            recs = _mb_search(_strict_query(artist, candidates[-1][0]))
            if recs is None:
                mb_stats["unreachable"] += 1
                return None
            mbid = _pick_qualified_recording(recs, artist, candidates)
            if mbid:
                logging.debug(f"[MB] '{artist} - {title}' matched as '{candidates[-1][0]}' with its qualifiers explained")

    if not mbid and _looks_like_channel(artist):
        # "Queen Official - ...", "MUDDYWATERSVEVO - Mannish Boy": the artist
        # field holds a YouTube channel name. First the name without its
        # channel suffix as the artist; then the title alone, accepting the
        # recording whose artist is spelled inside the channel name.
        bare = _channel_artist(artist)
        if bare:
            recs = _mb_search(_strict_query(bare, title))
            if recs is None:
                mb_stats["unreachable"] += 1
                return None
            mbid = _pick_recording(recs, bare, title, exact_only=True)
        if not mbid:
            by_title = _mb_search(f'recording:"{title}" AND NOT secondarytype:live')
            if by_title is None:
                mb_stats["unreachable"] += 1
                return None
            mbid = _pick_channel_recording(by_title, artist, title)
        if mbid:
            logging.debug(f"[MB] '{artist}' read as a channel name: '{title}' matched by title and artist spelling")

    _mb_cache[cache_key] = mbid
    if mbid:
        _mb_miss_checked.pop(cache_key, None)
    else:
        _mb_miss_checked[cache_key] = time.time()  # trusted for MB_MISS_MAX_AGE
    return mbid


# "Queen Official", "MUDDYWATERSVEVO": a channel word at the end, after a space or glued to at least five letters.
_CHANNEL_SUFFIX = re.compile(r"(?:\s+|(?<=[A-Za-z0-9]{5}))(?:vevo|official|tv|records|music|channel|topic|hd|hq)\s*$",
                             re.IGNORECASE)


def _looks_like_channel(artist: str) -> bool:
    """
    An artist field that may be a YouTube channel name rather than an artist:
    one long word ("MUDDYWATERSVEVO", "trebusckar") or a channel suffix
    ("Queen Official"). Short names like "KEXP" or "Dior" are not.
    """
    text = str(artist or "").strip()
    return bool(text) and ((" " not in text and len(_compact(text)) >= 8) or bool(_CHANNEL_SUFFIX.search(text)))


def _channel_artist(artist: str) -> str:
    """'Queen Official' -> 'Queen', 'MUDDYWATERSVEVO' -> 'MUDDYWATERS'; "" when nothing was stripped."""
    bare = _CHANNEL_SUFFIX.sub("", str(artist or "")).strip(" -_|")
    return bare if bare and bare != str(artist or "").strip() else ""


def _compact(text: str) -> str:
    """Letters and digits only, lowercase: 'Muddy Waters' -> 'muddywaters'."""
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def _pick_channel_recording(recs: list, channel: str, title: str) -> str:
    """
    Among title-only search hits, the best studio recording of exactly this
    title whose artist name (at least five letters) is spelled inside the
    channel name: 'muddywaters' in 'muddywatersvevo'. "" when none is.
    """
    want = _normalize(title)
    chan = _compact(channel)
    found = []
    for rec in recs:
        if _normalize(rec.get("title") or "") != want:
            continue
        credits = rec.get("artist-credit") or []
        name = ""
        if credits and isinstance(credits[0], dict):
            name = credits[0].get("name") or (credits[0].get("artist") or {}).get("name") or ""
        key = _compact(name)
        if len(key) >= 5 and key in chan and not _is_live_recording(rec, title):
            found.append(rec)
    if not found:
        return ""
    return max(found, key=lambda r: _recording_rank(r, title)).get("id") or ""


_LIVE_SEPARATORS = re.compile(r"\s+(?:-|\u2013|\||/)\s+|:\s+")


def _studio_title(title: str, artist: str = "") -> str:
    """
    The song a live-qualified title is a recording of:
    'Orion (Turin, Italy - February 10, 2018)' -> 'Orion',
    'One - Live at Wembley 1992' -> 'One', 'Metallica: Orion (Live)' -> 'Orion'.
    A title without a live qualifier ('Live and Let Die') comes back unchanged.
    """
    from plex_utils import _LIVE_RE
    text = str(title or "")
    text = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]",
                  lambda m: "" if _LIVE_RE.search(m.group(0)) else m.group(0), text)
    parts = _LIVE_SEPARATORS.split(text)
    while len(parts) > 1 and _LIVE_RE.search(parts[-1]):
        parts.pop()
    text = parts[-1] if len(parts) == 1 else " - ".join(parts)
    text = re.sub(r"\s+live\s+(?:at|in|from|on)\b.*$", "", text, flags=re.IGNORECASE)
    if artist and len(parts) > 1 and _normalize(parts[0]) == _normalize(artist):
        text = " - ".join(parts[1:])  # "Metallica - Orion" with the artist repeated
    return text.strip(" -\u2013|/:")


def _live_qualified(title: str, artist: str = "") -> bool:
    """True when the title says this is a concert recording of some other song."""
    from plex_utils import looks_live
    clean = _studio_title(title, artist)
    return bool(clean) and looks_live(title) and _normalize(clean) != _normalize(title)


def _studio_key(artist: str, title: str) -> tuple:
    return (STUDIO_KEY_PREFIX + _normalize(artist), _normalize(title))


def _lookup_studio_mbid(artist: str, title: str) -> Optional[str]:
    """
    The id of the studio recording of this song. Asked of MusicBrainz once,
    ignoring the plain name cache (it may hold a concert recording from an
    older, looser lookup), and remembered under a studio key, a miss included,
    so a concert track costs one lookup in its life and not one per cycle. The
    plain entry for the clean title is dropped rather than set to the studio
    id: that id in the plain cache would count as "already in Plex" and the
    studio track would never be downloaded. "" when MusicBrainz has no studio
    recording of it, None when MusicBrainz could not be reached.
    """
    key = _studio_key(artist, title)
    if key in _mb_cache:
        return "" if _mb_cache[key] == STUDIO_MISS else _mb_cache[key]
    recs = _mb_search(f'recording:"{title}" AND artist:"{artist}" AND NOT secondarytype:live')
    if recs is None:
        mb_stats["unreachable"] += 1
        return None
    mbid = _pick_recording(recs, artist, title, exact_only=True, studio_only=True)
    if not mbid:
        loose = _mb_search(f'{title} {artist}')
        if loose is None:
            mb_stats["unreachable"] += 1
            return None
        mbid = _pick_recording(loose, artist, title, exact_only=True, studio_only=True)
    _mb_cache[key] = mbid or STUDIO_MISS
    _mb_cache.pop((_normalize(artist), _normalize(title)), None)
    return mbid


def _substitute_live(tracks: list, label: str = "") -> Tuple[list, list, list]:
    """
    Replace every Plex track whose title or file name says it is a concert
    recording by the studio recording of the same song (M16), so ListenBrainz
    gets the track the user meant and the app can download it.
    Returns (tracks to sync, replaced tracks, live tracks left alone because no
    studio recording was found or MusicBrainz was unreachable). A replaced
    track carries the studio id in "mbid", the clean title in "title" and the
    original title in "live_title".
    """
    out, replaced, unresolved = [], [], []
    plan = []  # (track, clean title or None when it is not a concert recording), in playlist order
    for t in tracks:
        artist, title = t.get("artist", ""), t.get("title", "")
        stem = os.path.splitext(os.path.basename(t.get("file") or ""))[0]
        if _live_qualified(title, artist):
            plan.append((t, _studio_title(title, artist)))
        elif stem and _live_qualified(stem, artist):
            plan.append((t, title if not _live_qualified(title) else _studio_title(stem, artist)))
        else:
            plan.append((t, None))
    total = sum(1 for _, clean in plan if clean is not None)
    uncached = sum(1 for t, clean in plan if clean is not None and _studio_key(t.get("artist", ""), clean) not in _mb_cache)
    prefix = f"{label}: " if label else ""
    if uncached >= 5:
        logging.info(f"[LB] {prefix}{uncached} concert recording(s) to resolve on MusicBrainz, "
                     f"about {uncached * 2}s plus any MusicBrainz retries")
    n = 0
    for t, clean in plan:
        if clean is None:
            out.append(t)
            continue
        artist, title = t.get("artist", ""), t.get("title", "")
        n += 1
        if uncached >= 5 and n % 10 == 0:
            logging.info(f"[LB] {prefix}concert recordings {n}/{total} checked")
        studio = _lookup_studio_mbid(artist, clean)
        if studio:
            fixed = dict(t, mbid=studio, title=clean, live_title=title)
            out.append(fixed)
            replaced.append(fixed)
            logging.info(f"[LB] Live recording '{artist} - {title}' stands for the studio track "
                         f"'{artist} - {clean}' ({studio})")
        else:
            unresolved.append(t)
            logging.warning(f"[LB] Live recording '{artist} - {title}': "
                            + ("MusicBrainz unreachable, left as is this time" if studio is None
                               else f"no studio recording of '{artist} - {clean}' on MusicBrainz, left as is"))
    return out, replaced, unresolved


def _delete_live_files(replaced: list, music_path: str, plex_music_path: str, dry_run: bool,
                       plex=None) -> Tuple[int, list]:
    """
    Delete the files of replaced live tracks, so the app downloads the studio
    recording. Through Plex first (it removes the file and its own entry, and
    works from any machine that reaches the server, like the app's 1-star
    cleanup); from the filesystem when Plex cannot, which then needs a Plex
    scan. Returns (deleted count, Plex-side folders that need a scan).
    """
    deleted = 0
    scan_folders = []
    for t in replaced:
        label = f"'{t.get('artist')} - {t.get('live_title')}'"
        plex_file = t.get("file") or ""
        path = _local_path(plex_file, music_path, plex_music_path)
        local_ok = bool(path) and os.path.isfile(path)
        via_plex = plex is not None and t.get("rating_key") is not None
        if not via_plex and not local_ok:
            logging.warning(f"[LB] Cannot delete live file for {label}: Plex gave no id for it and "
                            f"'{plex_file or '(no file known)'}' is not reachable from here")
            continue
        if dry_run:
            logging.info(f"[LB][DRY-RUN] Would delete live file {label} ({plex_file}) "
                         + ("through Plex" if via_plex else "from disk"))
            deleted += 1
            continue
        if via_plex:
            try:
                plex.fetchItem(t["rating_key"]).delete()
                deleted += 1
                logging.info(f"[LB] Deleted live file {label} through Plex ({plex_file})")
                continue
            except Exception as exc:
                logging.warning(f"[LB] Plex could not delete {label}: {exc}"
                                + (" - deleting from disk instead" if local_ok else ""))
                if not local_ok:
                    continue
        try:
            os.remove(path)
            deleted += 1
            scan_folders.append(os.path.dirname(plex_file))
            logging.info(f"[LB] Deleted live file '{path}'")
        except OSError as exc:
            logging.warning(f"[LB] Could not delete '{path}': {exc}")
    return deleted, scan_folders


def _words(artist: str, title: str) -> set:
    return set(_normalize(f"{artist} {title}").split())


def _protected_by_unidentified(lb_track: dict, unidentified: list) -> Optional[dict]:
    """
    The unidentified Plex track that is probably this ListenBrainz entry, if any.
    A file Plex knows as 'HRco045 - Joey Risdon - The Show Never Ends' (a YouTube
    uploader as artist) cannot be matched to an id, but its words contain the
    ListenBrainz entry 'Joey Risdon - The Show Never Ends', which must not be
    removed on its account.
    """
    want = _words(lb_track.get("creator", ""), lb_track.get("title", ""))
    if not want:
        return None
    for t in unidentified:
        if want <= _words(t.get("artist", ""), t.get("title", "")):
            return t
    return None


def _track_mbid(track: dict) -> Optional[str]:
    """The recording id of a source track: its file tag when known, else a MusicBrainz name lookup."""
    return track.get("mbid") or _lookup_mbid(track.get("artist", ""), track.get("title", ""))


def reset_mb_stats() -> None:
    mb_stats["unreachable"] = 0


def _unreachable_note(count: int) -> str:
    return f", {count} skipped (MusicBrainz unreachable, retried next cycle)" if count else ""


def _to_jspf_track(track: dict, mbid: Optional[str] = None) -> dict:
    """Convert a {title, artist} track dict to JSPF format with MBID. Returns {} if no MBID found."""
    if mbid is None:
        mbid = _lookup_mbid(track.get("artist", ""), track.get("title", ""))
    if not mbid:
        return {}
    return {
        "identifier": f"https://musicbrainz.org/recording/{mbid}",
        "title": track.get("title", ""),
        "creator": track.get("artist", ""),
    }


def get_lb_playlists(lb_username: str, lb_token: str) -> List[Dict]:
    """
    Fetch all playlists for a ListenBrainz user.
    Returns a list of {title, mbid} dicts.
    """
    playlists = []
    offset = 0
    page_size = 25
    while True:
        resp = _lb_request("GET", f"/1/user/{lb_username}/playlists", lb_token,
                           params={"count": page_size, "offset": offset})
        resp.raise_for_status()
        data = resp.json()
        batch = data.get("playlists", [])
        for pl in batch:
            pl_data = pl.get("playlist", {})
            title = pl_data.get("title", "")
            identifier = pl_data.get("identifier", "")
            mbid = identifier.split("/")[-1] if identifier else ""
            if title and mbid:
                playlists.append({"title": title, "mbid": mbid})
        if len(batch) < page_size:
            break
        offset += page_size
    return playlists


def find_lb_playlist_mbid(lb_username: str, lb_token: str, title: str) -> Optional[str]:
    """
    Return the mbid of a ListenBrainz playlist matching the given title exactly.
    Returns None if not found.
    """
    for pl in get_lb_playlists(lb_username, lb_token):
        if pl["title"] == title:
            return pl["mbid"]
    return None


def get_lb_playlist_tracks(playlist_mbid: str, lb_token: str, fetch_metadata: bool = False) -> List[Dict]:
    """
    Fetch all tracks from a ListenBrainz playlist.
    Returns a list of {title, creator, album, index, mbid, artist_mbid,
    release_mbid, duration} dicts (duration in seconds, or None when unknown;
    the artist/release ids are empty when LB does not supply them).
    Set fetch_metadata=True to have LB populate title/creator/album from MusicBrainz.
    Without it, title and creator may be empty for MBID-only track entries.
    """
    resp = _lb_request("GET", f"/1/playlist/{playlist_mbid}", lb_token,
                       params={"fetch_metadata": "true" if fetch_metadata else "false"})
    resp.raise_for_status()
    data = resp.json()
    raw_tracks = data.get("playlist", {}).get("track", [])
    result = []
    for idx, t in enumerate(raw_tracks):
        identifiers = t.get("identifier", [])
        if isinstance(identifiers, str):
            identifiers = [identifiers]
        mbid = identifiers[0].split("/")[-1] if identifiers else ""
        duration_ms = t.get("duration")
        duration = duration_ms / 1000.0 if isinstance(duration_ms, (int, float)) and duration_ms else None
        # LB's JSPF track extension carries the MusicBrainz artist and release ids too.
        ext = (t.get("extension") or {}).get("https://musicbrainz.org/doc/jspf#track") or {}
        artist_ids = ext.get("artist_identifiers") or []
        if isinstance(artist_ids, str):
            artist_ids = [artist_ids]
        release_id = ext.get("release_identifier") or ""
        result.append({
            "title": t.get("title", ""),
            "creator": t.get("creator", ""),
            "album": t.get("album", ""),
            "index": idx,
            "mbid": mbid,
            "artist_mbid": str(artist_ids[0]).rstrip("/").split("/")[-1] if artist_ids else "",
            "release_mbid": str(release_id).rstrip("/").split("/")[-1] if release_id else "",
            "duration": duration,
        })
    return result


def get_track_index_in_lb_playlist(
    playlist_mbid: str, lb_token: str, artist: str, title: str
) -> Optional[int]:
    """
    Find the first index of a track matching artist + title in a playlist.
    Returns None if not found.
    """
    norm_artist = _normalize(artist)
    norm_title = _normalize(title)
    for t in get_lb_playlist_tracks(playlist_mbid, lb_token):
        if _normalize(t["creator"]) == norm_artist and _normalize(t["title"]) == norm_title:
            return t["index"]
    return None


def create_lb_playlist(lb_token: str, title: str) -> Optional[str]:
    """
    Create an empty playlist on ListenBrainz.
    Returns the new playlist mbid, or None on failure.
    """
    body = {
        "playlist": {
            "title": title,
            "annotation": "Imported from Plex via Plex-Track-Manager",
            "extension": {
                "https://musicbrainz.org/doc/jspf#playlist": {"public": True}
            },
        }
    }
    resp = _lb_post("/1/playlist/create", lb_token, body)
    resp.raise_for_status()
    return resp.json().get("playlist_mbid")


def add_tracks_to_lb_playlist(playlist_mbid: str, lb_token: str, tracks: list, unmatched_out=None) -> Tuple[int, int]:
    """
    Resolve MBIDs and append matched tracks to an existing ListenBrainz playlist.
    tracks: list of {title, artist} dicts.
    unmatched_out: optional list that will be extended with {artist, title} dicts for tracks with no MBID.
    Returns (matched_count, skipped_count).
    """
    jspf_tracks = []
    skipped = matched = 0
    pushed = set()
    for t in tracks:
        mbid = _track_mbid(t)
        if mbid:
            matched += 1
            if mbid not in pushed:  # a .flac and an .mp3 of one song: the recording goes on the playlist once
                pushed.add(mbid)
                jspf_tracks.append(_to_jspf_track(t, mbid))
            continue
        skipped += 1
        if mbid is None:
            continue  # MusicBrainz unreachable: not a miss, do not report it as unmatched
        if unmatched_out is not None:
            unmatched_out.append({"artist": t.get("artist", ""), "title": t.get("title", "")})
        logging.debug(f"[LB] No MBID found for '{t.get('artist')} - {t.get('title')}', skipping.")

    if not jspf_tracks:
        return 0, skipped

    for i in range(0, len(jspf_tracks), MAX_TRACKS_PER_ADD):
        chunk = jspf_tracks[i:i + MAX_TRACKS_PER_ADD]
        body = {"playlist": {"track": chunk}}
        resp = _lb_post(f"/1/playlist/{playlist_mbid}/item/add", lb_token, body)
        resp.raise_for_status()
        if len(jspf_tracks) > MAX_TRACKS_PER_ADD:
            time.sleep(0.5)

    return matched, skipped


def remove_track_from_lb_playlist(playlist_mbid: str, lb_token: str, track_index: int) -> bool:
    """
    Remove a single track at the given index from a ListenBrainz playlist.
    Returns True on success, raises on failure.
    """
    body = {"index": track_index, "count": 1}
    resp = _lb_post(f"/1/playlist/{playlist_mbid}/item/delete", lb_token, body)
    resp.raise_for_status()
    return True


def remove_track_from_all_lb_playlists(lb_token: str, lb_username: str, artist: str, title: str) -> None:
    """
    Remove a track (matched by artist+title) from every LB playlist it appears in.
    Raises on any API failure so the caller can log CRITICAL.
    """
    playlists = get_lb_playlists(lb_username, lb_token)
    for pl in playlists:
        idx = get_track_index_in_lb_playlist(pl["mbid"], lb_token, artist, title)
        if idx is not None:
            remove_track_from_lb_playlist(pl["mbid"], lb_token, idx)
            logging.info(f"[LB] Removed '{artist} - {title}' from playlist '{pl['title']}'")


def _merge_playlists(json_playlists: list, plex_playlists: list) -> list:
    merged: Dict[str, Dict[Tuple, dict]] = {}
    for source in [json_playlists, plex_playlists]:
        for pl in source:
            name = pl.get("title", "")
            if name not in merged:
                merged[name] = {}
            for item in pl.get("items", []):
                key = (_normalize(item.get("artist", "")), _normalize(item.get("title", "")))
                if key not in merged[name]:
                    merged[name][key] = dict(item)
                elif item.get("mbid") and not merged[name][key].get("mbid"):
                    merged[name][key]["mbid"] = item["mbid"]  # the Plex file's tag beats a bare JSON entry
    return [{"title": name, "items": list(tracks.values())} for name, tracks in merged.items()]


def _load_json_playlists(json_path: str) -> list:
    if not json_path or not os.path.exists(json_path):
        return []
    try:
        with open(json_path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        logging.warning(f"[LB] Could not load {json_path}: {exc}")
        return []


def _local_path(plex_file: str, music_path: str, plex_music_path: str) -> str:
    """Map a file path as Plex reports it to where this process can read it."""
    if not plex_file:
        return ""
    plex_root = (plex_music_path or "").rstrip("/")
    local_root = (music_path or "").rstrip("/")
    if plex_root and local_root and plex_root != local_root and plex_file.startswith(plex_root + "/"):
        return local_root + plex_file[len(plex_root):]
    return plex_file


def _plex_track_file(track) -> str:
    try:
        return track.media[0].parts[0].file or ""
    except Exception:
        return ""


plex_load_stats = {"tagged": 0, "untagged": 0, "unreachable": 0, "read": 0}  # filled by _load_plex_playlists


def _no_id_reason(track: dict, music_path: str) -> str:
    """Why a Plex track has no recording id, for the log."""
    if not track.get("file"):
        return "listed only in the playlists JSON, not in Plex, and no exact MusicBrainz match by name"
    if not track.get("tag_read"):
        return "file not readable, neither on disk nor through Plex, and no exact MusicBrainz match by name"
    return "no MusicBrainz id in the file and no exact match by name; run sanitize_tracks.py on it"


# Byte ranges tried when reading a file's tags through Plex: FLAC and ID3 tags
# sit at the start of the file; a big embedded picture pushes them further.
_PLEX_TAG_RANGES = (64 * 1024, 1024 * 1024, 8 * 1024 * 1024)


def _mbid_from_bytes(data: bytes, ext: str) -> Tuple[str, bool]:
    """
    (recording id, complete) from the first bytes of an audio file. complete is
    False when the tags did not fit in data (more bytes are needed); an MP3
    with no ID3 tag at all is complete with "".
    """
    import io
    import mutagen.flac
    import mutagen.easyid3
    import mutagen.id3
    try:
        if ext == ".flac":
            tags = mutagen.flac.FLAC(io.BytesIO(data)).tags or {}
        else:
            try:
                tags = mutagen.easyid3.EasyID3(io.BytesIO(data))
            except mutagen.id3.ID3NoHeaderError:
                return "", True
        return str((tags.get("musicbrainz_trackid") or [""])[0]).strip(), True
    except Exception:
        return "", False


def _read_mbid_via_plex(plex, track, cache: dict) -> Tuple[str, bool]:
    """
    The musicbrainz_trackid of a track's file, read through the Plex server
    with a ranged download of the file's first bytes: for a machine that
    reaches Plex but has no copy of the music. (id, read ok); cached by the
    file's Plex key and size.
    """
    try:
        part = track.media[0].parts[0]
    except Exception:
        return "", False
    key = f"{part.key}|{getattr(part, 'size', '')}"
    if key in cache:
        return cache[key], True
    ext = os.path.splitext(part.file or "")[1].lower()
    url = plex.url(part.key, includeToken=True)
    for size in _PLEX_TAG_RANGES:
        try:
            resp = plex._session.get(url, headers={"Range": f"bytes=0-{size - 1}"}, timeout=60)
        except requests.RequestException as exc:
            logging.debug(f"[LB] Plex did not serve '{part.file}': {exc}")
            return "", False
        if resp.status_code not in (200, 206):
            logging.debug(f"[LB] Plex answered {resp.status_code} for '{part.file}'")
            return "", False
        if ext == ".mp3" and not resp.content.startswith(b"ID3"):
            # Plex serves an MP3 without its ID3 tag, so its id cannot be read this way:
            # not read (and not cached as "no id"); only the file on disk can tell.
            return "", False
        mbid, complete = _mbid_from_bytes(resp.content, ext)
        if complete or len(resp.content) < size:
            cache[key] = mbid
            return mbid, True
    return "", False


def _load_tag_cache(path: str) -> dict:
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_tag_cache(path: str, cache: dict) -> None:
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
        os.replace(tmp, path)
    except OSError as exc:
        logging.warning(f"[LB] Could not save the Plex tag cache '{path}': {exc}")


def _plex_track_artist(track) -> str:
    """The track's own artist: Plex's originalTitle when it has one (on a compilation grandparentTitle is the
    album artist, "Various Artists"), else grandparentTitle; "" when Plex has neither."""
    loaded = getattr(track, "__dict__", None) or {}
    for attr in ("originalTitle", "grandparentTitle"):
        # What Plex sent: plexapi reloads a partial object (a playlist item) when a None attribute is read,
        # one more request per track.
        value = loaded[attr] if attr in loaded else getattr(track, attr, None)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _track_file_mbid(plex, track, music_path: str, plex_music_path: str, tag_cache: dict,
                     write_ids: bool = True) -> Tuple[str, bool, str, str]:
    """
    The recording id in a Plex track's file tags: read from the file when it
    is reachable from here (a file without one is identified by its fingerprint
    and tagged, when AcoustID is set up), else through the Plex server. Returns
    (mbid, read ok, local path or "", file as Plex reports it); read ok is
    False when neither way could open the file (Plex answers 404 for an entry
    whose file is gone), and "disk" or "plex" is told apart by the local path.
    write_ids=False (a dry run) uses the fingerprint's id without tagging the file.
    """
    from plex_utils import _read_file_mbid, identify_file_by_sound
    plex_file = _plex_track_file(track)
    if music_path:
        path = _local_path(plex_file, music_path, plex_music_path)
        if path and os.path.isfile(path):
            mbid = _read_file_mbid(path)
            if not mbid:
                # No id in the tags: the sound says what it is, once, and the id goes into the file.
                mbid = identify_file_by_sound(path, _plex_track_artist(track), getattr(track, "title", "") or "",
                                              write=write_ids)
            return mbid, True, path, plex_file
    mbid, read_ok = _read_mbid_via_plex(plex, track, tag_cache)
    return mbid, read_ok, "", plex_file


def _load_plex_playlists(plex, music_path: str = "", plex_music_path: str = "", tag_cache_file: str = "",
                         only: Optional[Set[str]] = None, write_ids: bool = True) -> list:
    """
    Every Plex playlist as {title, items: [{title, artist, mbid, ...}]}. The
    mbid is the recording id in the file's musicbrainz_trackid tag (written by
    the app on download and by sanitize_tracks.py), read from the file when it
    is reachable from here, else through the Plex server (first bytes of the
    file, cached in tag_cache_file); "" when the file has none or could not be
    read at all, in which case a MusicBrainz name lookup is used.
    A playlist that is never synced (outside `only`, generated by the app, or
    named in LB_EXCLUDE_PLAYLISTS) is left out before its files are read.
    write_ids=False (a dry run) never tags a file.
    """
    playlists = []
    tagged = untagged = unreachable = from_disk = via_plex = 0
    sample_plex_file = ""
    tag_cache = _load_tag_cache(tag_cache_file)
    cached_before = len(tag_cache)
    try:
        for pl in plex.playlists():
            if (only is not None and pl.title not in only) or pl.title in _LB_SYNC_EXCLUDED \
                    or excluded_playlist(pl.title):
                continue  # do not read tags for playlists that are not synced
            try:
                items = pl.items()
            except Exception as exc:
                logging.warning(f"[LB] Plex could not list the playlist '{pl.title}', so it is not synced "
                                f"({str(exc)[:60]}). Open it in Plex, and repair or delete it there.")
                continue
            tracks = []
            for t in items:
                if getattr(t, "type", None) != "track":
                    continue
                mbid, read_ok, local, plex_file = _track_file_mbid(plex, t, music_path, plex_music_path, tag_cache,
                                                                   write_ids)
                if local:
                    from_disk += 1
                elif read_ok:
                    via_plex += 1
                    if (via_plex - (len(tag_cache) - cached_before)) == 0 and via_plex % 500 == 0:
                        logging.info(f"[LB] Reading file tags through Plex: {via_plex} so far")
                else:
                    unreachable += 1
                    sample_plex_file = sample_plex_file or plex_file
                tagged += bool(mbid)
                untagged += not mbid
                tracks.append({"title": t.title, "artist": _plex_track_artist(t) or "Unknown Artist",
                               "mbid": mbid, "file": plex_file, "local": local, "tag_read": read_ok,
                               "rating_key": getattr(t, "ratingKey", None)})
            if tracks:
                playlists.append({"title": pl.title, "items": tracks})
    except Exception as exc:
        logging.warning(f"[LB] Could not load playlists from Plex: {exc}")
    if len(tag_cache) != cached_before:
        _save_tag_cache(tag_cache_file, tag_cache)
    plex_load_stats.update(tagged=tagged, untagged=untagged, unreachable=unreachable,
                           read=from_disk + via_plex)
    if tagged or untagged:
        logging.info(f"[LB] Plex playlist tracks: {tagged} with a MusicBrainz id in their file tags, "
                     f"{untagged} without one (name lookup); tags read from {from_disk} files on disk and "
                     f"{via_plex} through Plex, {unreachable} unreadable")
        if unreachable and not (from_disk or via_plex):
            logging.warning(f"[LB] None of the {unreachable} Plex files could be read, neither under MUSIC_PATH "
                            f"'{music_path}' nor through the Plex server (Plex reports them as e.g. "
                            f"'{sample_plex_file}'). Check PLEX_MUSIC_PATH, or that this Plex token may download files.")
    return playlists


_LB_SYNC_EXCLUDED = {"Discover Weekly", "Release Radar"}
STEP_PLAYLISTS_TO_LB = "Plex playlists \u2192 ListenBrainz"  # the step's name in the cycle recap


def excluded_playlist(title: str) -> bool:
    """True for a playlist named in LB_EXCLUDE_PLAYLISTS (comma-separated, case and
    punctuation ignored): it is never pushed to ListenBrainz and nothing is downloaded
    for it. For bootlegs and mashups, which MusicBrainz does not know: a name lookup
    for them can only find another recording."""
    names = {_title_key(n) for n in (os.environ.get("LB_EXCLUDE_PLAYLISTS") or "").split(",") if n.strip()}
    return _title_key(title) in names


def _title_key(title: str) -> str:
    """Playlist title identity: case and punctuation ignored, letters of any script kept."""
    text = unicodedata.normalize("NFKC", str(title or "")).casefold()
    return re.sub(r"[\W_]+", "", text) or text.strip()


def _junk_identity(track: dict) -> bool:
    """A Plex track whose file names no real song: titled like a placeholder ("MYTK - Various Artists") or by a
    MusicBrainz special-purpose artist ("[unknown]"). Plex's "Various Artists" album artist alone is no reason:
    a compilation track's file can still carry its real recording id."""
    return is_placeholder(track.get("title")) or is_special_purpose(track.get("artist"))


_UPLOAD_WORDS = frozenset({"official", "video", "audio", "lyric", "lyrics", "hd", "hq", "4k", "remaster", "remastered",
                           "version", "original", "mix", "explicit", "clean", "music", "visualizer", "full", "album", "single"})


# A guest credit, however it is spelled: "(feat. X)", "[ft. X]", "(with X)", " ft. X", " featuring X".
_GUEST_CREDIT = re.compile(r"[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s[^\)\]]*[\)\]]"
                           r"|\s+(?:feat\.?|ft\.?|featuring)\s+[^\(\)\[\]]*", re.IGNORECASE)


def _song_words(title: str) -> set:
    """The words that name the song: case, accents and punctuation ignored, guest credits, upload and release
    words and years dropped."""
    title = _GUEST_CREDIT.sub(" ", str(title or ""))
    return {w for w in _normalize(title).split() if w not in _UPLOAD_WORDS and not re.fullmatch(r"(?:19|20)\d\d", w)}


def _same_song_title(a: str, b: str) -> bool:
    """
    Two Plex titles could be copies of one song: the words of one contain the
    words of the other, whatever order and wrapping ("Achilles" in "The Dead
    South - Achilles", '"Goddamn" - 20 Watt Tombstone', "Devil's Daughter (holy
    War)", "Hey Jude (Remastered 2015)"). Deliberately lenient: a correct id
    must never be blocked, while different songs ("The Dead South - Achilles",
    "The Dead South - Honey You") still differ.
    """
    wa, wb = _song_words(a), _song_words(b)
    return not wa or not wb or wa <= wb or wb <= wa


def _conflicting_ids(pairs: list) -> dict:
    """
    {recording id: titles} for ids that different songs of one playlist resolved
    to: 24 Dead South songs pushed as the one recording "The Dead South" is a
    wrong match, so the id is pushed for none of them. Copies of one song (a
    .flac and an .mp3, "Achilles" and "The Dead South - Achilles") are not a conflict.
    """
    titles: Dict[str, list] = {}
    for track, mbid in pairs:
        if mbid:
            titles.setdefault(mbid, []).append(str(track.get("title") or ""))
    return {mbid: ts for mbid, ts in titles.items()
            if any(not _same_song_title(a, b) for i, a in enumerate(ts) for b in ts[i + 1:])}


def sync_playlists_to_lb(plex, plex_json_path: str, lb_token: str, lb_username: str, mb_cache_file: str = "",
                         unmatched_file: str = "", remove_extra: bool = False, dry_run: bool = False,
                         music_path: str = "", plex_music_path: str = "", only: Optional[Set[str]] = None,
                         delete_live: bool = False, tag_cache_file: str = "") -> dict:
    """
    Sync Plex playlists (from JSON + live Plex) to ListenBrainz.
    Creates missing playlists and adds missing tracks to existing ones.
    Compares by MusicBrainz recording MBID to avoid duplicates regardless of
    how the artist name is stored in LB (e.g. Spotify imports use canonical MB names).
    The id comes from the file's own tag: read from disk when music_path lets
    this process reach the files (plex_music_path maps Plex's paths to local
    ones), else through the Plex server (cached in tag_cache_file); a file
    without an id falls back to a MusicBrainz name lookup.
    remove_extra=True also removes ListenBrainz tracks that are not in the Plex
    playlist, making Plex the source of truth (the app's cycle never does this;
    tools/scripts/sync_playlists_to_lb.py does). dry_run only reports, and
    writes nothing to ListenBrainz or to a music file.
    only: restrict to these playlist titles.
    A Plex track whose title or file name says it is a concert recording is
    synced as the studio recording of that song (M16); a cached concert id is
    replaced. With delete_live=True its local file is deleted once the studio
    recording is on ListenBrainz, so the app downloads the studio track; when
    no studio recording exists the track is left alone.
    Playlists in _LB_SYNC_EXCLUDED and LB_EXCLUDE_PLAYLISTS are never synced,
    and their files are not read.
    With remove_extra, a playlist that has a Plex file that could not be read
    gets nothing removed (its entry could go by mistake); the other playlists
    are still rectified. The summary counts such playlists as removal_blocked.
    Returns a summary dict with created/updated/skipped/errors counts.
    """
    _load_mb_cache(mb_cache_file)
    reset_mb_stats()

    json_playlists = _load_json_playlists(plex_json_path)
    plex_playlists = _load_plex_playlists(plex, music_path, plex_music_path, tag_cache_file, only,
                                          write_ids=not dry_run)
    merged = _merge_playlists(json_playlists, plex_playlists)
    merged = [pl for pl in merged if pl["title"] not in _LB_SYNC_EXCLUDED and not excluded_playlist(pl["title"])
              and (not only or pl["title"] in only)]
    tag = "[LB][DRY-RUN]" if dry_run else "[LB]"

    if not merged:
        logging.info("[LB] No playlists to sync.")
        return {"created": 0, "updated": 0, "skipped": 0, "errors": 0, "added": 0, "removed": 0, "unreachable": 0,
                "removal_blocked": 0}

    try:
        existing_list = get_lb_playlists(lb_username, lb_token)
        existing = {pl["title"]: pl["mbid"] for pl in existing_list}
        titles = [pl["title"] for pl in existing_list]
        for title in sorted({t for t in titles if titles.count(t) > 1}):
            urls = ", ".join(f"https://listenbrainz.org/playlist/{pl['mbid']}" for pl in existing_list if pl["title"] == title)
            logging.warning(f"[LB] {titles.count(title)} playlists on ListenBrainz share the title '{title}': {urls}. "
                            "Only the last one is kept in sync; delete the others on listenbrainz.org")
    except Exception as exc:
        logging.error(f"[LB] Could not fetch existing LB playlists: {exc}")
        record_step_failure(STEP_PLAYLISTS_TO_LB, f"could not read your ListenBrainz playlists: {exc}")
        return {"created": 0, "updated": 0, "skipped": 0, "errors": 1, "added": 0, "removed": 0, "unreachable": 0,
                "removal_blocked": 0}

    created = updated = skipped = errors = added_total = removed_total = unidentified_total = 0
    live_total = deleted_total = removal_blocked = 0
    scan_folders = []

    for pl in merged:
        name = pl["title"]
        # A file that could not be read has an unknown id, so its ListenBrainz entry could be
        # removed by mistake: that playlist is only added to. The other playlists are not held back.
        unread = sum(1 for t in pl["items"] if t.get("tag_read") is False and not t.get("mbid"))
        remove_here = remove_extra and not unread
        if remove_extra and unread:
            removal_blocked += 1
            logging.warning(f"{tag} '{name}': nothing is removed from this playlist, {unread} of its Plex file(s) could "
                            "not be read, on disk or through Plex (Plex serves an MP3 without its tags), so their ids "
                            "are unknown. Adding goes ahead. Set MUSIC_PATH to the music folder to read the files from disk.")
        tracks, live_fixed, live_unresolved = _substitute_live(pl["items"], name)
        junk = [t for t in tracks if _junk_identity(t)]
        if junk:
            # Never pushed, and they protect nothing: their ListenBrainz entries are removed like any other.
            tracks = [t for t in tracks if not _junk_identity(t)]
            logging.warning(f"{tag} '{name}': {len(junk)} file(s) named after a MusicBrainz placeholder, not a song "
                            f"(e.g. '{junk[0].get('artist')} - {junk[0].get('title')}'): not pushed. Tag them with "
                            "tools/scripts/set_track_id.py or delete them.")
        live_total += len(live_fixed)
        live_done = []  # replaced live tracks whose studio recording is on ListenBrainz now
        try:
            resolved = [(t, _track_mbid(t)) for t in tracks]  # each track's id once: file tag, else a name lookup
            resolved_id = {id(t): mbid for t, mbid in resolved}
            conflicts = _conflicting_ids(resolved)
            for cid, titles in conflicts.items():
                logging.warning(f"{tag} '{name}': {len(titles)} different songs resolve to one recording {cid} "
                                f"({'; '.join(sorted(set(titles))[:4])}): a wrong id in their tags or a wrong name "
                                "match, not pushed. Tag each file with tools/scripts/set_track_id.py.")
            if name in existing:
                mbid = existing[name]
                time.sleep(0.5)  # avoid 429 on rapid sequential playlist fetches
                # Names are needed to recognise LB entries whose id differs from ours.
                lb_tracks = get_lb_playlist_tracks(mbid, lb_token, fetch_metadata=remove_here)
                lb_mbid_set = {t["mbid"] for t in lb_tracks if t["mbid"]}
                lb_name_set = {(_normalize(t["creator"]), _normalize(t["title"])) for t in lb_tracks}

                missing, want_mbids, want_names_without_id, unidentified = [], set(), set(), list(live_unresolved)
                queued = set()  # each recording is added once, however many Plex tracks resolve to it
                conflicted = 0
                want_names_without_id.update((_normalize(t.get("artist", "")), _normalize(t.get("title", "")))
                                             for t in live_unresolved)
                for t in tracks:
                    track_mbid = resolved_id[id(t)]
                    name_key = (_normalize(t.get("artist", "")), _normalize(t.get("title", "")))
                    if track_mbid and track_mbid in conflicts:
                        # A wrong match: not pushed, and nothing is removed on a guess. The song is
                        # treated as unidentified, so its real ListenBrainz entry is kept by name.
                        want_mbids.add(track_mbid)
                        unidentified.append(t)
                        want_names_without_id.add(name_key)
                        conflicted += 1
                        continue
                    if track_mbid:
                        want_mbids.add(track_mbid)
                        if track_mbid in lb_mbid_set or track_mbid in queued:
                            continue
                        queued.add(track_mbid)
                    else:
                        unidentified.append(t)
                        want_names_without_id.add(name_key)
                        if name_key in lb_name_set:
                            continue
                    missing.append(t)
                _save_mb_cache(mb_cache_file)
                unidentified_total += len(unidentified) - conflicted

                extra = []
                if remove_here:
                    for t in lb_tracks:
                        if t["mbid"] in want_mbids:
                            continue
                        if (_normalize(t["creator"]), _normalize(t["title"])) in want_names_without_id:
                            continue
                        keeper = _protected_by_unidentified(t, unidentified)
                        if keeper:
                            logging.info(f"{tag} '{name}': keeping '{t['creator']} - {t['title']}', it is probably the "
                                         f"unidentified Plex track '{keeper.get('artist')} - {keeper.get('title')}'")
                            continue
                        extra.append(t)
                    for t in extra:
                        logging.info(f"{tag} '{name}': removing '{t['creator']} - {t['title']}' "
                                     f"(not in Plex, {t['mbid'] or 'no id'})")
                    if not dry_run:
                        # Highest index first, so the earlier indexes stay valid after each delete.
                        for t in sorted(extra, key=lambda t: t["index"], reverse=True):
                            remove_track_from_lb_playlist(mbid, lb_token, t["index"])
                            time.sleep(0.3)

                added = skipped_tracks = 0
                if missing:
                    if dry_run:
                        for t in missing:
                            if _track_mbid(t):  # cached by now, no new request
                                logging.info(f"{tag} '{name}': adding '{t.get('artist')} - {t.get('title')}' "
                                             f"({t.get('mbid') or 'id by name lookup'})")
                                added += 1
                            else:
                                logging.info(f"{tag} '{name}': cannot add '{t.get('artist')} - {t.get('title')}' "
                                             f"({_no_id_reason(t, music_path)})")
                    else:
                        pl_unmatched = []
                        added, skipped_tracks = add_tracks_to_lb_playlist(mbid, lb_token, missing, unmatched_out=pl_unmatched)
                        _save_unmatched(unmatched_file, name, pl_unmatched)
                pushed = added == len(missing) - skipped_tracks
                live_done = [t for t in live_fixed if t["mbid"] in lb_mbid_set or (pushed and t["mbid"] in queued)]
                if missing or extra:
                    logging.info(f"{tag} Updated '{name}': {added} added, {len(extra)} removed"
                                 + (f", {skipped_tracks} skipped (no MBID)" if skipped_tracks else ""))
                    updated += 1
                    added_total += added
                    removed_total += len(extra)
                else:
                    logging.debug(f"[LB] Skipped '{name}': already in sync")
                    skipped += 1
            else:
                # Each recording once; an id different songs resolve to, none of them (M19).
                will_push = {track_mbid for _, track_mbid in resolved if track_mbid and track_mbid not in conflicts}
                skipped_tracks = sum(1 for _, track_mbid in resolved if not track_mbid)
                if dry_run:
                    logging.info(f"{tag} Would create '{name}' with {len(will_push)} recording(s) from {len(tracks)} track(s)")
                    created += 1
                    added_total += len(will_push)
                    live_done = [t for t in live_fixed if t.get("mbid") in will_push]
                    continue
                mbid = create_lb_playlist(lb_token, name)
                if not mbid:
                    logging.error(f"[LB] Failed to create playlist '{name}'")
                    errors += 1
                    continue
                # The ids resolved above are passed on, so nothing is looked up twice.
                push = [dict(t, mbid=track_mbid) for t, track_mbid in resolved if track_mbid in will_push]
                add_tracks_to_lb_playlist(mbid, lb_token, push)  # raises when ListenBrainz refuses: nothing is counted
                _save_unmatched(unmatched_file, name, [{"artist": t.get("artist", ""), "title": t.get("title", "")}
                                                       for t, track_mbid in resolved if track_mbid == ""])
                _save_mb_cache(mb_cache_file)
                logging.info(f"[LB] Created '{name}': {len(will_push)} added, {skipped_tracks} skipped (no MBID)")
                created += 1
                added_total += len(will_push)
                live_done = [t for t in live_fixed if t.get("mbid") in will_push]
        except Exception as exc:
            logging.error(f"[LB] Error processing playlist '{name}': {exc}")
            errors += 1
        finally:
            if delete_live and live_done:
                n, folders = _delete_live_files(live_done, music_path, plex_music_path, dry_run, plex)
                deleted_total += n
                scan_folders.extend(folders)

    logging.info(f"{tag} Sync done - created: {created}, updated: {updated}, unchanged: {skipped}, errors: {errors}, "
                 f"tracks added: {added_total}, removed: {removed_total}"
                 + (f", live recordings replaced by the studio track: {live_total}" if live_total else "")
                 + (f", live files deleted: {deleted_total}" if deleted_total else "")
                 + (f", nothing removed from {removal_blocked} playlist(s) with unreadable files" if removal_blocked else "")
                 + _unreachable_note(mb_stats["unreachable"]))
    if errors:
        record_step_failure(STEP_PLAYLISTS_TO_LB, f"{errors} playlist(s) not synced, see the [LB] error lines above")
    if unidentified_total:
        logging.warning(f"[LB] {unidentified_total} Plex track(s) in existing playlists have no MusicBrainz id and no exact "
                        "name match (often a YouTube uploader stored as the artist): they were not added, and ListenBrainz "
                        "entries that look like them were kept. Run tools/scripts/sanitize_tracks.py on those files.")
    return {"created": created, "updated": updated, "skipped": skipped, "errors": errors,
            "added": added_total, "removed": removed_total, "unidentified": unidentified_total,
            "live_replaced": live_total, "live_deleted": deleted_total, "scan_folders": sorted(set(scan_folders)),
            "unreachable": mb_stats["unreachable"], "removal_blocked": removal_blocked}


def _is_json(resp: requests.Response) -> bool:
    try:
        resp.json()
    except ValueError:
        return False
    return True


def _lb_request(method: str, path: str, lb_token: str, timeout: int = 30, **kwargs) -> requests.Response:
    """
    Call the ListenBrainz API, waiting out 429 rate limits (30 requests per
    10 seconds). The caller checks the status.
    A GET answered without an error status but with a body that is not JSON
    (ListenBrainz did that for the playlist list on 20/12/2026, twice within
    25 seconds, and both playlist steps were skipped for the cycle) is asked
    again after each of LB_NOT_JSON_WAITS; when it still is not JSON that is
    raised in plain words. A POST is never sent twice.
    """
    for not_json_wait in (*LB_NOT_JSON_WAITS, None):
        for _ in range(4):
            resp = _session.request(method, f"{LB_API_BASE}{path}", headers=_lb_headers(lb_token), timeout=timeout, **kwargs)
            if resp.status_code != 429:
                break
            wait = int(resp.headers.get("X-RateLimit-Reset-In", 10)) + 1
            logging.debug(f"[LB] Rate limited on {path}, waiting {wait}s")
            time.sleep(wait)
        if method != "GET" or not resp.ok or _is_json(resp):
            return resp
        problem = f"ListenBrainz answered {path} with something that is not JSON (HTTP {resp.status_code})"
        if not_json_wait is None:
            raise requests.RequestException(f"{problem}, {len(LB_NOT_JSON_WAITS) + 1} times in a row")
        logging.warning(f"[LB] {problem}, asking again in {not_json_wait}s")
        time.sleep(not_json_wait)


def _lb_post(path: str, lb_token: str, body: dict) -> requests.Response:
    return _lb_request("POST", path, lb_token, json=body)


def _to_listen(item) -> Optional[dict]:
    """Convert a Plex history item to a ListenBrainz listen, or None if unusable."""
    artist = getattr(item, "originalTitle", None) or getattr(item, "grandparentTitle", None)
    title = getattr(item, "title", None)
    viewed_at = getattr(item, "viewedAt", None)
    if not (artist and title and viewed_at):
        return None
    metadata = {"artist_name": artist, "track_name": title}
    album = getattr(item, "parentTitle", None)
    if album:
        metadata["release_name"] = album
    return {"listened_at": int(viewed_at.timestamp()), "track_metadata": metadata}


def _submit_listens(lb_token: str, listens: list) -> int:
    """
    Submit one batch of listens and return how many were accepted.
    A single invalid listen makes LB reject the whole batch, so a rejected batch
    is retried one by one. Any other failure raises.
    """
    resp = _lb_post("/1/submit-listens", lb_token, {"listen_type": "import", "payload": listens})
    if resp.status_code == 400:
        if len(listens) == 1:
            logging.warning(f"[LB] Listen rejected: {listens[0]['track_metadata']} ({resp.text[:200]})")
            return 0
        return sum(_submit_listens(lb_token, [listen]) for listen in listens)
    resp.raise_for_status()
    return len(listens)


def _sync_listens(music_sections: list, lb_token: str, state: dict) -> None:
    if "lb_last_listen_timestamp" not in state:
        full_history = (os.environ.get("SYNC_FULL_HISTORY") or "true").lower() in ["true", "1", "yes"]
        state["lb_last_listen_timestamp"] = 0 if full_history else int(time.time())
    min_date = datetime.fromtimestamp(state["lb_last_listen_timestamp"] + 1)
    logging.info(f"[LB] Reading Plex play history since {min_date:%Y-%m-%d %H:%M} (server owner only)...")

    # Read every library before submitting: if one fails, the timestamp must not
    # move past plays that were never read.
    listens = []
    for section in music_sections:
        history = section.history(mindate=min_date)
        usable = list(filter(None, (_to_listen(i) for i in history)))
        logging.info(f"[LB] Library '{section.title}': {len(history)} plays, {len(usable)} usable")
        listens.extend(usable)
    listens.sort(key=lambda listen: listen["listened_at"])

    if not listens:
        logging.info("[LB] No new plays to send")
        return
    batches = range(0, len(listens), LISTENS_PER_REQUEST)
    logging.info(f"[LB] Sending {len(listens)} listens in {len(batches)} batch(es)...")
    sent = 0
    for n, i in enumerate(batches, 1):
        batch = listens[i:i + LISTENS_PER_REQUEST]
        sent += _submit_listens(lb_token, batch)
        state["lb_last_listen_timestamp"] = batch[-1]["listened_at"]
        save_sync_state(state)
        if len(batches) > 1:
            logging.info(f"[LB] Listens batch {n}/{len(batches)} sent ({sent} accepted so far)")
    logging.info(f"[LB] Sent {sent}/{len(listens)} listens")


PROGRESS_INTERVAL = 30  # seconds between progress log lines during long steps


def _sync_loved(music_sections: list, lb_token: str, state: dict, mb_cache_file: str = "", plex=None,
                music_path: str = "", plex_music_path: str = "", tag_cache_file: str = "") -> None:
    """
    Love every 4-5 star Plex track on ListenBrainz. The recording id comes
    from the file's own tags when the file can be read (from disk, or through
    Plex when plex is given): Plex's artist and title may be stale after the
    sanitizer renamed and retagged the file. A file without an id is looked up
    by Plex's names on MusicBrainz.
    """
    loved_hashes = set(state.get("lb_loved_hashes", []))
    tag_cache = _load_tag_cache(tag_cache_file)
    cached_before = len(tag_cache)

    pending = []
    rated = 0
    for section in music_sections:
        for track in section.searchTracks(filters={"userRating>>=": 8}):
            if not (track.userRating and track.userRating >= 8.0):
                continue
            rated += 1
            # originalTitle is the track artist on compilations; grandparentTitle the album artist.
            artist = getattr(track, "originalTitle", None) or getattr(track, "grandparentTitle", None) or ""
            track_hash = f"{artist}:{track.title}".lower()
            if track_hash not in loved_hashes:
                pending.append((artist, track.title, track_hash, track))

    uncached = sum(1 for a, t, _, _ in pending if (_normalize(a), _normalize(t)) not in _mb_cache)
    logging.info(f"[LB] {rated} tracks rated 4-5 stars, {rated - len(pending)} already loved, {len(pending)} to process")
    if uncached:
        logging.info(f"[LB] Up to {uncached} may need a MusicBrainz lookup at 1 req/s (files that carry their id "
                     f"in their tags need none): at most ~{uncached * 2 // 60 + 1} min, progress is logged every 30s "
                     "and cached, so a restart resumes where it left off")

    loved = no_mbid = rejected = unreachable = from_tags = missing_file = 0
    last_report = last_save = time.time()
    for i, (artist, title, track_hash, track) in enumerate(pending, 1):
        mbid = ""
        if music_path or plex is not None:
            mbid, read_ok, _, _ = _track_file_mbid(plex, track, music_path, plex_music_path, tag_cache)
            if mbid:
                from_tags += 1
            elif not read_ok:
                missing_file += 1
        if not mbid:
            mbid = _lookup_mbid(artist, title)
        if mbid is None:
            unreachable += 1
        elif not mbid:
            no_mbid += 1
        else:
            resp = _lb_post("/1/feedback/recording-feedback", lb_token, {"recording_mbid": mbid, "score": 1})
            if resp.ok:
                loved_hashes.add(track_hash)
                state["lb_loved_hashes"] = list(loved_hashes)
                loved += 1
            else:
                rejected += 1
                logging.debug(f"[LB] Could not love '{artist} - {title}': {resp.text[:200]}")
        now = time.time()
        if now - last_report >= PROGRESS_INTERVAL:
            logging.info(f"[LB] Loving tracks: {i}/{len(pending)} done ({loved} loved, {no_mbid} without MBID)")
            last_report = now
        if now - last_save >= 60:
            _save_mb_cache(mb_cache_file)
            save_sync_state(state)
            last_save = now
    if len(tag_cache) != cached_before:
        _save_tag_cache(tag_cache_file, tag_cache)
    logging.info(f"[LB] Loved {loved} new tracks"
                 + (f", {from_tags} by the id in their file tags" if from_tags else "")
                 + (f", {no_mbid} skipped (no MusicBrainz match)" if no_mbid else "")
                 + _unreachable_note(unreachable)
                 + (f", {rejected} rejected by ListenBrainz" if rejected else ""))
    if missing_file:
        logging.warning(f"[LB] {missing_file} rated tracks have no readable file behind them (Plex still lists a file "
                        "that was renamed or deleted): scan the library in Plex and empty its trash")


def sync_plex_to_lb(plex, lb_token: str, mb_cache_file: str = "", music_path: str = "",
                    plex_music_path: str = "", tag_cache_file: str = "") -> None:
    """Send Plex play history and loved tracks (4-5 stars) to ListenBrainz."""
    state = load_sync_state()
    music_sections = [s for s in plex.library.sections() if s.type == "artist"]

    try:
        _sync_listens(music_sections, lb_token, state)
    except Exception as exc:
        logging.error(f"[LB] Could not send listens: {exc}")
        record_step_failure("Plex \u2192 ListenBrainz: listens", str(exc))

    _load_mb_cache(mb_cache_file)
    try:
        _sync_loved(music_sections, lb_token, state, mb_cache_file, plex=plex, music_path=music_path,
                    plex_music_path=plex_music_path, tag_cache_file=tag_cache_file)
    except Exception as exc:
        logging.error(f"[LB] Could not send loved tracks: {exc}")
        record_step_failure("Plex \u2192 ListenBrainz: loved tracks", str(exc))
    _save_mb_cache(mb_cache_file)
    save_sync_state(state)


# An album named like a concert: "Live at Wembley 1992", "Live in Texas",
# "Live!", "Live 2019", "MTV Unplugged". Not "Live Through This", "Live Wire",
# "Live and Let Die", which are ordinary studio titles that start with the word.
_LIVE_ALBUM_RE = re.compile(
    r"^\s*(?:mtv\s+)?(?:unplugged\b|live(?:\s+(?:at|in|from|on)\b|\s*[@!:\-\u2013(]|\s+(?:19|20)\d{2}\b|\s*$))",
    re.IGNORECASE)


def _is_live_release_name(name: str, artist: str = "") -> bool:
    """True when a release title names a concert recording."""
    return bool(name) and (bool(_LIVE_ALBUM_RE.search(name)) or _live_qualified(name, artist))


def _is_live_release(release: dict) -> bool:
    """
    True for a ListenBrainz fresh release whose MusicBrainz release group is a
    live record (secondary type Live) or whose title says so, e.g. Ozzy
    Osbourne's "Back to the Beginning". Discovery wants studio releases.
    """
    secondary = release.get("release_group_secondary_type") or []
    if isinstance(secondary, str):
        secondary = [secondary]
    if any(str(t).lower() == "live" for t in secondary):
        return True
    return _is_live_release_name(release.get("release_name") or "", release.get("artist_credit_name") or "")


def _drop_live_tracks(tracks: list, label: str) -> list:
    """
    Remove tracks whose title marks them as live recordings ("... (Live from
    ...)"); a song merely called "Live Wire" stays.
    """
    kept = [t for t in tracks if not _live_qualified(t.get("title") or "", t.get("artist") or "")]
    dropped = len(tracks) - len(kept)
    if dropped:
        logging.info(f"[{label}] Skipped {dropped} live recording(s)")
        for t in tracks:
            if t not in kept:
                logging.debug(f"[{label}] live recording skipped: {t.get('artist')} - {t.get('title')}")
    return kept


def _finish_recommendations(tracks: list, state: dict, label: str) -> list:
    """Record the chosen tracks in the cooldown history and persist it."""
    record_recommended_tracks(state, tracks)
    save_sync_state(state)
    logging.info(f"[{label}] Final playlist: {len(tracks)} tracks")
    return tracks


def generate_lb_discover_weekly(lb_username: str, lb_token: str, max_tracks: int = 20) -> list:
    """Build 'Discover Weekly' from the newest ListenBrainz 'Weekly Exploration' playlist."""
    try:
        resp = _lb_request("GET", f"/1/user/{lb_username}/playlists/createdfor", lb_token, params={"count": 50})
        resp.raise_for_status()
        weekly = []
        for entry in resp.json().get("playlists", []):
            playlist = entry.get("playlist", {})
            extension = playlist.get("extension", {}).get("https://musicbrainz.org/doc/jspf#playlist", {})
            patch = extension.get("additional_metadata", {}).get("algorithm_metadata", {}).get("source_patch")
            if patch == "weekly-exploration":
                weekly.append(playlist)
        if not weekly:
            logging.info("[DISCOVER WEEKLY] ListenBrainz has no 'Weekly Exploration' playlist for you yet. "
                         "It needs more listening history.")
            return []
        newest = max(weekly, key=lambda p: p.get("date", ""))
        playlist_mbid = newest["identifier"].split("/")[-1]
        tracks = [
            {"title": t["title"], "artist": t["creator"], "album": t["album"], "duration": t["duration"],
             "mbid": t.get("mbid", ""), "artist_mbid": t.get("artist_mbid", ""),
             "release_mbid": t.get("release_mbid", "")}
            for t in get_lb_playlist_tracks(playlist_mbid, lb_token, fetch_metadata=True)
            if t["title"] and t["creator"]
        ]
    except Exception as exc:
        logging.error(f"[DISCOVER WEEKLY] Failed to get recommendations from ListenBrainz: {exc}")
        record_step_failure("Discover Weekly", str(exc))
        return []
    # Filter before truncating, so the whole weekly playlist is worked through
    # across cycles instead of the same first N tracks being re-offered.
    state = load_sync_state()
    fresh = filter_already_recommended(_drop_live_tracks(tracks, "DISCOVER WEEKLY"), state, "DISCOVER WEEKLY")
    return _finish_recommendations(fresh[:max_tracks], state, "DISCOVER WEEKLY")


def _release_tracks(release: dict) -> list:
    """Fetch the track list of a ListenBrainz fresh release from MusicBrainz."""
    data = musicbrainzngs.get_release_by_id(release["release_mbid"],
                                            includes=["recordings", "artist-credits", "release-groups"])
    info = data.get("release", {})
    # First credited artist only: a full credit can be too long for a folder name.
    credits = [c for c in info.get("artist-credit", []) if isinstance(c, dict)]
    artist = credits[0]["artist"]["name"] if credits else release["artist_credit_name"]
    artist_mbid = credits[0]["artist"].get("id", "") if credits else ""
    release_group_mbid = (info.get("release-group") or {}).get("id", "") or release.get("release_group_mbid", "")
    tracks = []
    for medium in info.get("medium-list", []):
        for entry in medium.get("track-list", []):
            recording = entry.get("recording", {})
            if recording.get("title"):
                length = recording.get("length")
                tracks.append({
                    "title": recording["title"],
                    "artist": artist,
                    "album": release.get("release_name", ""),
                    "duration": int(length) / 1000.0 if length else None,
                    "mbid": recording.get("id", ""),
                    "artist_mbid": artist_mbid,
                    "release_mbid": release.get("release_mbid", ""),
                    "release_group_mbid": release_group_mbid,
                })
    return tracks


def generate_lb_release_radar(lb_username: str, lb_token: str, max_tracks: int = 20, days_back: int = 30) -> list:
    """Build 'Release Radar' from the ListenBrainz fresh releases for the user's artists."""
    try:
        resp = _lb_request("GET", f"/1/user/{lb_username}/fresh_releases", lb_token, timeout=60,
                           params={"past": "true", "future": "false", "days": min(max(days_back, 1), 90)})
        resp.raise_for_status()
        releases = resp.json().get("payload", {}).get("releases", [])
    except Exception as exc:
        logging.error(f"[RELEASE RADAR] Failed to get fresh releases from ListenBrainz: {exc}")
        record_step_failure("Release Radar", str(exc))
        return []

    live = [r for r in releases if _is_live_release(r)]
    for r in live:
        logging.debug(f"[RELEASE RADAR] live release skipped: {r.get('artist_credit_name')} - {r.get('release_name')}")
    if live:
        logging.info(f"[RELEASE RADAR] Skipped {len(live)} live release(s)")
    releases = [
        r for r in releases
        if r not in live and r.get("release_mbid") and r.get("release_group_primary_type") in ("Album", "Single", "EP")
    ]
    releases.sort(key=lambda r: (r.get("confidence") or 0, r.get("release_date") or ""), reverse=True)

    # Filter each release before counting, so releases already recommended do
    # not shadow newer ones for the length of the cooldown.
    state = load_sync_state()
    tracks = []
    for release in releases:
        if len(tracks) >= max_tracks:
            break
        try:
            tracks.extend(filter_already_recommended(
                _drop_live_tracks(_release_tracks(release), "RELEASE RADAR"), state, "RELEASE RADAR"))
        except Exception as exc:
            logging.debug(f"[RELEASE RADAR] Could not get tracks for '{release.get('release_name')}': {exc}")
    return _finish_recommendations(tracks[:max_tracks], state, "RELEASE RADAR")
