#!/usr/bin/env python3
"""
AcoustID client: identify an audio file by its sound.

fpcalc (Chromaprint) turns the first two minutes of audio into a fingerprint;
AcoustID looks it up and answers with the MusicBrainz recordings other users
have linked to that fingerprint, each with a score from 0 to 1. Only a match
of MIN_SCORE or better is considered; anything below means "unknown" and the
caller falls back to looking the track up by name.

The score says how well the sound matches the fingerprint, not whether the
link to the recording is right: users submit those links and some are wrong
(a song by The Dead South linked to "Various Artists" by MYTK). So a match
only confirms what a file is called (agrees: same artist, same song) or the
id it already has; it never renames a file another song on its own.
MusicBrainz's placeholders ("Various Artists", "[unknown]") are never a match.

Needs ACOUSTID_KEY (a free application key from
https://acoustid.org/new-application) and the fpcalc binary on PATH (package
chromaprint on Alpine, libchromaprint-tools on Debian/Ubuntu, brew install
chromaprint on macOS; or set FPCALC to its path). Without either, enabled()
is False and identify() returns None, so everything works as before.

The fingerprint is stored in the file (tag acoustid_fingerprint, with
acoustid_id when it matched), so a file is fingerprinted once.

This file is kept identical in src/ and tools/scripts/ (a test checks that).
"""
import json
import logging
import os
import re
import unicodedata
import shutil
import subprocess
import time

import requests

ACOUSTID_API = "https://api.acoustid.org/v2"
MIN_SCORE = 0.9          # below this a fingerprint match is not trusted
RATE_LIMIT = 0.34        # seconds between requests: AcoustID allows 3 per second
FPCALC_TIMEOUT = 120     # seconds for one fingerprint
USER_AGENT = "plex-track-manager/1.0 (https://github.com/NyanCod3r/Plex-Track-Manager)"
FINGERPRINT_TAG = "acoustid_fingerprint"
ID_TAG = "acoustid_id"

log = logging.getLogger(__name__)
_last_request = 0.0
_fpcalc = None   # path of fpcalc, "" when not found, None until looked up
_said = set()    # reasons already logged for AcoustID being off


def api_key():
    return os.environ.get("ACOUSTID_KEY", "").strip()


def fpcalc_path():
    global _fpcalc
    if _fpcalc is None:
        _fpcalc = os.environ.get("FPCALC", "").strip() or shutil.which("fpcalc") or ""
    return _fpcalc


def enabled():
    """True when a key and fpcalc are available; logs once what is missing."""
    missing = []
    if not api_key():
        missing.append("ACOUSTID_KEY is not set")
    if not fpcalc_path():
        missing.append("fpcalc (Chromaprint) is not installed")
    for reason in missing:
        if reason not in _said:
            _said.add(reason)
            log.info("AcoustID off: %s; tracks are identified by name only", reason)
    return not missing


def fingerprint(path):
    """(duration in seconds, fingerprint) of an audio file, or None when fpcalc fails."""
    if not fpcalc_path():
        return None
    try:
        proc = subprocess.run([fpcalc_path(), "-json", path], capture_output=True, text=True, timeout=FPCALC_TIMEOUT)
        if proc.returncode != 0:
            log.debug("fpcalc failed on '%s': %s", path, (proc.stderr or "").strip())
            return None
        data = json.loads(proc.stdout)
        fp, duration = data.get("fingerprint"), data.get("duration")
        if not fp or not duration:
            return None
        return int(round(float(duration))), str(fp)
    except Exception as exc:  # noqa: BLE001
        log.debug("fpcalc failed on '%s': %s", path, exc)
        return None


def _post(endpoint, data):
    """One AcoustID request, rate limited. The JSON answer, or None when AcoustID could not be reached."""
    global _last_request
    elapsed = time.time() - _last_request
    if elapsed < RATE_LIMIT:
        time.sleep(RATE_LIMIT - elapsed)
    try:
        resp = requests.post(f"{ACOUSTID_API}/{endpoint}", data=dict(data, client=api_key(), format="json"),
                             headers={"User-Agent": USER_AGENT}, timeout=30)
        _last_request = time.time()
        answer = resp.json()
        if answer.get("status") != "ok":
            log.warning("AcoustID %s: %s", endpoint, (answer.get("error") or {}).get("message") or f"HTTP {resp.status_code}")
            return None
        return answer
    except Exception as exc:  # noqa: BLE001
        _last_request = time.time()
        log.warning("AcoustID unreachable: %s", exc)
        return None


def lookup(duration, fp):
    """AcoustID results for a fingerprint: a list (maybe empty), or None when AcoustID could not be reached."""
    answer = _post("lookup", {"duration": duration, "fingerprint": fp, "meta": "recordings releasegroups sources"})
    if answer is None:
        return None
    return answer.get("results") or []


def submit(duration, fp, mbid, user_key):
    """Link a fingerprint to a recording on AcoustID, so it is found from now on. Needs the user's own key."""
    if not user_key:
        return False
    answer = _post("submit", {"user": user_key, "duration.0": duration, "fingerprint.0": fp, "mbid.0": mbid})
    return answer is not None


def _key(text):
    text = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return re.sub(r"[\W_]+", "", text) or text.strip()


# MusicBrainz's placeholders. A recording credited to one of its special-purpose
# artists, or titled like a placeholder, is no song: MusicBrainz holds recordings
# literally called "Various Artists", and AcoustID users have linked fingerprints
# of real songs to them. Bracketed names in general are real ("[dunkelbunt]",
# "[spunge]", the title "[silence]" or "[untitled]"), so only these count.
PLACEHOLDER_ARTIST_IDS = frozenset({
    "89ad4ac3-39f7-470e-963a-56509c546377",  # Various Artists
    "125ec42a-7229-4250-afc5-e057484327fe",  # [unknown]
})
_PLACEHOLDER_KEYS = frozenset({"variousartists", "variousartist", "unknownartist"})
_SPECIAL_PURPOSE = frozenset({"[unknown]", "[anonymous]", "[no artist]", "[traditional]", "[data]", "[dialogue]"})


def is_placeholder(name):
    """
    True for a name that stands for "no real artist or song": "Various Artists",
    Plex's "Unknown Artist", or one of MusicBrainz's special-purpose artists
    ("[unknown]", "[anonymous]", "[no artist]", "[traditional]", "[data]",
    "[dialogue]"). Identical to sanitize_tracks.is_placeholder (parity test).
    """
    text = unicodedata.normalize("NFKC", str(name or "")).strip()
    if not text:
        return False
    return text.casefold() in _SPECIAL_PURPOSE or _key(text) in _PLACEHOLDER_KEYS


def is_special_purpose(name):
    """True for one of MusicBrainz's special-purpose artists ("[unknown]", "[anonymous]"...): never a performer."""
    return unicodedata.normalize("NFKC", str(name or "")).strip().casefold() in _SPECIAL_PURPOSE


_SPELLED = (("&", " and "), ("+", " and "), ("@", " at "), ("#", " number "), ("%", " percent "))


def _words(text):
    """Lower-case words; accents and punctuation do not count, symbols are spelled as file names spell them
    ('&' and '+' are 'and', '#' is 'number'), letters of any script are kept."""
    text = unicodedata.normalize("NFKD", str(text or "")).casefold()
    for sym, word in _SPELLED:
        text = text.replace(sym, word)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return [w for w in re.split(r"[\W_]+", text) if w]


def _same_words(a, b):
    """Equal word lists, or the same letters once spaces and punctuation go ("AC/DC" "ACDC", "Don't" "Dont");
    a name of symbols only ("!!!") is compared as written."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        ta, tb = str(a or "").strip().casefold(), str(b or "").strip().casefold()
        return bool(ta) and ta == tb
    return wa == wb or "".join(wa) == "".join(wb)


# After the shorter name, the longer one may only add a joint credit or a group word:
# "Gang Starr feat. M.O.P." and "The Jimi Hendrix Experience" are the act, "Queen Latifah",
# "Metallica Tribute Band" and "Earth, Wind & Fire" are not.
_CREDIT_JOINERS = frozenset({"feat", "ft", "featuring", "with", "and", "x", "vs", "versus", "meets", "presents", "pres"})
_GROUP_WORDS = frozenset({"experience", "band", "trio", "quartet", "quintet", "orchestra", "ensemble", "group"})
_NOT_THE_ACT = frozenset({"tribute", "tributes", "cover", "covers", "karaoke", "salute", "plays", "revival", "style", "made", "famous"})


def same_artist(a, b):
    """
    Two artist names are the same act: equal once case, punctuation, '&'/'and'
    and a leading "The" are ignored, or one is the other plus a joint credit or
    a group word ("Gang Starr feat. M.O.P.", "Perturbator & Dynatron", "The
    Jimi Hendrix Experience"). "Queen" is not "Queen Latifah", "Metallica" not
    "Metallica Tribute Band", "Zakk Wylde" not "Zakk Sabbath".
    """
    if _same_words(a, b):
        return True
    wa, wb = _words(a), _words(b)
    wa, wb = (wa[1:] if wa[:1] == ["the"] else wa), (wb[1:] if wb[:1] == ["the"] else wb)
    if not wa or not wb:
        return False
    if wa == wb or "".join(wa) == "".join(wb):
        return True
    short, longer = sorted((wa, wb), key=len)
    if len("".join(short)) < 3 or longer[:len(short)] != short:
        return False
    extra = longer[len(short):]
    if _NOT_THE_ACT & set(extra):
        return False
    return extra[0] in _CREDIT_JOINERS or all(w in _GROUP_WORDS for w in extra)


# Words that only name a release or an upload of a song, never another recording of it
# (the sanitizer's FILLER_WORDS, plus remaster words; a year and a feat. credit count too).
_RELEASE_WORDS = frozenset({"original", "mix", "version", "album", "official", "audio", "video", "hd", "hq", "full",
                            "lyrics", "lyric", "edition", "remaster", "remastered", "remasters", "mono", "stereo",
                            "single", "explicit", "clean", "deluxe", "bonus", "track", "music", "4k", "visualizer"})
_YEAR_RE = re.compile(r"^(?:19|20)\d\d$")
_CREDIT_RE = re.compile(r"^\s*(?:feat\.?|ft\.?|featuring|with)\s", re.IGNORECASE)
_TRAILING_CREDIT_RE = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)


def _split_title(title):
    """(bare title, [qualifiers]): every bracketed part, then one trailing ' - ' part, and a trailing feat. credit."""
    text = str(title or "")
    quals = re.findall(r"[\(\[]([^\)\]]*)[\)\]]", text)
    text = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]\s*", " ", text).strip(" -–")
    sep = r"\s+[-\u2013]\s+"
    while True:  # trailing parts that only name a release go first: "Song - Part 1 - Remastered"
        seps = list(re.finditer(sep, text))
        if not seps or not text[:seps[-1].start()] or _qualifier_key(text[seps[-1].end():]):
            break
        quals.append(text[seps[-1].end():])
        text = text[:seps[-1].start()]
    seps = list(re.finditer(sep, text))
    if seps and text[:seps[-1].start()]:  # then one more: "A - B - C" is "A - B" with the qualifier "C"
        quals.append(text[seps[-1].end():])
        text = text[:seps[-1].start()]
    credit = _TRAILING_CREDIT_RE.search(text)
    if credit:
        quals.append(credit.group(0).strip())
        text = text[:credit.start()]
    return text.strip(), quals


def _qualifier_key(qualifier):
    """'' for a qualifier that only names a release or credits a guest, else its words."""
    if _CREDIT_RE.match(qualifier) or not _words(qualifier):
        return ""
    words = [w for w in _words(qualifier) if w not in _RELEASE_WORDS and not _YEAR_RE.match(w)]
    return " ".join(words)


def same_title(a, b):
    """
    Two titles name the same recording of a song: the same words (or letters),
    or the same once qualifiers that only name a release are dropped ("Orion
    (2002 remaster)", "Achilles (Official Video)", "Song - Remastered", "feat.
    X"). Any other qualifier must be the same on both sides: "(Club Mix)" is
    not "(Radio Edit)", "(Parts I-V)" not "(Parts VI-IX)", "X (Reprise)" not
    "X", "Orion (Live in Turin)" not "Orion".
    """
    if _same_words(a, b):
        return True
    ba, qa = _split_title(a)
    bb, qb = _split_title(b)
    if not _words(ba) or not _same_words(ba, bb):
        return False
    return sorted(k for k in map(_qualifier_key, qa) if k) == sorted(k for k in map(_qualifier_key, qb) if k)


def _strip_artist(title, names):
    """The title without a leading '<one of names> - ', and that name; (title, '') when it has none."""
    for name in names:
        for sep in (" - ", " – "):
            if name and str(title).casefold().startswith(f"{name}{sep}".casefold()):
                return str(title)[len(name) + len(sep):], name
            words = _words(name)
            head = str(title).split(sep, 1)
            if words and len(head) == 2 and same_artist(head[0], name):
                return head[1], name
    return str(title), ""


def agrees(match, artist="", title=""):
    """
    The fingerprint match is the song the file is said to be: a title is
    required, and the match is by the file's artist and of that song, or the
    title carries the match's artist in front ("DevilDuck Records" /
    "The Dead South - Achilles": the uploader's file of The Dead South's
    "Achilles"). A title that names another song, or another artist, never agrees.
    """
    names = [n for n in (match.get("artists") or [match.get("artist", "")]) if n]
    if not title or not names:
        return False
    if any(same_artist(artist, n) for n in names):
        rest, _ = _strip_artist(title, [artist] + names)
        return same_title(rest, match.get("title", ""))
    rest, carried = _strip_artist(title, names)
    return bool(carried) and same_title(rest, match.get("title", ""))


def contradicts(match, artist="", title=""):
    """
    The name is by the match's artist (or carries it in front of the title) but
    names another song or recording: "The Dead South - Banjo Odyssey (Live at
    Rockpalast)" against the studio "Banjo Odyssey". A name by another artist
    (a YouTube channel) says nothing about the match and does not contradict it.
    """
    names = [n for n in (match.get("artists") or [match.get("artist", "")]) if n]
    if not title or not names:
        return False
    by_artist = any(same_artist(artist, n) for n in names) or bool(_strip_artist(title, names)[1])
    return by_artist and not agrees(match, artist, title)


def choose_recording(results, hint_artist="", hint_title="", min_score=MIN_SCORE):
    """
    The MusicBrainz recording the fingerprint stands for, or None when nothing
    scored min_score. An AcoustID is often linked to several recordings (the
    song on several releases, a remaster, now and then a wrong link): the one
    by the file's artist wins, then the one with exactly the file's title (an
    artist in front of the title does not count), then the same song under a
    release qualifier, then the highest score, then the one most users
    submitted. Placeholders ("Various Artists") are skipped. This only picks;
    agrees() says whether the pick may name the file.
    Returns {mbid, title, artist, artists, artist_id, score, acoustid_id, sources}.
    """
    best = None
    for res in results or []:
        score = float(res.get("score") or 0)
        if score < min_score:
            continue
        for rec in res.get("recordings") or []:
            if not rec.get("id"):
                continue
            artists = [a for a in (rec.get("artists") or []) if isinstance(a, dict)]
            names = [a.get("name") or "" for a in artists if a.get("name")]
            title = rec.get("title") or ""
            if is_placeholder(title) or any(is_placeholder(n) for n in names) \
                    or PLACEHOLDER_ARTIST_IDS & {a.get("id") for a in artists}:
                continue
            cand = {"mbid": rec["id"], "title": title, "artist": names[0] if names else "", "artists": names,
                    "artist_id": (artists[0].get("id") if artists else "") or "",
                    "score": score, "acoustid_id": res.get("id") or "", "sources": int(rec.get("sources") or 0)}
            hint = _strip_artist(hint_title, [hint_artist] + names)[0] if hint_title else ""
            rank = (bool(hint_artist) and any(same_artist(hint_artist, n) for n in names),
                    bool(hint) and _key(title) == _key(hint),
                    bool(hint) and same_title(hint, title),
                    score, cand["sources"])
            if best is None or rank > best[0]:
                best = (rank, cand)
    return best[1] if best else None


def identify(path, hint_artist="", hint_title="", min_score=MIN_SCORE):
    """
    What a file's audio is. None when AcoustID is off or the file could not be
    fingerprinted. Otherwise {"fingerprint", "duration", "match", "error"}:
    match is choose_recording's pick or None, error says when AcoustID could
    not be reached (then match is None and nothing should be concluded). The
    fingerprint is returned even without a match, so it can be stored.
    """
    if not enabled():
        return None
    fp = fingerprint(path)
    if not fp:
        return None
    duration, fp_str = fp
    out = {"fingerprint": fp_str, "duration": duration, "match": None, "error": ""}
    results = lookup(duration, fp_str)
    if results is None:
        out["error"] = "AcoustID could not be reached"
        return out
    out["match"] = choose_recording(results, hint_artist, hint_title, min_score)
    return out
