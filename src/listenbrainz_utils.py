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
import os
import time
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

import musicbrainzngs
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from common_utils import (
    load_sync_state,
    save_sync_state,
    filter_already_recommended,
    record_recommended_tracks,
)

# musicbrainzngs refuses requests until a user agent is set; lastfm_utils sets its own too.
musicbrainzngs.set_useragent("Plex-Track-Manager", "0.7", "https://github.com/NyanCod3r/Plex-Track-Manager")
logging.getLogger("musicbrainzngs").setLevel(logging.WARNING)

LB_API_BASE = "https://api.listenbrainz.org"
MB_API_BASE = "https://musicbrainz.org/ws/2"
MB_USER_AGENT = "plex-track-manager/1.0 (plex-track-manager)"
MAX_TRACKS_PER_ADD = 100
MB_RATE_LIMIT = 1.0
LISTENS_PER_REQUEST = 100

_mb_cache: dict = {}
_mb_last_request: float = 0.0


def _make_session() -> requests.Session:
    """Create a requests.Session with retry-on-connection-reset behaviour."""
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=2,
        status_forcelist=[500, 502, 504],
        allowed_methods=["GET", "POST"],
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
    global _mb_cache
    if not path or not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        _mb_cache = {tuple(k.split("\x1f", 1)): v for k, v in raw.items()}
        logging.debug(f"[LB] Loaded {len(_mb_cache)} MB cache entries from {path}")
    except Exception as exc:
        logging.warning(f"[LB] Could not load MB cache from '{path}': {exc}")


def _save_mb_cache(path: str) -> None:
    """Persist the in-memory MB MBID cache to a JSON file."""
    if not path:
        return
    try:
        serializable = {f"{k[0]}\x1f{k[1]}": v for k, v in _mb_cache.items()}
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
    return {v for v in _mb_cache.values() if v}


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
    if not text:
        return ""
    t = text.lower()
    for ch in '/\\-_.,:;()\'"[]':
        t = t.replace(ch, "")
    return " ".join(t.split())


def _mb_search(query: str) -> str:
    """Execute a single MusicBrainz recording search and return the first MBID or empty string."""
    global _mb_last_request
    elapsed = time.time() - _mb_last_request
    if elapsed < MB_RATE_LIMIT:
        time.sleep(MB_RATE_LIMIT - elapsed)
    try:
        resp = _session.get(
            f"{MB_API_BASE}/recording/",
            params={"query": query, "fmt": "json", "limit": 5},
            headers={"User-Agent": MB_USER_AGENT},
            timeout=15,
        )
        _mb_last_request = time.time()
        if resp.status_code == 200:
            results = resp.json().get("recordings", [])
            if results:
                return results[0].get("id", "")
    except Exception:
        _mb_last_request = time.time()
    return ""


def _lookup_mbid(artist: str, title: str) -> str:
    """
    Look up a MusicBrainz recording MBID for the given artist and title.
    Tries a strict quoted search first, then a looser fallback.
    Rate-limited to 1 request/second. Results cached in memory.
    """
    cache_key = (_normalize(artist), _normalize(title))
    if cache_key in _mb_cache:
        return _mb_cache[cache_key]

    mbid = _mb_search(f'recording:"{title}" AND artist:"{artist}"')
    if not mbid:
        mbid = _mb_search(f'{title} {artist}')

    _mb_cache[cache_key] = mbid
    return mbid


def _to_jspf_track(track: dict) -> dict:
    """Convert a {title, artist} track dict to JSPF format with MBID. Returns {} if no MBID found."""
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
    Returns a list of {title, creator, album, index, mbid, duration} dicts
    (duration in seconds, or None when unknown).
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
        result.append({
            "title": t.get("title", ""),
            "creator": t.get("creator", ""),
            "album": t.get("album", ""),
            "index": idx,
            "mbid": mbid,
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
    skipped = 0
    for t in tracks:
        jspf = _to_jspf_track(t)
        if jspf:
            jspf_tracks.append(jspf)
        else:
            skipped += 1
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

    return len(jspf_tracks), skipped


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
                    merged[name][key] = item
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


def _load_plex_playlists(plex) -> list:
    playlists = []
    try:
        for pl in plex.playlists():
            try:
                items = pl.items()
            except Exception:
                continue
            tracks = [
                {"title": t.title, "artist": getattr(t, "grandparentTitle", None) or "Unknown Artist"}
                for t in items
                if getattr(t, "type", None) == "track"
            ]
            if tracks:
                playlists.append({"title": pl.title, "items": tracks})
    except Exception as exc:
        logging.warning(f"[LB] Could not load playlists from Plex: {exc}")
    return playlists


_LB_SYNC_EXCLUDED = {"Discover Weekly", "Release Radar"}


def sync_playlists_to_lb(plex, plex_json_path: str, lb_token: str, lb_username: str, mb_cache_file: str = "", unmatched_file: str = "") -> dict:
    """
    Sync Plex playlists (from JSON + live Plex) to ListenBrainz.
    Creates missing playlists and adds missing tracks to existing ones.
    Compares by MusicBrainz recording MBID to avoid duplicates regardless of
    how the artist name is stored in LB (e.g. Spotify imports use canonical MB names).
    Playlists in _LB_SYNC_EXCLUDED are never synced.
    Returns a summary dict with created/updated/skipped/errors counts.
    """
    _load_mb_cache(mb_cache_file)

    json_playlists = _load_json_playlists(plex_json_path)
    plex_playlists = _load_plex_playlists(plex)
    merged = _merge_playlists(json_playlists, plex_playlists)
    merged = [pl for pl in merged if pl["title"] not in _LB_SYNC_EXCLUDED]

    if not merged:
        logging.info("[LB] No playlists to sync.")
        return {"created": 0, "updated": 0, "skipped": 0, "errors": 0}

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
        return {"created": 0, "updated": 0, "skipped": 0, "errors": 1}

    created = updated = skipped = errors = 0

    for pl in merged:
        name = pl["title"]
        tracks = pl["items"]
        try:
            if name in existing:
                mbid = existing[name]
                time.sleep(0.5)  # avoid 429 on rapid sequential playlist fetches
                lb_tracks = get_lb_playlist_tracks(mbid, lb_token)
                lb_mbid_set = {t["mbid"] for t in lb_tracks if t["mbid"]}
                lb_name_set = {
                    (_normalize(t["creator"]), _normalize(t["title"]))
                    for t in lb_tracks
                }
                missing = []
                for t in tracks:
                    track_mbid = _lookup_mbid(t.get("artist", ""), t.get("title", ""))
                    if track_mbid and track_mbid in lb_mbid_set:
                        continue
                    if not track_mbid and (_normalize(t.get("artist", "")), _normalize(t.get("title", ""))) in lb_name_set:
                        continue
                    missing.append(t)
                _save_mb_cache(mb_cache_file)
                if missing:
                    pl_unmatched = []
                    matched, skipped_tracks = add_tracks_to_lb_playlist(mbid, lb_token, missing, unmatched_out=pl_unmatched)
                    _save_unmatched(unmatched_file, name, pl_unmatched)
                    logging.info(f"[LB] Updated '{name}': {matched} added, {skipped_tracks} skipped (no MBID)")
                    updated += 1
                else:
                    logging.debug(f"[LB] Skipped '{name}': all tracks already present")
                    skipped += 1
            else:
                mbid = create_lb_playlist(lb_token, name)
                if not mbid:
                    logging.error(f"[LB] Failed to create playlist '{name}'")
                    errors += 1
                    continue
                pl_unmatched = []
                matched, skipped_tracks = add_tracks_to_lb_playlist(mbid, lb_token, tracks, unmatched_out=pl_unmatched)
                _save_unmatched(unmatched_file, name, pl_unmatched)
                _save_mb_cache(mb_cache_file)
                logging.info(f"[LB] Created '{name}': {matched} added, {skipped_tracks} skipped (no MBID)")
                created += 1
        except Exception as exc:
            logging.error(f"[LB] Error processing playlist '{name}': {exc}")
            errors += 1

    logging.info(f"[LB] Sync done - created: {created}, updated: {updated}, skipped: {skipped}, errors: {errors}")
    return {"created": created, "updated": updated, "skipped": skipped, "errors": errors}


def _lb_request(method: str, path: str, lb_token: str, timeout: int = 30, **kwargs) -> requests.Response:
    """
    Call the ListenBrainz API, waiting out 429 rate limits (30 requests per
    10 seconds). The caller checks the status.
    """
    for _ in range(4):
        resp = _session.request(method, f"{LB_API_BASE}{path}", headers=_lb_headers(lb_token), timeout=timeout, **kwargs)
        if resp.status_code != 429:
            break
        wait = int(resp.headers.get("X-RateLimit-Reset-In", 10)) + 1
        logging.debug(f"[LB] Rate limited on {path}, waiting {wait}s")
        time.sleep(wait)
    return resp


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


def _sync_loved(music_sections: list, lb_token: str, state: dict, mb_cache_file: str = "") -> None:
    loved_hashes = set(state.get("lb_loved_hashes", []))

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
                pending.append((artist, track.title, track_hash))

    uncached = sum(1 for a, t, _ in pending if (_normalize(a), _normalize(t)) not in _mb_cache)
    logging.info(f"[LB] {rated} tracks rated 4-5 stars, {rated - len(pending)} already loved, {len(pending)} to process")
    if uncached:
        logging.info(f"[LB] {uncached} need a MusicBrainz lookup at 1 req/s: up to ~{uncached * 2 // 60 + 1} min, "
                     "progress is logged every 30s and cached, so a restart resumes where it left off")

    loved = no_mbid = rejected = 0
    last_report = last_save = time.time()
    for i, (artist, title, track_hash) in enumerate(pending, 1):
        mbid = _lookup_mbid(artist, title)
        if not mbid:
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
    logging.info(f"[LB] Loved {loved} new tracks"
                 + (f", {no_mbid} skipped (no MusicBrainz match)" if no_mbid else "")
                 + (f", {rejected} rejected by ListenBrainz" if rejected else ""))


def sync_plex_to_lb(plex, lb_token: str, mb_cache_file: str = "") -> None:
    """Send Plex play history and loved tracks (4-5 stars) to ListenBrainz."""
    state = load_sync_state()
    music_sections = [s for s in plex.library.sections() if s.type == "artist"]

    try:
        _sync_listens(music_sections, lb_token, state)
    except Exception as exc:
        logging.error(f"[LB] Could not send listens: {exc}")

    _load_mb_cache(mb_cache_file)
    try:
        _sync_loved(music_sections, lb_token, state, mb_cache_file)
    except Exception as exc:
        logging.error(f"[LB] Could not send loved tracks: {exc}")
    _save_mb_cache(mb_cache_file)
    save_sync_state(state)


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
            {"title": t["title"], "artist": t["creator"], "album": t["album"], "duration": t["duration"]}
            for t in get_lb_playlist_tracks(playlist_mbid, lb_token, fetch_metadata=True)
            if t["title"] and t["creator"]
        ]
    except Exception as exc:
        logging.error(f"[DISCOVER WEEKLY] Failed to get recommendations from ListenBrainz: {exc}")
        return []
    # Filter before truncating, so the whole weekly playlist is worked through
    # across cycles instead of the same first N tracks being re-offered.
    state = load_sync_state()
    fresh = filter_already_recommended(tracks, state, "DISCOVER WEEKLY")
    return _finish_recommendations(fresh[:max_tracks], state, "DISCOVER WEEKLY")


def _release_tracks(release: dict) -> list:
    """Fetch the track list of a ListenBrainz fresh release from MusicBrainz."""
    data = musicbrainzngs.get_release_by_id(release["release_mbid"], includes=["recordings", "artist-credits"])
    info = data.get("release", {})
    # First credited artist only: a full credit can be too long for a folder name.
    credits = [c for c in info.get("artist-credit", []) if isinstance(c, dict)]
    artist = credits[0]["artist"]["name"] if credits else release["artist_credit_name"]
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
        return []

    releases = [
        r for r in releases
        if r.get("release_mbid") and r.get("release_group_primary_type") in ("Album", "Single", "EP")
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
            tracks.extend(filter_already_recommended(_release_tracks(release), state, "RELEASE RADAR"))
        except Exception as exc:
            logging.debug(f"[RELEASE RADAR] Could not get tracks for '{release.get('release_name')}': {exc}")
    return _finish_recommendations(tracks[:max_tracks], state, "RELEASE RADAR")
