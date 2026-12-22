# Maintenance scripts

One-off tools for the music library that Plex-Track-Manager manages. None of them run inside the container; you run them by hand, on the machine that has the music folder mounted.

All scripts that touch files default to a **dry run** that only prints what would happen. Add `--apply` to make changes. Every file-touching script takes `--root`, which defaults to the `MUSIC_PATH` environment variable.

## Setup

Use the app's own dependencies:

```bash
cd Plex-Track-Manager
python3 -m venv venv && . venv/bin/activate
pip install -r requirements.txt
export MUSIC_PATH=/path/to/music
```

Scripts that talk to Plex or ListenBrainz read the same environment variables as the app: `PLEX_URL`, `PLEX_TOKEN`, `LISTENBRAINZ_TOKEN`, `LISTENBRAINZ_USERNAME`.

**Identifying files by sound.** `sanitize_tracks.py`, `repair_numbered_tracks.py` and `set_track_id.py` use AcoustID when `ACOUSTID_KEY` is set (a free key from [acoustid.org/new-application](https://acoustid.org/new-application)) and the `fpcalc` binary is installed: `apt install libchromaprint-tools` on Debian/Ubuntu, `apk add chromaprint` on Alpine, `brew install chromaprint` on macOS, or set `FPCALC` to its path. A fingerprint match with a score of 0.9 or better confirms what a file is called, or the id it already has; it never renames a file another song by itself (see `sanitize_tracks.py`). Below that score the scripts use names only. The easiest place that has everything (fpcalc, the music folder, the environment variables) is the app's own container:

```bash
docker exec -it plex-track-manager python3 /app/tools/scripts/sanitize_tracks.py --yolo
```

## Which script do I need?

| Problem | Script |
| :--- | :--- |
| Filenames or tags still contain `VEVO`, `Official Video`, `RHINO`, a YouTube URL | `sanitize_tracks.py` |
| Files added from other sources have no MusicBrainz id, so the app matches them by name only | `sanitize_tracks.py` |
| A file the fingerprint and the name lookups could not place, or placed wrongly | `set_track_id.py` with the recording's MusicBrainz URL |
| Files filed under a track number (`<playlist>/04/...`) by a sanitizer run before 2026-12-13 | `repair_numbered_tracks.py` |
| Files named `1-07 Artist - Title` or `08-artist_slug-title` | `fix_track_numbers.py` |
| Resilio / Syncthing left `*.sync-conflict-*` or `*_ter_conflict__*` copies | `fix_sync_conflicts.py` |
| `.wav` or `.m4a` files: the app handles `.flac` and `.mp3` only and cannot store an id in them | `convert_audio.py` |
| Same artist or album exists as two folders (`AC_DC` and `ACDC`) | `merge_duplicate_folders.py` |
| Same track exists twice under different names | `dedupe_music.py` |
| Same song in two album folders of one playlist, or a `.flac` next to an `.mp3` | `dedupe_across_albums.py` |
| A playlist folder contains a copy of itself (`Genre/Genre/...`) | `find_nested_genre_dupes.py` |
| Empty folders left behind after moving files | `remove_empty_folders.py` |
| Rate a whole Plex playlist at once (for example 1 star to purge it) | `plex_rate_playlist.py` |
| The last cycle downloaded tracks you do not want (ListenBrainz held wrong entries) | `undo_downloads.py` |
| Make ListenBrainz playlists match Plex playlists (add and remove), without running the loop | `sync_playlists_to_lb.py` |
| A concert recording was downloaded instead of the studio track (`Orion (Turin, Italy - 2018)`) | `sync_playlists_to_lb.py` puts the studio recording on ListenBrainz and deletes the file; the app downloads the right one |
| The same track appears more than once in a ListenBrainz playlist | `dedupe_lb_playlists.py` |
| Save Plex playlists to the JSON file the app can read | `export_plex_playlists.py` |

Typical cleanup order after a messy import: `fix_sync_conflicts.py`, `convert_audio.py`, `fix_track_numbers.py`, `sanitize_tracks.py`, `merge_duplicate_folders.py`, `dedupe_music.py`, `dedupe_across_albums.py`, `remove_empty_folders.py`.

## Library repair

### sanitize_tracks.py

Re-names and re-tags files that carry yt-dlp junk, and gives every file that lacks one a MusicBrainz recording id. With AcoustID set up (see Setup) every processed file is also identified by its sound, but the sound only confirms. A fingerprint match of 0.9 or better by the file's artist and of the file's song, or with the recording id the file already has, supplies the recording and its ids. A match that names another artist or song is never applied: AcoustID's links are submitted by its users and some are wrong (on 2026-12-14 they turned The Dead South's "Banjo Odyssey" into "MYTK - Various Artists"). The file keeps its name and id, only its fingerprint is stored, and the run prints what AcoustID said together with the `set_track_id.py` command that applies it if you have listened and agree; the end of the run lists every such file under "Files to check by hand". The fingerprint is stored in the file (`acoustid_fingerprint`, and `acoustid_id` when the match was trusted), and a file without that tag is processed once more for it.

MusicBrainz's placeholders are never a song: a recording titled or credited "Various Artists", "[unknown]" or another special-purpose artist is never a match, by sound or by name, and a file whose tags name one (`MYTK - Various Artists`) is flagged on every run instead of passing as clean. Before a file's artist, title or recording id changes, what it was is kept in its `ptm_previous` tag (newest last, up to five), and every applied change is written to `.ptm_changes.jsonl` in the music root (or the file `SANITIZE_LOG` names): what a run did can be read back, and any change undone with `set_track_id.py`. Everything below describes the name-based path.

A file is touched when it has no `musicbrainz_trackid` tag (every file the app downloaded before v0.11), has no fingerprint tag yet (with AcoustID on), or when a trigger word (`vevo`, `rhino`, `official video`, a YouTube URL in the tags, ...) is found in its name or in the tags yt-dlp fills (title, artist, album, comment, description, purl); a label called Rhino in the `organization` tag does not count. A file that already carries exactly what the sanitizer would write is reported as `already clean` and left alone, so rerunning the script is cheap. The clean artist, title and album come from MusicBrainz, the database ListenBrainz uses. A title ending in a filler qualifier (`Take Me Into Your Skin - Mix`, `Down Underground - Original Mix`, `(Album Version)`) is looked up as the plain song and renamed to MusicBrainz's title; `Club Mix`, `Radio Edit` and `Remix` are kept as they are. When the album folder is named like the song (`Tycho/Japan/`), a recording with exactly the file's title is still preferred over a variant such as `Japan (instrumental)` on that release. A ripped album's `26 - Out Of Time.flac` is not `Artist - Title`: a one- or two-digit first part is a track number, the artist is taken from the tags, and a file whose artist cannot be determined is skipped rather than filed under a number. Artist names are compared without a leading "The", so a file tagged `Rolling Stones` matches `The Rolling Stones`. A title with qualifiers MusicBrainz does not carry (`Puercos (Pigs) - Spanish Version`, `Highway 49 (feat. Eric Clapton)`) is matched to the plain recording when the hit explains every dropped qualifier, by a credit, filler words, or its own disambiguation; a `Club Mix` or `Radio Edit` never becomes the plain song. An artist tag that is a YouTube channel name (`MUDDYWATERSVEVO`, `Queen Official`) is resolved like the app does: the name without its channel suffix is tried as the artist, then the title alone, accepting the recording whose artist is spelled inside the channel name, so the file ends up as `Muddy Waters - Mannish Boy` with the right id. Files whose original name shares no words with the MusicBrainz match are flagged as possibly wrong audio and skipped. So are files whose old title or filename says the audio is a concert recording (`Live at`, a date, `(Turin, Italy - February 10, 2018)`, `@ Wacken 2019`): they are never given the studio recording's id; delete them or rate them 1 star in Plex.

`--root` can be the music folder (`<root>/<playlist>/<artist>/<album>`) or a single playlist folder (`<root>/<artist>/<album>`). The script tells the two apart once per run. A folder that holds `_quarantine` or `_review` is the music folder, and a folder next to one is a playlist folder: the app keeps its quarantine in the music folder, and `dedupe_across_albums.py` puts both there. The files below `_quarantine` and `_review` are never touched. Without those folders the file names decide: the music folder's subfolders are playlists, each with songs by many artists, while a playlist folder's subfolders hold one artist or a few (artist folders, or album folders in a playlist of one artist such as `Nine Inch Nails/Bad Witch/`). The run prints which layout it found. A file lying loose in a playlist folder, or in a folder that is not its artist (`Baseline/Hazchem - Overrider.mp3`), stays in that playlist and gets an artist folder there. When the artist or album folder already exists under another spelling that is itself a clean name (`LORN` for `Lorn`, `D‐operation Drop` with a Unicode hyphen), the track joins it instead of starting a second folder next to it; a folder whose name breaks the naming rules (`Church of the Fallen Reverend`) is not joined, and `merge_duplicate_folders.py` moves the rest of it to the clean name. A track that already sits in an album folder, or has an album tag, keeps that album without asking. When it has none, MusicBrainz is consulted: official studio releases only, with live, compilation and other secondary-type releases offered only when nothing else exists. Your answer is remembered for the rest of the run.

When MusicBrainz knows the recording, its recording, artist and release-group ids are written into the tags (`musicbrainz_trackid`, `musicbrainz_artistid`, `musicbrainz_releasegroupid`). The app writes the same tags to every file it downloads and uses them to recognise a track by id instead of by name, so this script is what gives files from other sources (rips, old downloads, hand-copied folders) the same treatment. An album that is a known release is shown as `[verified]` and takes its MusicBrainz spelling, so `Vol. 4 (2009 Remastered Version)` becomes `Vol 4`; `[keep]` means MusicBrainz did not recognise the album and it was left as is. MusicBrainz sheds load with `503 busy` answers even at 1 request per second; the script waits the second it asks for and tries again, up to eight times, which clears nearly all of them. When MusicBrainz still cannot be reached the file is skipped and counted, never retagged from local data, and the run stops after three such files in a row; rerun later.

Its naming rules are the same ones the app uses when it downloads, and the test suite checks that they stay identical (see [PROCESS_FLOW.md](../../PROCESS_FLOW.md), rules M2 and M6 to M9). A track without a real album goes to `Artist/Single/`. Folders emptied by a move are removed. When the clean path is already taken by another file, the file is retagged but not moved and reported as a duplicate; no `Title (1).flac` is ever created. `dedupe_music.py` removes such duplicates.

```bash
python3 sanitize_tracks.py                      # interactive dry run
python3 sanitize_tracks.py --apply              # ask before each change
python3 sanitize_tracks.py --apply --yes --structure artist_album   # only ask on ambiguous albums
python3 sanitize_tracks.py --yolo               # no questions at all
```

`--yolo` applies every change without confirmation, keeps the `Artist/Album/Track` layout unless `--structure` says otherwise, and when a track has no album and matches several releases it takes the first option: albums before EPs and singles, studio before live, earliest first. The pick is printed so you can see what it chose. Flagged files (possibly wrong audio or a live recording) and files MusicBrainz could not be reached for are still skipped.

Needs network access to musicbrainz.org (1 request per second).

### fix_track_numbers.py

Strips disc-track prefixes such as `2-07 ` and downloader slugs such as `08-dan_le_sac-` from filenames, artist tags and artist folders. Real names such as `50 Cent` or `8-Bit Arcade` are left alone.

When the clean name already exists next to the prefixed file, the two are compared byte for byte. An identical prefixed copy is deleted as a duplicate. A different one is reported as `[skip]` and left for you to check; nothing is overwritten.

```bash
python3 fix_track_numbers.py
python3 fix_track_numbers.py --apply
```

### fix_sync_conflicts.py

Recovers files that a sync tool renamed to `Name.sync-conflict-20260405-124555-SQLJ4CR.flac` or `Name_ter_conflict__20260405124555.flac`. Nothing is overwritten or deleted in the first pass:

- if the original name is free, the conflict copy is renamed back to it;
- otherwise it becomes `Name_to_check.flac` for you to compare.

Two optional passes clean up the `_to_check` files:

```bash
python3 fix_sync_conflicts.py --apply                                 # recover conflict copies
python3 fix_sync_conflicts.py --resolve-duplicates --apply            # flac beats mp3: keep the better format
python3 fix_sync_conflicts.py --dedupe-identical --apply              # drop byte-identical or near-identical copies
python3 fix_sync_conflicts.py --dedupe-identical --size-tolerance-mb 0 --apply   # exact matches only
```

### convert_audio.py

Converts every `.wav` and `.m4a` under `--root` to a format the app handles. The app and the other scripts handle `.flac` and `.mp3` only: any other file is not in the id index, `sanitize_tracks.py` skips it, and the app cannot store a recording id in it, so it is looked up by name every cycle.

| Source | Becomes | Check before anything is replaced |
| :--- | :--- | :--- |
| `.wav` | `.flac` | both files are decoded and their audio must be identical |
| `.m4a`, lossless (ALAC) | `.flac` | the same |
| `.m4a`, lossy (AAC) | `.mp3` | the `.mp3` must be as long as its source, within a second |

A lossy file goes to `.mp3`, at the quality the app downloads MP3 files in, because a FLAC of it would only be bigger. A WAV with 32-bit or floating point samples, which FLAC cannot hold exactly, fails the check and is left as it is and listed; so is an `.m4a` with another codec. Each file is encoded with ffmpeg to a temporary file in the same folder, and the new file takes the source's name, permissions and owner. The tags mutagen can read (the ID3 tag of a WAV, the tags of an M4A: title, artist, album, track number, MusicBrainz ids, cover) are written to it under the names the app reads; a WAV without an ID3 tag keeps the tags ffmpeg reads from it.

Nothing is deleted. The source is moved to `_wav_originals/` or `_m4a_originals/` in the music folder, at the path it had, and `moves.tsv` there lists every move with the columns `date from to replaced by`, so a file goes back by moving it from `to` to `from` and deleting the converted file. Delete those folders once Plex plays the new files. A file that already has its target next to it (`Song.flac` for `Song.wav`) is not encoded again: when the two pass the same check (an earlier run was interrupted) the source is moved aside, otherwise both stay and are listed. `_quarantine`, `_review` and every other folder starting with `_` or `.` are never entered.

It needs `ffmpeg` and `mutagen`; the app's container has both, and `MUSIC_PATH` is set there. A NAS shell often has no usable `ffmpeg`, so run it in the container. A copy of the script on the NAS can be fed to the container, so nothing is installed on the NAS (options go after the dash):

```bash
docker exec -i <container> python3 /app/tools/scripts/convert_audio.py
docker exec -i <container> python3 - --root /music/Breaks --apply < convert_audio.py
```

Elsewhere, keep `MUSIC_PATH` set when `--root` is one playlist folder: the originals must land in the music folder, outside the Plex libraries, or Plex keeps listing them.

```bash
python3 convert_audio.py                                       # dry run: counts per folder
python3 convert_audio.py --list                                # dry run: every file
python3 convert_audio.py --root "$MUSIC_PATH/Breaks" --apply   # one folder first
python3 convert_audio.py --apply                               # everything
```

Afterwards scan the libraries in Plex and empty its trash, so Plex lists the new files. Convert one folder first and look at it in Plex before running the rest: the track must still be in its playlist, play, and show the rating it had.

### merge_duplicate_folders.py

Merges sibling folders that are the same name once case and punctuation are ignored (`AC_DC`, `ACDC`, `Ac/Dc`). The kept spelling is the one the app writes: a name the naming rules leave unchanged (`Out Of The Cellar`, not `Out of the Cellar`) and without a copy suffix, then the spelling the files inside are named with (`Lil Deuce Deuce - asdfmovie song.flac` keeps `Lil Deuce Deuce`, not `Lildeucedeuce`), then the folder with the most files; the order the disk lists folders in never decides. `--keep` forces names to be the kept side. Run it on one playlist folder at a time: at the music root it compares the playlist folders themselves, and there the folder a Plex library reads must win, so pass those folder names, which are the libraries' locations and not their titles (the library titled `H4ck1nG` reads `H4cK1nG`): `--keep H4cK1nG,Pool.Side,MixMashUP`. Files already present in the kept folder are deleted from the duplicate. Only folders under the same parent are compared, so the same artist under two playlists is never merged.

```bash
python3 merge_duplicate_folders.py --root "$MUSIC_PATH/Punk.Pool.Party"
python3 merge_duplicate_folders.py --root "$MUSIC_PATH/Punk.Pool.Party" --apply
python3 merge_duplicate_folders.py          # pick a playlist folder from a menu
```

### dedupe_music.py

Finds tracks in the same folder whose name is the same once case, punctuation and a copy suffix such as ` (1)` are ignored, and keeps one copy. Files in different folders are never compared, so two playlist folders that differ only in case (`Pool.Side` and `Poolside`) are left for `merge_duplicate_folders.py`. Prefers the file without `_`, without the copy suffix, and with the shorter name. A `.flac` and an `.mp3` of the same song are not treated as duplicates. Names only: the audio is not compared, so a `Title (1).flac` that is really a different recording goes too.

```bash
python3 dedupe_music.py
python3 dedupe_music.py --apply
```

### dedupe_across_albums.py

Keeps one copy of each song in a playlist folder, where `dedupe_music.py` only looks inside one folder: the same song on its album and on a compilation, as the single and on the album, or as a `.flac` next to an `.mp3`. `--root` is one playlist folder and the script refuses the music folder, so a song is never taken out of one playlist because another playlist has it too. Two files are copies of one song when they are equally long (within 3 seconds) and their sound is identical (the MD5 of the decoded audio that every FLAC file stores), or they carry the same MusicBrainz recording id, or artist and title are the same once case, punctuation, a filler such as `(Official Video)` and a copy suffix such as ` (1)` are ignored. The copy kept is a `.flac` before an `.mp3`, then one with a MusicBrainz id (a `.flac` without one gets it on the next `sanitize_tracks.py` run), then one on an album rather than in `Single/` or on a `Various Artists` compilation, then the shortest path. With `--apply` the other copies are moved to `_quarantine/<playlist>/`.

Files with one artist and title but clearly different lengths are other versions of the song: a radio edit next to the album version, a live next to a studio recording. One of them stays in the playlist, chosen the same way, so the song never goes missing from the Plex playlist; with `--review` the others are moved to `_review/<playlist>/`, to listen to, rename (`Mandinka (Single Version)`) and put back when you like. Files that share one MusicBrainz id but are different songs by name and length (`Lifeforms` and `Life Form Ends`) are only listed: one of them carries a wrong id, which `set_track_id.py` fixes. A FLAC file whose header lacks the length (Plex shows it at 0:00) is never compared either, only listed under `NO LENGTH`: such headers can carry the same made-up MD5 on different songs, so even an identical MD5 counts only when both lengths are known and equal.

Nothing is deleted. `_quarantine` and `_review` sit next to the playlist folders and keep each file's path in the playlist; folders emptied by a move are removed. Every move is a line in `moves.tsv` there, with the columns `date from to why kept`, so a file goes back by moving it from `to` to `from`. While a copy sits in a playlist's `_quarantine` or `_review` folder, the app does not download that song again for that playlist, even when ListenBrainz still lists it under the moved copy's name. Delete the copy only when the song should come back on the next cycle.

```bash
python3 dedupe_across_albums.py --root "$MUSIC_PATH/Cringe.80"                    # dry run
python3 dedupe_across_albums.py --root "$MUSIC_PATH/Cringe.80" --apply            # move the extra copies
python3 dedupe_across_albums.py --root "$MUSIC_PATH/Cringe.80" --apply --review   # and the other versions
```

### find_nested_genre_dupes.py

Reports playlist folders that contain a copy of themselves, for example `Stoner.Blues.Rock/Stoner.Blues.Rock/...`, and lists any track that only exists in the nested copy. With `--flatten` it moves everything up into the real folder and removes the nested one.

```bash
python3 find_nested_genre_dupes.py
python3 find_nested_genre_dupes.py --flatten
python3 find_nested_genre_dupes.py --flatten --apply
```

### remove_empty_folders.py

Deletes empty folders, deepest first, so a parent that becomes empty is removed too. It only ever calls `rmdir`, which fails on a folder with files in it, so nothing with content can be removed.

```bash
python3 remove_empty_folders.py
python3 remove_empty_folders.py --apply
```

## Plex and ListenBrainz

### plex_rate_playlist.py

Gives every track in one Plex playlist the same star rating. The app does the rest on its next cycle: 4 and 5 stars are loved on ListenBrainz (or Last.fm), 1 star deletes the track from Plex, disk and every ListenBrainz playlist. Handy for purging a playlist of cover versions in one go.

```bash
python3 plex_rate_playlist.py --playlist "My Playlist" --stars 5
python3 plex_rate_playlist.py --playlist "Covers" --stars 1 --dry-run
```

### undo_downloads.py

Deletes the files the app downloaded in its last cycle. Use it when ListenBrainz held entries you never asked for and the app fetched them. The app names every downloaded track in the recap at the end of a cycle; the script reads the app's log, takes the last recap, and looks for each file where the app files a download: `<playlist>/<Artist>/<album>/<Artist> - <Title>.flac` or `.mp3`, with the app's own naming rules.

A file is deleted only when it is the one file of that name below the artist's folder and it was written after the cycle started. A track with no such file, with several, or with an older file is listed and left alone. Without `--apply` nothing is deleted and every file is listed. With `--apply` the album and artist folders that are empty afterwards go too.

The log is piped in, and the script runs in the app's container, because the times in the log and the paths are the container's:

```bash
docker logs <container> 2>&1 | docker exec -i <container> python3 /app/tools/scripts/undo_downloads.py
docker logs <container> 2>&1 | docker exec -i <container> python3 /app/tools/scripts/undo_downloads.py --apply
```

A container whose image is older than the script gets it with `docker cp undo_downloads.py <container>:/app/tools/scripts/`, which restarts nothing. Afterwards scan the libraries in Plex and empty its trash. The entries stay on ListenBrainz: remove them there too (`sync_playlists_to_lb.py`), or the next cycle downloads the files again.

### repair_numbered_tracks.py

Undoes one mistake of sanitizer versions before 2026-12-13: a file named `26 - Out Of Time.flac` or `04 - Love Theme.mp3` was read as artist `26` or `04`, its artist tag overwritten with the number and the file moved to `<playlist>/26/<album>/`. This script walks the music folder for files sitting in such numbered folders, finds their real artist, retags them (with the MusicBrainz ids when the recording is known) and moves them to `<playlist>/<Artist>/<Album>/<Artist> - <Title>.ext`, where the sanitizer puts files. The artist comes from the sound first, when AcoustID is set up and the fingerprint matches with a score of 0.9 or better and has the file's title; otherwise from the file's own tags when a real one is left there; otherwise from Plex, either the entry Plex still holds for the file's old path or another copy of the same song in the same playlist folder, on the same album when the album is known; otherwise from MusicBrainz, as the one artist credited for that title on the release the album folder names. A file whose artist cannot be found this way is listed and left alone, so you can tag it by hand.

A file that is another copy of a track Plex already has in that playlist, or whose repaired path already exists on disk because the app downloaded the track again while the numbered file was misfiled, is reported as a duplicate. With `--delete-duplicates` it is deleted instead of moved.

Run it where the music files are, the same way as `sanitize_tracks.py`: `--root` defaults to `MUSIC_PATH`. `PLEX_URL` and `PLEX_TOKEN` are optional but find far more; `--plex-root` is the music folder as Plex sees it (default `PLEX_MUSIC_PATH` or `/music`).

```bash
python3 repair_numbered_tracks.py                               # dry run, lists every file and what would happen to it
python3 repair_numbered_tracks.py --apply
python3 repair_numbered_tracks.py --apply --delete-duplicates   # duplicates of files you already have are deleted
```

Rerun `sanitize_tracks.py` afterwards, then scan the library in Plex and empty its trash.

### set_track_id.py

Tags one file as a MusicBrainz recording you chose yourself, for the files nothing else could place and for the ones a sanitizer run reports under "Files to check by hand". Find the recording on musicbrainz.org and pass its URL or id. A MusicBrainz placeholder ("Various Artists" by MYTK) is refused. The file's previous identity goes into its `ptm_previous` tag and the change into `.ptm_changes.jsonl`; without a recording the script also shows the names the file had before. The file gets MusicBrainz's artist, title, recording, artist and release-group ids, its fingerprint, and is moved to `<playlist>/<Artist>/<Album>/<Artist> - <Title>.ext` under `--root` (`MUSIC_PATH`) exactly as `sanitize_tracks.py` would file it. The album is the file's current one when MusicBrainz lists it, else you are asked (or pass `--album`). Without a recording it only shows the file's tags and what AcoustID makes of its sound, including matches below the trusted score.

```bash
python3 set_track_id.py "/music/Acid.Techno.Selected/B1/Filling/B1 - Gonch.mp3"                                       # show
python3 set_track_id.py "/music/Acid.Techno.Selected/B1/Filling/B1 - Gonch.mp3" https://musicbrainz.org/recording/<id>  # dry run
python3 set_track_id.py "..." <id> --apply
python3 set_track_id.py "..." <id> --apply --submit     # also link the fingerprint to the recording on AcoustID
```

`--submit` needs `ACOUSTID_USER_KEY`, the key shown on your acoustid.org account page. Once AcoustID has processed the submission the same audio is recognised everywhere, so a track you matched by hand once is never asked about again. Plex's own "Edit" dialog is not an alternative: Plex stores those edits in its database and never writes tags to the file, so neither the app nor these scripts see them.

## sync_playlists_to_lb.py

Makes your ListenBrainz playlists match your Plex playlists. The app's cycle treats ListenBrainz as the source of truth and only ever adds to it; this script is the rectifier for the other direction, with Plex as the source of truth. A Plex playlist with no ListenBrainz counterpart is created and pushed. One that exists gets the tracks it lacks added and the tracks that are not in Plex removed. Smart playlists are included, `Discover Weekly` and `Release Radar` are never touched.

A Plex track is looked up by its own artist (on a compilation Plex's album artist is "Various Artists"). Each recording goes on a ListenBrainz playlist once, and a recording id that different songs of one playlist resolve to is a wrong match: it is pushed for none of them and the log names the songs. Files named after a MusicBrainz placeholder are never pushed.

Only the live Plex server is read; the `plex_playlists.json` export the app can also use is ignored unless `PLEX_PLAYLISTS_JSON` points at it, since a stale export would put tracks back that you have since removed. Tracks are compared by MusicBrainz recording id. With `MUSIC_PATH` set the id is read from each file's `musicbrainz_trackid` tag, the one the app writes on download and `sanitize_tracks.py` writes to older files, so the comparison is exact. Set `PLEX_MUSIC_PATH` when Plex sees the music under a different path than this machine. A file without an id falls back to a MusicBrainz lookup by name that only accepts an exact title and artist match. The log says how many tracks came from tags and how many from lookups. When MusicBrainz is slow (it answers "busy" for minutes at a time), `--no-lookups` skips those lookups: only the ids in the files count, and a track without one is handled as when MusicBrainz is down, so it is not added and its ListenBrainz entry is kept by name. A later run without the option, after `sanitize_tracks.py` has given the files their ids, adds them.

```bash
python3 sync_playlists_to_lb.py --dry-run        # show what would be added and removed
python3 sync_playlists_to_lb.py                  # do it
python3 sync_playlists_to_lb.py --no-remove      # add only, like the app
python3 sync_playlists_to_lb.py --playlist Metal # one playlist (repeatable)
python3 sync_playlists_to_lb.py --keep-live       # replace live recordings on ListenBrainz but keep the files
python3 sync_playlists_to_lb.py --no-lookups      # only the ids in the files, no MusicBrainz name lookups
```

Live recordings are repaired on the way. A Plex track whose title or file name says it is a concert recording (`Orion (Turin, Italy - February 10, 2018)`, `One - Live at Wembley 1992`) is not pushed as it is. The script asks MusicBrainz afresh for the studio recording of that song, ignoring the cache (an old lookup may have stored the concert recording's id, which is replaced), picks only a recording that is not on a live release, and puts that on ListenBrainz. Once it is there the live file is deleted through Plex, the way the app's 1-star cleanup does it, so Plex forgets it at once and the app downloads the studio track on its next cycle. If Plex refuses, the file is deleted from disk when it is reachable and a Plex scan is requested. When MusicBrainz has no studio recording of the song, or cannot be reached, the track is left exactly as it is, on disk and on ListenBrainz. A song that is merely called `Live Wire` or `Live and Let Die` is not a live recording and is synced normally. `--keep-live` does everything but the delete; `--dry-run` shows which files would go.

Lookups by name also avoid concert recordings for cleanly titled tracks: the search excludes live releases and prefers the plain album version over demos and edits. Ids that an older version cached in `MB_CACHE_FILE` were not chosen that way. To redo them, delete the cache file once before running the script where the files are; tracks whose files carry an id need no lookup, the rest cost one MusicBrainz request each.

Run `--dry-run` first; it changes nothing on ListenBrainz and tags no file. A track you removed from ListenBrainz by hand but still have in the Plex playlist comes back, because Plex is the source of truth here. The first log lines say how many tracks had an id in their file tags and how many were read from disk or through Plex. Tracks without an id are files the sanitizer has not tagged yet.

A playlist Plex itself cannot list (it answers with an error, for example a smart playlist it can no longer evaluate) is skipped with a warning that names it; repair or delete it in Plex.

Two safeguards for libraries that are not sanitized yet. A Plex track that cannot be identified, typically because a YouTube uploader is stored as its artist (`HRco045 - Joey Risdon - The Show Never Ends`), is never added, and a ListenBrainz entry whose words all appear in such a track is kept rather than removed. The summary counts these tracks; run `sanitize_tracks.py` on them and sync again.

It runs from any machine that reaches the Plex server. With the music available locally (`MUSIC_PATH`, and `PLEX_MUSIC_PATH` for the path Plex sees) the ids are read from the files directly. Otherwise they are read through Plex: the script downloads the first 64 KB of each file from the server, where FLAC tags live, and remembers the answer in `PLEX_TAG_CACHE` (default `~/.cache/plex-track-manager/plex_tags.json`), so a library of a few thousand tracks takes a few minutes the first time and seconds after that. Plex serves an MP3 without its ID3 tag, so through Plex an MP3's id cannot be read: it counts as unread, not as a file without an id. Deleting live files goes through Plex as well. A playlist with a file that could not be read gets nothing removed, since that file's ListenBrainz entry could go by mistake; adding goes ahead, the other playlists are still rectified, and the last line of the run counts the playlists that were held back. A playlist named in `LB_EXCLUDE_PLAYLISTS` is not read at all, so an audiobook playlist outside the music folder holds nothing back. Run it where the music is mounted to read every file. Without that every track needs one or two MusicBrainz requests at one per second: a few thousand tracks take hours the first time. Point `MB_CACHE_FILE` at the app's cache file so those lookups are shared with the app.

### dedupe_lb_playlists.py

Removes duplicate tracks from your ListenBrainz playlists. It logs in with `LISTENBRAINZ_TOKEN`, saves every playlist you own to a temp folder (one JSON file each, printed at the start and the end, so you keep a copy of what was there), and in each playlist deletes every track whose MusicBrainz recording id already came earlier in it. The first copy stays in place. Tracks in different playlists are never compared. With `--placeholders` it also deletes entries that are MusicBrainz placeholders, never a real song: recordings titled or credited "Various Artists" or "[unknown]", pushed by old name lookups of compilation tracks.

```bash
python3 dedupe_lb_playlists.py --dry-run          # show what would be removed
python3 dedupe_lb_playlists.py                    # remove the duplicates
python3 dedupe_lb_playlists.py --placeholders     # and the placeholder entries
python3 dedupe_lb_playlists.py --playlist Metal   # one playlist (exact name, repeatable)
```

### export_plex_playlists.py

Writes every Plex audio playlist to `src/plex_playlists.json`, the optional file the app reads through `PLEX_PLAYLISTS_JSON`. Useful as a backup or to feed playlists from a Plex server the container cannot reach.

```bash
python3 export_plex_playlists.py                      # writes src/plex_playlists.json
python3 export_plex_playlists.py /some/other/path.json
```
