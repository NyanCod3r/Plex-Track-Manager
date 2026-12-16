#!/usr/bin/env python3
"""
AcoustID client: identify an audio file by its sound.

fpcalc (Chromaprint) turns the first two minutes of audio into a fingerprint;
AcoustID looks it up and answers with the MusicBrainz recordings other users
have linked to that fingerprint, each with a score from 0 to 1. Only a match
of MIN_SCORE or better is trusted; anything below means "unknown" and the
caller falls back to looking the track up by name.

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


def choose_recording(results, hint_artist="", hint_title="", min_score=MIN_SCORE):
    """
    The MusicBrainz recording the fingerprint stands for, or None when nothing
    scored min_score. An AcoustID is often linked to several recordings (the
    song on several releases, a remaster, now and then a wrong link): the one
    named like the file wins, then the highest score, then the one most users
    submitted. Returns {mbid, title, artist, artist_id, score, acoustid_id, sources}.
    """
    best = None
    for res in results or []:
        score = float(res.get("score") or 0)
        if score < min_score:
            continue
        for rec in res.get("recordings") or []:
            if not rec.get("id"):
                continue
            artists = rec.get("artists") or []
            artist = (artists[0].get("name") if artists else "") or ""
            cand = {"mbid": rec["id"], "title": rec.get("title") or "", "artist": artist,
                    "artist_id": (artists[0].get("id") if artists else "") or "",
                    "score": score, "acoustid_id": res.get("id") or "", "sources": int(rec.get("sources") or 0)}
            rank = (bool(hint_title) and _key(cand["title"]) == _key(hint_title),
                    bool(hint_artist) and _key(cand["artist"]) == _key(hint_artist),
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
