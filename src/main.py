"""
main.py - Entry point for Plex-Track-Manager

Generates Discover Weekly and Release Radar playlists using ListenBrainz
(or, if ListenBrainz is not configured, Last.fm) based on your Plex listening
history, then downloads tracks via yt-dlp.
"""

import os
import re
import logging
import time

from common_utils import record_step_failure, warn_if_not_mounted, SYNC_STATE_FILE
from plexapi.exceptions import Unauthorized
from plexapi.server import PlexServer
from requests.exceptions import ConnectionError, ConnectTimeout

from lastfm_utils import (
    get_lastfm_network,
    sync_plex_to_lastfm,
    generate_discover_weekly,
    generate_release_radar,
)
from plex_utils import (
    get_one_star_tracks,
    delete_plex_track,
    reset_stats,
    print_sync_recap,
    ensure_local_files,
    build_plex_track_set,
    trigger_plex_scan,
    normalize_for_matching,
    clean_track_title,
    load_mbid_index,
    local_mbid_set,
)
from listenbrainz_utils import (
    _title_key,
    excluded_playlist,
    sync_playlists_to_lb,
    get_lb_playlists,
    get_lb_playlist_tracks,
    remove_track_from_all_lb_playlists,
    get_plex_mbid_set,
    sync_plex_to_lb,
    generate_lb_discover_weekly,
    generate_lb_release_radar,
)

VERSION = "0.15.5" # x-release-please-version

log_level = (os.environ.get("LOG_LEVEL") or "INFO").upper()
if log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
    log_level = "INFO"
logging.basicConfig(
    format="%(asctime)s %(levelname)s: %(message)s",
    level=log_level,
)

# Step 5, as its header and the recap name it. Kept away from the VERSION line:
# every release rewrites that line, and a neighbouring change becomes a merge conflict.
STEP_LB_TO_PLEX = "ListenBrainz playlists \u2192 Plex downloads"

BANNER = r"""
__________.__                  ___________                     __        _____                                             
\______   \  |   ____ ___  ___ \__    ___/___________    ____ |  | __   /     \ _____    ____ _____     ____   ___________ 
 |     ___/  | _/ __ \  \/  /   |    |  \_  __ \__  \ _/ ___\|  |/ /  /  \ /  \__  \  /    \__  \   / ___\_/ __ \_  __ \
 |    |   |  |_\  ___/ >    <    |    |   |  | \// __ \  \___|    <  /    Y    \/ __ \|   |  \/ __ \_/ /_/  >  ___/|  | \/
 |____|   |____/\___  >__/\_ \   |____|   |__|  (____  /\___  >__|_ \ \____|__  (____  /___|  (____  /\___  / \___  >__|   
                    \/      \/                       \/     \/     \/         \/     \/     \/     \//_____/      \/       
                                    v{version}
"""

release_version = os.environ.get("RELEASE_VERSION", "").lstrip("v") or VERSION
BANNER = BANNER.replace("{version}", release_version)

print(BANNER)
logging.info(f"Starting Plex-Track-Manager v{release_version}...")


def connect_plex(plex_url, plex_token, retries=5, delay=10):
    for attempt in range(1, retries + 1):
        try:
            plex = PlexServer(plex_url, plex_token)
            logging.info("[PLEX] Connected to Plex server.")
            return plex
        except Unauthorized:
            logging.error(
                f"[PLEX] {plex_url} rejected PLEX_TOKEN (401 Unauthorized). "
                "The token is wrong, expired or revoked: set a new one and recreate the container."
            )
            return None
        except (ConnectionError, ConnectTimeout) as e:
            if attempt < retries:
                logging.warning(f"[PLEX] Connection attempt {attempt}/{retries} failed: {e}. Retrying in {delay}s...")
                time.sleep(delay)
            else:
                logging.error(f"[PLEX] Failed to connect after {retries} attempts: {e}")
                return None


def connect_lastfm():
    """Return a Last.fm network, or None when Last.fm is not configured or login fails."""
    credentials = [os.environ.get(name) for name in
                   ("LASTFM_API_KEY", "LASTFM_API_SECRET", "LASTFM_USERNAME", "LASTFM_PASSWORD")]
    if not all(credentials):
        return None
    network = get_lastfm_network(*credentials)
    if network:
        logging.info("[LASTFM] Connected to Last.fm.")
    return network


def log_step(number: int, total: int, title: str) -> None:
    """Print a visible header so the log shows which part of the cycle is running."""
    logging.info("")
    logging.info(f"\u2501\u2501 [{number}/{total}] {title} " + "\u2501" * max(0, 44 - len(title)))


def main():
    plex_url = os.environ.get("PLEX_URL")
    plex_token = os.environ.get("PLEX_TOKEN")
    music_path = os.environ.get("MUSIC_PATH") or "/music"
    lb_token = os.environ.get("LISTENBRAINZ_TOKEN", "")
    lb_username = os.environ.get("LISTENBRAINZ_USERNAME", "")
    plex_json_path = os.environ.get("PLEX_PLAYLISTS_JSON") or "/app/src/plex_playlists.json"
    mb_cache_file = os.environ.get("MB_CACHE_FILE") or "/data/mb_cache.json"
    unmatched_tracks_file = os.environ.get("UNMATCHED_TRACKS_JSON", "")
    if lb_token and not lb_username:
        logging.warning("[LB] LISTENBRAINZ_TOKEN set but LISTENBRAINZ_USERNAME not set. LB sync disabled.")
        lb_token = ""

    if not plex_url or not plex_token:
        logging.error("[PLEX] PLEX_URL and PLEX_TOKEN must be set. Exiting.")
        return

    plex = connect_plex(plex_url, plex_token)
    if not plex:
        return

    warn_if_not_mounted(music_path, "MUSIC_PATH")
    warn_if_not_mounted(os.path.dirname(SYNC_STATE_FILE), "SYNC_STATE_FILE folder")
    if lb_token:
        warn_if_not_mounted(os.path.dirname(mb_cache_file), "MB_CACHE_FILE folder")

    network = None if lb_token else connect_lastfm()
    if not lb_token and not network:
        logging.warning(
            "[SYNC] Neither ListenBrainz nor Last.fm is available: "
            "no recommendations, only 1-star cleanup will run."
        )

    seconds_to_wait = int(os.environ.get("SECONDS_TO_WAIT", "") or 3600)
    max_discover_tracks = int(os.environ.get("MAX_DISCOVER_TRACKS", "") or 20)
    max_radar_tracks = int(os.environ.get("MAX_RADAR_TRACKS", "") or 20)
    radar_days_back = int(os.environ.get("RADAR_DAYS_BACK", "") or 30)

    total_steps = 7 if lb_token else 5
    cycle = 0
    while True:
        try:
            cycle += 1
            cycle_start = time.time()
            reset_stats()
            logging.info(f"\U0001F501 [CYCLE {cycle}] Starting sync cycle")
            load_mbid_index(music_path)

            discover_tracks, radar_tracks = [], []
            if lb_token:
                log_step(1, total_steps, "Plex \u2192 ListenBrainz: listens and loved tracks")
                sync_plex_to_lb(plex, lb_token, mb_cache_file, music_path=music_path,
                                plex_music_path=os.environ.get("PLEX_MUSIC_PATH", ""),
                                tag_cache_file=os.environ.get("PLEX_TAG_CACHE", ""))
                log_step(2, total_steps, "Discover Weekly")
                discover_tracks = generate_lb_discover_weekly(lb_username, lb_token, max_tracks=max_discover_tracks)
            elif network:
                log_step(1, total_steps, "Plex \u2192 Last.fm: scrobbles and loved tracks")
                sync_plex_to_lastfm(plex, network)
                log_step(2, total_steps, "Discover Weekly")
                discover_tracks = generate_discover_weekly(network, max_tracks=max_discover_tracks)
            else:
                log_step(1, total_steps, "Listening sync (skipped: no ListenBrainz or Last.fm)")
                log_step(2, total_steps, "Discover Weekly (skipped)")

            if discover_tracks:
                ensure_local_files(discover_tracks, "Discover Weekly", music_path)
            elif lb_token or network:
                logging.info("\U0001F3B5 [DISCOVER WEEKLY] No new tracks to recommend")

            if lb_token:
                log_step(3, total_steps, "Release Radar")
                radar_tracks = generate_lb_release_radar(
                    lb_username, lb_token, max_tracks=max_radar_tracks, days_back=radar_days_back)
            elif network:
                log_step(3, total_steps, "Release Radar")
                radar_tracks = generate_release_radar(network, max_tracks=max_radar_tracks, days_back=radar_days_back)
            else:
                log_step(3, total_steps, "Release Radar (skipped)")

            if radar_tracks:
                ensure_local_files(radar_tracks, "Release Radar", music_path)
            elif lb_token or network:
                logging.info("\U0001F4E1 [RELEASE RADAR] No new releases found")

            if lb_token:
                log_step(4, total_steps, "Plex playlists \u2192 ListenBrainz")
                # Additive only: the cycle treats ListenBrainz as the source of truth and never removes from it.
                # tools/scripts/sync_playlists_to_lb.py is the rectifier with Plex as the source of truth.
                sync_playlists_to_lb(plex, plex_json_path, lb_token, lb_username, mb_cache_file, unmatched_tracks_file,
                                     music_path=music_path, plex_music_path=os.environ.get("PLEX_MUSIC_PATH", ""))
                log_step(5, total_steps, STEP_LB_TO_PLEX)
                plex_track_set = build_plex_track_set(plex)
                plex_mbid_set = get_plex_mbid_set() | local_mbid_set()
                check_lb_missing_tracks(plex_track_set, plex_mbid_set, lb_token, lb_username, music_path)

            log_step(total_steps - 1, total_steps, "Plex library scan")
            trigger_plex_scan(plex, music_path)

            log_step(total_steps, total_steps, "1-star cleanup")
            process_one_star_deletions(plex, lb_token, lb_username)

            print_sync_recap(time.time() - cycle_start)

            logging.info(f"\U000023F3 [SLEEP] Waiting {seconds_to_wait}s before next sync cycle...")
            time.sleep(seconds_to_wait)
        except KeyboardInterrupt:
            logging.info("\U0001F44B [SHUTDOWN] Plex-Track-Manager stopped by user.")
            break
        except Exception as e:
            logging.error(f"\U0001F4A5 [ERROR] Unexpected error in main loop: {e}")
            time.sleep(60)


def check_lb_missing_tracks(plex_track_set: set, plex_mbid_set: set, lb_token: str, lb_username: str, music_path: str) -> None:
    """
    For every LB playlist, check which tracks are missing from the Plex library
    and download them via yt-dlp.

    Strategy (in order of reliability):
    1. MBID match against plex_mbid_set  — fast O(1): ids in local file tags plus
       ids the Plex→LB sync resolved for Plex tracks.
    2. Text match against plex_track_set — fallback for tracks with no known MBID.
       Requires re-fetching the playlist with fetch_metadata=True (MusicBrainz names).
    Only playlists that have tracks surviving step 1 trigger a second API call.
    """
    logging.info("\U0001F50D [LB] Checking LB playlists for tracks missing from Plex...")
    try:
        lb_playlists = get_lb_playlists(lb_username, lb_token)
    except Exception as exc:
        logging.error(f"\U0000274C [LB] Could not fetch LB playlists: {exc}")
        record_step_failure(STEP_LB_TO_PLEX, f"could not read your ListenBrainz playlists: {exc}")
        return

    not_checked = []  # playlists ListenBrainz did not return the tracks of
    by_key = {}
    for pl in lb_playlists:
        by_key.setdefault(_title_key(pl["title"]), []).append(pl["title"])
    for key, titles in by_key.items():
        if len(titles) > 1:
            logging.warning(f"[LB] ListenBrainz has {len(titles)} playlists that are the same name once case and "
                            f"punctuation are ignored: {', '.join(repr(t) for t in titles)}. Each has its own folder "
                            f"under MUSIC_PATH. If they are meant to be one playlist, delete the other on https://listenbrainz.org/user/{lb_username}/playlists/")

    for pl in lb_playlists:
        if excluded_playlist(pl["title"]):
            logging.info(f"[LB] '{pl['title']}': excluded by LB_EXCLUDE_PLAYLISTS, nothing downloaded")
            continue
        time.sleep(0.5)
        try:
            # Step 1: fast fetch — MBID only, no metadata roundtrip
            tracks = get_lb_playlist_tracks(pl["mbid"], lb_token, fetch_metadata=False)
        except Exception as exc:
            logging.warning(f"\u26A0\uFE0F  [LB] Could not fetch tracks for '{pl['title']}': {exc}")
            not_checked.append(pl["title"])
            continue

        # Partition by MBID presence in plex_mbid_set
        in_plex_by_mbid = {t["mbid"] for t in tracks if t["mbid"] and t["mbid"] in plex_mbid_set}
        unresolved = [t for t in tracks if t["mbid"] not in in_plex_by_mbid]

        if not unresolved:
            logging.info(f"\U00002705 [LB] '{pl['title']}': all {len(tracks)} track(s) in Plex (MBID match)")
            continue

        # Step 2: re-fetch with metadata for unresolved tracks only
        time.sleep(0.5)
        try:
            tracks_with_meta = get_lb_playlist_tracks(pl["mbid"], lb_token, fetch_metadata=True)
        except Exception as exc:
            logging.warning(f"\u26A0\uFE0F  [LB] Could not fetch metadata for '{pl['title']}': {exc}")
            not_checked.append(pl["title"])
            continue  # without names nothing can be matched or downloaded: not "all in Plex"

        unresolved_mbids = {t["mbid"] for t in unresolved}
        meta_map = {t["mbid"]: t for t in tracks_with_meta if t["mbid"]}

        missing = []
        for t in unresolved:
            meta = meta_map.get(t["mbid"], t)
            artist = meta.get("creator", "")
            title = clean_track_title(meta.get("title", ""))
            if not artist or not title:
                logging.debug(f"[LB] '{pl['title']}': skipping track with no metadata (mbid={t['mbid']})")
                continue
            norm_key = (normalize_for_matching(artist), normalize_for_matching(title))
            if norm_key in plex_track_set:
                continue  # found via text match
            album = meta.get("album", "")
            missing.append({"title": title, "artist": artist, "album": album, "duration": meta.get("duration"),
                            "mbid": t["mbid"], "artist_mbid": meta.get("artist_mbid", ""),
                            "release_mbid": meta.get("release_mbid", "")})

        if missing:
            logging.info(f"\U0001F4E5 [LB] '{pl['title']}': {len(missing)}/{len(tracks)} track(s) not in Plex, downloading...")
            ensure_local_files(missing, pl["title"], music_path)
        else:
            logging.info(f"\U00002705 [LB] '{pl['title']}': all {len(tracks)} track(s) in Plex "
                         f"({len(tracks) - len(unresolved)} MBID + {len(unresolved)} text match)")

    if not_checked:
        record_step_failure(STEP_LB_TO_PLEX, f"{len(not_checked)} playlist(s) not checked, ListenBrainz did not "
                                             f"return their tracks: {', '.join(not_checked)}")


def process_one_star_deletions(plex, lb_token: str = "", lb_username: str = "") -> None:
    """
    Scan all Plex music libraries for 1-star rated tracks and delete them
    from the Plex library and the filesystem.
    If lb_token is set, also removes the track from all ListenBrainz playlists.
    A failed LB removal is logged at CRITICAL level but does not stop the deletion.
    """
    logging.info("\U0001F5D1\uFE0F  [CLEANUP] Scanning for 1-star rated tracks...")

    music_sections = [s for s in plex.library.sections() if s.type == "artist"]
    total_deleted = 0
    lb_errors = False

    for section in music_sections:
        one_star = get_one_star_tracks(plex, section.title)
        if not one_star:
            continue

        logging.debug(f"\U0001F5D1\uFE0F  [CLEANUP] Found {len(one_star)} 1-star tracks in library '{section.title}'")

        for track_info in one_star:
            artist = track_info.get("artist", "Unknown")
            title = track_info.get("title", "Unknown")
            try:
                if delete_plex_track(track_info["plex_track"], section.title):
                    total_deleted += 1
            except Exception as e:
                logging.error(f"\U0001F5D1\uFE0F  [CLEANUP] Failed to delete: {e}")

            if lb_token:
                try:
                    remove_track_from_all_lb_playlists(lb_token, lb_username, artist, title)
                except Exception as exc:
                    logging.critical(
                        f"[CRITICAL][LB] Failed to remove 1-star track '{artist} - {title}' "
                        f"from ListenBrainz playlists. MANUAL CLEANUP REQUIRED. Error: {exc}"
                    )
                    lb_errors = True

    if lb_errors:
        logging.critical(
            "[CRITICAL][LB] One or more 1-star tracks could NOT be removed from ListenBrainz. "
            "See above entries for details."
        )
        record_step_failure("1-star cleanup", "a deleted track could not be removed from ListenBrainz, "
                                              "see the CRITICAL lines above")

    if total_deleted:
        logging.info(f"\U0001F5D1\uFE0F  [CLEANUP] Done - deleted {total_deleted} tracks")
    else:
        logging.info(f"\U0001F5D1\uFE0F  [CLEANUP] Done - scanned {len(music_sections)} libraries, no 1-star tracks found")


if __name__ == "__main__":
    main()
