# Plex-Track-Manager

Plex-Track-Manager syncs your Plex listening habits to ListenBrainz, generates **Discover Weekly** and **Release Radar** playlists from its recommendations, and downloads tracks using **yt-dlp**. Files are organized for seamless Plex Smart Playlist integration.

---

## How it works

1. **Plex -> ListenBrainz sync**: At each cycle the app sends your recent play history to ListenBrainz and marks highly-rated tracks (4-5 stars) as loved.
2. **Discover Weekly**: Takes tracks from your ListenBrainz "Weekly Exploration" playlist (max 20 by default).
3. **Release Radar**: Takes your ListenBrainz fresh releases (last 30 days) and collects the track listings from MusicBrainz. Live albums and live recordings are left out of both playlists.
4. **Download**: Missing tracks are downloaded from YouTube via yt-dlp (FLAC preferred, MP3 fallback).
5. **ListenBrainz sync**: Plex playlists are pushed to ListenBrainz. Tracks in your LB playlists that are missing from Plex are downloaded automatically.
6. **1-Star cleanup**: Tracks you rate 1-star in Plex are deleted from the library, filesystem, and all ListenBrainz playlists they appear in.
7. **Plex Smart Playlists** automatically pick up the new files based on folder path filters.

---

## Features

- **Listening sync** - Sends loved tracks and play history from Plex to ListenBrainz
- **Discover Weekly** - Tracks recommended by ListenBrainz (configurable count)
- **Release Radar** - New releases from artists you listen to
- **Last.fm (optional)** - Used for the three features above only when ListenBrainz is not configured. Last.fm requires a Pro subscription for recommendations
- **High-quality downloads** - FLAC preferred, MP3 fallback via yt-dlp
- **Smart file organization** - `MUSIC_PATH/<Playlist>/<Artist>/<Album>/<Artist - Track>.flac`
- **Intelligent caching** - Checks for existing FLAC/MP3 before downloading
- **Metadata tagging** - Clean artist, track and album tags written after download (YouTube junk stripped)
- **ListenBrainz integration** - Syncs Plex playlists to ListenBrainz and downloads tracks missing from Plex
- **1-Star rating cleanup** - Delete unwanted tracks from Plex, disk, and all ListenBrainz playlists
- **Continuous sync** - Runs in a loop with configurable wait time
- **Docker support** - Ready-to-use container
- **Maintenance scripts** - Repair naming, tags, duplicates and sync conflicts in the library, bulk-rate a playlist, or run the ListenBrainz playlist sync once: see [tools/scripts/README.md](tools/scripts/README.md)

---

## Configuration

| Variable | Description | Required | Default |
| :--- | :--- | :--- | :--- |
| `PLEX_URL` | Full URL for your Plex server (e.g. `http://localhost:32400`). | Yes | |
| `PLEX_TOKEN` | Your Plex authentication token. | Yes | |
| `MUSIC_PATH` | Where music is stored/downloaded, as seen *inside this container*: the right-hand side of your volume mount, not the host or NAS path. | Yes | `/music` |
| `LASTFM_API_KEY` | Last.fm API key. Ignored when ListenBrainz is configured. | No | |
| `LASTFM_API_SECRET` | Last.fm API secret. | No | |
| `LASTFM_USERNAME` | Last.fm username. | No | |
| `LASTFM_PASSWORD` | Last.fm password. | No | |
| `PREFER_FLAC` | Download FLAC when available, MP3 fallback (`true`/`false`). | No | `true` |
| `SECONDS_TO_WAIT` | Seconds between sync cycles. | No | `3600` |
| `LOG_LEVEL` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). | No | `INFO` |
| `DOWNLOAD_DELAY` | Seconds between track downloads. | No | `0.1` |
| `MAX_DISCOVER_TRACKS` | Maximum tracks in Discover Weekly playlist. | No | `20` |
| `MAX_RADAR_TRACKS` | Maximum tracks in Release Radar playlist. | No | `20` |
| `RADAR_DAYS_BACK` | How many days back to check for new releases. | No | `30` |
| `RECOMMENDATION_COOLDOWN_DAYS` | Days before a previously recommended track can appear again in Discover Weekly or Release Radar. | No | `90` |
| `SYNC_FULL_HISTORY` | On first run, send the entire Plex history to ListenBrainz (or Last.fm) (`true`/`false`). When `false`, only future plays are synced. | No | `true` |
| `SYNC_STATE_FILE` | Path to the JSON file that stores sync state (last sent play, loved tracks, recommendation history). Must be on a persistent volume in Docker. The filename is historical; it is used for ListenBrainz too. | No | `/data/lastfm_sync_state.json` |
| `LISTENBRAINZ_TOKEN` | Your ListenBrainz user token. If not set, all LB steps are skipped. | Recommended | |
| `LISTENBRAINZ_USERNAME` | Your ListenBrainz username. Required when token is set. | Recommended | |
| `PLEX_PLAYLISTS_JSON` | Path to a `plex_playlists.json` seed file used as an additional playlist source. | No | `/app/src/plex_playlists.json` |
| `UNMATCHED_TRACKS_JSON` | Path to a directory where per-playlist JSON files of unmatched tracks are saved. One file per playlist, named `<playlist>.json`. Only written when there are tracks with no MBID match. | No | |
| `MB_CACHE_FILE` | Path to persist the MusicBrainz MBID lookup cache between runs. Speeds up sync after the first cycle. Must be on a persistent volume in Docker. | No | `/data/mb_cache.json` |
| `MBID_INDEX_FILE` | Path of the index of MusicBrainz recording ids found in your local files' tags. Lets the app recognise a track by id instead of by name and skip re-reading unchanged files each cycle. Must be on a persistent volume in Docker. | No | `/data/mbid_index.json` |
| `PLEX_MUSIC_PATH` | The folder `MUSIC_PATH` corresponds to *as Plex sees it*, used to find the libraries to scan after downloads. Needed when Plex and this container mount the music under different paths (e.g. `/Volume3/Music` on the Plex host vs `/music` here). | No | same as `MUSIC_PATH` |
| `PLEX_SCAN_LIBRARIES` | Comma-separated Plex music library names to scan in full after downloads, as an alternative to `PLEX_MUSIC_PATH`. | No | |
| `QUARANTINE_PATH` | Where downloads that fail validation (wrong video, live recording, wrong length) are moved. A quarantined track is not downloaded again until its file is removed from this folder. | No | `<MUSIC_PATH>/_quarantine` |
| `DURATION_TOLERANCE` | Seconds a download may differ from the expected track length before it is quarantined. | No | a quarter of the track, at least 45 |
| `LB_EXCLUDE_PLAYLISTS` | Comma-separated playlist names that are never pushed to ListenBrainz and never downloaded for, e.g. `Mashup,Bootlegs`. Their files are not read either. Use it for playlists of bootlegs and mashups, which MusicBrainz does not know, and for playlists that are not music, such as audiobooks. | No | |
| `ACOUSTID_KEY` | AcoustID application key (free, from [acoustid.org/new-application](https://acoustid.org/new-application)). With it, the sound confirms names: a download whose fingerprint names another song is quarantined, and a file without a recording id gets one from its fingerprint when the fingerprint agrees with the file's artist and title. Without it, names only. | Recommended | |
| `ACOUSTID_USER_KEY` | Your personal AcoustID key (shown on your acoustid.org account page). Only used by `tools/scripts/set_track_id.py --submit` to teach AcoustID a fingerprint you matched by hand. | No | |

An empty value is treated as unset, so the default applies.

### Getting your ListenBrainz token

1. Log in at [ListenBrainz](https://listenbrainz.org)
2. Go to **Settings** -> **Music Services & API** -> **User API Token**
3. Copy the token value

### Last.fm (optional fallback)

Since December 2026 Last.fm requires a [Pro subscription](https://support.last.fm/t/api-keys-will-require-pro-from-1st-december/121030) to create API keys and to use anything beyond scrobbling, so ListenBrainz is the default. If you have a working Pro key and do **not** configure ListenBrainz, set `LASTFM_API_KEY`, `LASTFM_API_SECRET`, `LASTFM_USERNAME` and `LASTFM_PASSWORD` and the app will sync, love and build both playlists through Last.fm instead. When ListenBrainz is configured the Last.fm variables are ignored.

### Getting your Plex token

1. Open Plex Web UI
2. Play any media item
3. Click the three-dot menu -> "Get Info" -> "View XML"
4. Look for `X-Plex-Token=` in the URL
5. Copy the token value

---

## Usage

### Local

````bash
export PLEX_URL="http://localhost:32400"
export PLEX_TOKEN="your_plex_token"
export MUSIC_PATH="/data/Music"
export LISTENBRAINZ_TOKEN="your_lb_token"
export LISTENBRAINZ_USERNAME="your_lb_username"

python src/main.py
````

### Docker

````bash
docker run -d \
  --name=plex-track-manager \
  -e PLEX_URL="http://plex:32400" \
  -e PLEX_TOKEN="your_plex_token" \
  -e MUSIC_PATH="/music" \
  -e PLEX_MUSIC_PATH="/path/to/your/music" \
  -e PREFER_FLAC="true" \
  -e LOG_LEVEL="INFO" \
  -e LISTENBRAINZ_TOKEN="your_lb_token" \
  -e LISTENBRAINZ_USERNAME="your_lb_username" \
  -e UNMATCHED_TRACKS_JSON="/data/unmatched" \
  -e MB_CACHE_FILE="/data/mb_cache.json" \
  -e ACOUSTID_KEY="your_acoustid_app_key" \
  -v /path/to/your/music:/music \
  -v /path/to/data:/data \
  nyancod3r/plex-track-manager:latest
````

`MUSIC_PATH` is the container-side path (`/music` here), and `PLEX_MUSIC_PATH` is where Plex sees the same folder (`/path/to/your/music` if Plex runs on the host). Getting `MUSIC_PATH` wrong makes the app download into the container itself, where Plex never sees the files and they are lost on recreate; the app warns about this at startup.

---

## Setting up Plex Smart Playlists

One-time setup per playlist:

1. In Plex Web UI go to **Music** -> **Playlists** -> **+ New Playlist** -> **Smart Playlist**
2. Configure filters:
   - **Type**: `Music`
   - **Folder** -> **contains** -> `<MUSIC_PATH>/Discover Weekly`
3. Save the playlist
4. Repeat for `Release Radar`

As Plex-Track-Manager downloads new tracks your Smart Playlists auto-update.

---

## File Organization

````
MUSIC_PATH/
  Discover Weekly/
    Kyuss/
      Blues for the Red Sun/
        Kyuss - Thumb.flac
    Rival Sons/
      Great Western Valkyrie/
        Rival Sons - Electric Man.flac
  Release Radar/
    All Them Witches/
      Nothing as the Ideal/
        All Them Witches - Saturnine & Iron Jaw.flac
````

Structure:
1. `MUSIC_PATH` - root music folder
2. Playlist name (`Discover Weekly` or `Release Radar`)
3. Artist name from track metadata
4. Album name from track metadata
5. Track file: `Artist - Track.flac` (or `.mp3`)

---

## 1-Star Rating Cleanup

When you rate a track 1-star (2 thumbs down) in Plex, Plex-Track-Manager will:
1. Detect the 1-star rating during the next sync cycle
2. Delete the track from your Plex library
3. Delete the local file from the filesystem
4. Remove the track from every ListenBrainz playlist it appears in (requires `LISTENBRAINZ_TOKEN`)

If the ListenBrainz removal fails, a `CRITICAL` log entry is written and the container keeps running. Check logs and remove the track manually on [ListenBrainz](https://listenbrainz.org) if this happens.

The app auto-detects all music-type libraries in Plex and scans each one.

---

## ListenBrainz Listening Sync and Recommendations

When `LISTENBRAINZ_TOKEN` and `LISTENBRAINZ_USERNAME` are set, every sync cycle will:

1. Send new Plex plays (server owner only) to ListenBrainz as listens. The first run sends your full history unless `SYNC_FULL_HISTORY=false`.
2. Mark tracks rated 4-5 stars in Plex as loved on ListenBrainz. The recording id is read from the file's own tags first (from `MUSIC_PATH`, or through the Plex server when the file is not mounted), because Plex's artist and title can be stale after the sanitizer renamed and retagged a file. A file without an id is looked up on MusicBrainz by Plex's names; tracks with no match are skipped. A rated track whose file is gone (Plex still lists a path that was renamed or deleted) is counted and reported: scan the library in Plex and empty its trash to clear those entries.
3. **Discover Weekly**: take up to `MAX_DISCOVER_TRACKS` tracks you have not been offered recently from your newest ListenBrainz "Weekly Exploration" playlist. ListenBrainz generates that playlist weekly once it has enough listening history; until then this step logs a notice and skips.
4. **Release Radar**: read your ListenBrainz fresh releases from the last `RADAR_DAYS_BACK` days (albums, singles and EPs), fetch their track lists from MusicBrainz and take up to `MAX_RADAR_TRACKS` new tracks. Live albums (MusicBrainz secondary type Live, or a title like "Live at Wembley 1992") are skipped, and so is any recommended track whose title marks it as a concert recording ("Crazy Train (Live from ...)"); a song merely called "Live Wire" is kept.

Tracks offered in either playlist are remembered for `RECOMMENDATION_COOLDOWN_DAYS`, so each cycle only downloads tracks you have not seen yet.

If you already imported your Last.fm history into ListenBrainz, set `SYNC_FULL_HISTORY=false` before the first run to avoid duplicate listens.

---

## ListenBrainz Playlist Sync

With the same two variables set, every sync cycle will also:

1. Read playlists from the live Plex server (and optionally from `PLEX_PLAYLISTS_JSON`)
2. Create any playlist on ListenBrainz that does not exist yet
3. Add any tracks missing from an existing ListenBrainz playlist
4. Check every track in every ListenBrainz playlist against your Plex library
5. Download any tracks not found in Plex via yt-dlp

Tracks are matched to MusicBrainz recording MBIDs before being added to ListenBrainz. A hit is only accepted when its title and artist credit are the ones asked for (ignoring case, punctuation and bracketed qualifiers such as `(2009 Remaster)`), so a cover or a different song by a similar name is never sent as yours. Tracks with no MBID match are skipped and optionally saved to `UNMATCHED_TRACKS_JSON`. Each playlist gets its own file named `<playlist>.json` inside that directory, written immediately after the playlist is processed.

Duplicate detection uses MBIDs rather than artist/title strings, so tracks imported from Spotify or other sources (which may use canonical MusicBrainz artist names) are correctly recognised as already present and not re-added. When a Plex track's file is reachable under `MUSIC_PATH` (with `PLEX_MUSIC_PATH` mapping Plex's paths), its id is read from the file's own `musicbrainz_trackid` tag and no lookup is needed.

The cycle only ever adds to ListenBrainz. To make ListenBrainz match Plex, removals included, run `tools/scripts/sync_playlists_to_lb.py` (see [tools/scripts/README.md](tools/scripts/README.md)).

The same ids are written into every downloaded file (`musicbrainz_trackid`, plus the artist, release and release-group ids when the source knows them). At the start of each cycle the app indexes the ids found in the tags under `MUSIC_PATH` (cached in `MBID_INDEX_FILE`, so only new or changed files are read). A ListenBrainz, Discover Weekly or Release Radar track whose recording id is already in a local file is never downloaded again, wherever that file lives, and a file found by name gets the id backfilled so it is matched by id from then on. Files that came from elsewhere have no id until `tools/scripts/sanitize_tracks.py` has tagged them; until then they are matched by name as before.

### Identifying files by sound

With `ACOUSTID_KEY` set, a file's sound is checked against its name. The image ships `fpcalc` (Chromaprint), which turns the first two minutes of a file into a fingerprint; AcoustID answers with the MusicBrainz recordings other users have linked to that sound, each with a score. A match is considered at a score of 0.9 or better, nothing below. The score says the sound matches, not that the link is right: users submit the links and some are wrong (one turned a song by The Dead South into "MYTK - Various Artists"). So a match only ever confirms a file's artist and title, or the id it already has, and never renames a file another song by itself. MusicBrainz placeholders such as "Various Artists" are never a match. Three places use it:

- **Every download** is fingerprinted after the duration and title checks. When the fingerprint names another song than the one asked for (a wrong video, or a concert recording where the studio track was wanted) the file is quarantined like any other bad download. A match for the same song on another release or remaster is fine, and the recording id the playlist asked for is kept. The fingerprint is written into the file (`acoustid_fingerprint`, with `acoustid_id` when it matched).
- **A Plex track whose file has no recording id** (loved-tracks and playlist sync, file reachable under `MUSIC_PATH`) is identified by its fingerprint when the match has the track's artist and title; the recording id, artist id and fingerprint go into the file, so the next cycle reads the id directly. When the sound is not recognised, or names another song, the track is looked up by name as before. Only `.flac` and `.mp3` files are asked about: an id cannot be stored in another format, so `tools/scripts/convert_audio.py` converts `.wav` and `.m4a` files first.
- **`tools/scripts/sanitize_tracks.py`** fingerprints every file it processes and stores the fingerprint, so the whole library is checked once; see [tools/scripts/README.md](tools/scripts/README.md). When the sound and the name disagree, nothing is changed: the run prints AcoustID's answer with the `set_track_id.py` command that applies it, for you to decide after listening. `set_track_id.py` can also teach AcoustID the fingerprint. Editing a track in Plex's web UI does not help here: Plex keeps those edits in its own database and never writes to the file.

MBID lookups are cached in memory and optionally persisted to `MB_CACHE_FILE`. The first sync cycle performs one MusicBrainz API request per track (rate-limited to 1 req/sec). Subsequent cycles skip already-cached lookups, making sync significantly faster.

MusicBrainz sheds load with `503 busy` answers even for clients that stay under its rate limit. A lookup that gets one is retried for the time MusicBrainz asks (`Retry-After`), up to three attempts. Every busy answer also doubles the gap before the next request, up to 16 seconds, and every hit halves it again, so the app slows down for as long as MusicBrainz is busy. A lookup that still fails is never cached as "no match": the track is skipped for this cycle, counted in the log as "MusicBrainz unreachable", left out of the unmatched file, and looked up again next cycle. After three failed lookups in a row, lookups pause for 30 minutes so an outage does not stall the cycle or keep MusicBrainz busy. Hits are persisted to `MB_CACHE_FILE`, and so are genuine misses, with the time they were checked: a track MusicBrainz has no match for is not asked about again for 30 days, then once more, since MusicBrainz keeps adding recordings. A new or renamed file is a new artist and title, so it is looked up at once.

A title that ends in a qualifier made only of filler words ("Take Me Into Your Skin - Mix", "Song (Original Mix)", "Song (Album Version)") is looked up as the plain song, because MusicBrainz has no recording by that name; "Club Mix", "Radio Edit" and "Remix" name other recordings and are kept. The sanitizer applies the same rule, so such a file is renamed to the MusicBrainz title.

A title that carries qualifiers MusicBrainz does not ("Puercos (Pigs) - Spanish Version" for its "Puercos", "Highway 49 (feat. Eric Clapton)" for its "Highway 49") is retried without them, one qualifier at a time, and a hit is accepted only when every dropped qualifier is explained by it: a featured-artist credit, filler words, or words the hit's own title or disambiguation carries ("Spanish" and "Pigs" are both in 'spanish edit of "Pigs"'). "Pigs - Spanish Version" therefore never becomes the English "Pigs", and "Club Mix" or "Radio Edit" never become the plain song. The sanitizer applies the same rule.

A name lookup whose artist field is a YouTube channel name ("MUDDYWATERSVEVO", "Queen Official") tries the name without its channel suffix as the artist, then the title alone, accepting a recording whose artist is spelled inside the channel name ("muddywaters" in "muddywatersvevo"). The sanitizer does the same, so such a file gets its real artist and id.

A lookup asks for the studio recording. A well-known song has dozens of concert recordings on MusicBrainz that outrank its album version, so the search excludes recordings that only exist on live releases (unless the title itself names a concert recording), and among the hits the plain album version is preferred over demos, edits, instrumentals and compilation-only variants. A Plex playlist track whose title or file name describes a concert recording ("Orion (Turin, Italy - February 10, 2018)") is put on ListenBrainz as the studio recording of that song, and a concert id an older lookup cached for it is dropped. That studio lookup is made once per song and remembered in `MB_CACHE_FILE`, a "no studio recording" answer included, so concert tracks do not cost a MusicBrainz round trip every cycle; the studio id is deliberately not counted as "already in Plex", so the app downloads it. A playlist with five or more unresolved concert recordings logs its progress, and a MusicBrainz search that needs a third attempt logs the wait at INFO, so a slow MusicBrainz shows in the log instead of looking like a hang. `tools/scripts/sync_playlists_to_lb.py` additionally deletes such a file once the studio recording is on ListenBrainz, so the app downloads the right track. Ids cached by older versions for cleanly titled tracks may still be concert recordings; delete `MB_CACHE_FILE` once to have them looked up again.

---

## Troubleshooting

### Files not appearing in Plex

- Check the start of the log for a `[CONFIG] ... is NOT on a mounted volume` warning. `MUSIC_PATH` must be the *container-side* path of your music volume (`/music` in the example above), not the host or NAS path
- After each cycle with downloads the app asks Plex to scan the affected folders. Check the `[PLEX] Scan requested:` log line; if it warns that no library matched, it lists your Plex libraries' folders: set `PLEX_MUSIC_PATH` to the one that holds this music
- Verify `MUSIC_PATH` matches your Plex library path
- Check file permissions (Plex user needs read access)
- Verify Smart Playlist filter matches the folder path

### Download timeouts

- Check your internet connection
- Verify yt-dlp is installed: `yt-dlp --version`
- Test a manual download: `yt-dlp "ytsearch:Artist - Track Name"`
- Set `LOG_LEVEL=DEBUG` for detailed output

### No recommendations generated

- ListenBrainz only creates "Weekly Exploration" once it has enough listening history. You can import past scrobbles on its website
- Check that Plex has play history (Settings -> Manage Libraries -> show activity)
- Increase `RADAR_DAYS_BACK` if Release Radar is empty
- Run with `LOG_LEVEL=DEBUG` for detailed output

### ListenBrainz sync issues

- `401`/`403` errors: check `LISTENBRAINZ_TOKEN` (Settings -> Music Services & API on listenbrainz.org) and that `LISTENBRAINZ_USERNAME` is spelled exactly as on your profile
- "answered ... with something that is not JSON": ListenBrainz returned a page instead of data. The request is repeated after 10, 20 and 30 seconds; when it still fails the step is skipped for this cycle
- The cycle recap ends with "Not finished this cycle" and the steps that failed, each with its reason. A step that failed has checked nothing, so the recap never calls that "up to date"; the next cycle tries again
- "Listen rejected": the play had no artist or title in Plex, or a timestamp ListenBrainz does not accept; it is skipped and logged
- Make sure your Plex libraries have music-type sections

### Last.fm errors

- `Invalid method signature supplied`: `LASTFM_API_SECRET` does not match `LASTFM_API_KEY`, or has stray quotes
- Error code `33` or recommendation calls failing: your Last.fm account needs an active Pro subscription for anything beyond scrobbling. Switch to ListenBrainz

---

## Requirements

- Python 3.11+
- `plexapi` (Plex server integration)
- `pylast` (Last.fm API client, only used for the optional fallback)
- `musicbrainzngs` (MusicBrainz API for release track lists)
- `yt-dlp` (YouTube downloader, system package)
- `youtube-search-python` (YouTube search)
- `mutagen` (Audio metadata handling)
- `requests` (ListenBrainz and MusicBrainz API calls)

Install with:

````bash
pip install -r requirements.txt
````

---

## Migration from Plexify (v3.x)

**Removed:**
- All Spotify integration (`spotipy`, `spotdl`, `SPOTIPY_*` env vars, `SPOTIFY_*` env vars)
- Spotify playlist syncing
- Spotify track removal from playlists
- `generate_spotify_token.py`

**New:**
- ListenBrainz integration for listening history, loved tracks and recommendations (Last.fm available as an optional fallback)
- MusicBrainz integration for release track lists
- Auto-generated Discover Weekly and Release Radar playlists

**What stays the same:**
- yt-dlp download engine
- File organization structure (`<Playlist>/<Artist>/<Album>/<Track>`)
- FLAC/MP3 preference
- 1-star rating cleanup (now Plex + filesystem only, no Spotify)
- Plex Smart Playlist approach
- Docker deployment

**Migration steps:**
1. Remove all `SPOTIPY_*` and `SPOTIFY_*` environment variables
2. Create a ListenBrainz account and copy your user token
3. Add `LISTENBRAINZ_TOKEN` and `LISTENBRAINZ_USERNAME`
4. Delete old cache files (`spotify_playlists.json`)
5. Create Plex Smart Playlists for `Discover Weekly` and `Release Radar`
6. Existing downloaded music files are unaffected

---

## Support

For issues, feature requests, or questions:
- GitHub Issues: [NyanCod3r/Plex-Track-Manager](https://github.com/NyanCod3r/Plex-Track-Manager/issues)
