"""
common_utils.py - Shared utilities for Plex-Track-Manager

Provides shared helpers for folder creation, retry logic, sync state and
recommendation cooldown.
"""

import os
import json
import logging
import time

# The filename predates ListenBrainz support and is kept so existing state is reused.
SYNC_STATE_FILE = os.environ.get("SYNC_STATE_FILE", "") or "/data/lastfm_sync_state.json"


def createFolder(folder_path):
    try:
        os.makedirs(folder_path, exist_ok=True)
        logging.debug(f"Ensured folder exists: {folder_path}")
    except Exception as e:
        logging.error(f"Failed to create folder {folder_path}: {e}")


def retry_with_backoff(func, *args, max_retries=5, **kwargs):
    backoff = 1
    for attempt in range(max_retries):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            if attempt == max_retries - 1:
                raise
            logging.warning(f"Attempt {attempt + 1} failed: {e}. Retrying in {backoff}s...")
            time.sleep(backoff)
            backoff *= 2
    raise Exception("Max retries exceeded")


def load_sync_state():
    if os.path.exists(SYNC_STATE_FILE):
        try:
            with open(SYNC_STATE_FILE, "r") as fh:
                return json.load(fh)
        except Exception:
            pass
    sync_full_history = (os.environ.get("SYNC_FULL_HISTORY") or "true").lower() in ["true", "1", "yes"]
    default_ts = 0 if sync_full_history else int(time.time())
    return {"last_scrobble_timestamp": default_ts, "loved_hashes": [], "recommendation_history": {}}


def save_sync_state(state):
    state_dir = os.path.dirname(SYNC_STATE_FILE)
    if state_dir:
        os.makedirs(state_dir, exist_ok=True)
    with open(SYNC_STATE_FILE, "w") as fh:
        json.dump(state, fh, indent=2)


def _track_hash(artist: str, title: str) -> str:
    return f"{artist}:{title}".lower().strip()


def _get_recommendation_history(state: dict) -> dict:
    return state.get("recommendation_history", {})


def record_recommended_tracks(state: dict, tracks: list):
    history = state.get("recommendation_history", {})
    now = int(time.time())
    for track in tracks:
        h = _track_hash(track.get("artist", ""), track.get("title", ""))
        history[h] = now
    state["recommendation_history"] = history


def filter_already_recommended(tracks: list, state: dict, playlist_label: str) -> list:
    cooldown_days = int(os.environ.get("RECOMMENDATION_COOLDOWN_DAYS", "") or 90)
    cooldown_seconds = cooldown_days * 86400
    now = int(time.time())
    history = _get_recommendation_history(state)
    filtered = []
    skipped = 0
    for track in tracks:
        h = _track_hash(track.get("artist", ""), track.get("title", ""))
        last_recommended = history.get(h)
        if last_recommended and (now - last_recommended) < cooldown_seconds:
            skipped += 1
            continue
        filtered.append(track)
    if skipped:
        logging.debug(f"\U0001F504 [{playlist_label}] Skipped {skipped} recently recommended tracks (cooldown: {cooldown_days}d)")
    return filtered
