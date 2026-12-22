# Changelog

## [0.17.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.16.0...v0.17.0) (2026-12-22)


### Features

* **scripts:** undo_downloads.py deletes the files the app downloaded in its last cycle ([587f32d](https://github.com/NyanCod3r/Plex-Track-Manager/commit/587f32d7c0f8e7423eb1fcbd57a917e0d04207ef))

## [0.16.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.15.5...v0.16.0) (2026-12-21)


### Features

* **scripts:** convert_audio.py also turns M4A into FLAC or MP3; files that cannot take an id are no longer fingerprinted; the re-sync dry run writes no tags ([a42cb28](https://github.com/NyanCod3r/Plex-Track-Manager/commit/a42cb281902e6003ab3a8600b0ecbf5c82602b0c))

## [0.15.5](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.15.4...v0.15.5) (2026-12-21)


### Bug Fixes

* **app:** remove the merge conflict markers from main.py ([45427c2](https://github.com/NyanCod3r/Plex-Track-Manager/commit/45427c2e1510ac9a8682fb7e92e106e8df204c4c))
* **listenbrainz:** ask again when an answer is not JSON, name failed steps in the recap, skip excluded playlists before reading them, add a WAV to FLAC converter ([e7ee27b](https://github.com/NyanCod3r/Plex-Track-Manager/commit/e7ee27b07f9b2ad4f3a327c4dc6f11964812af9e))
* **listenbrainz:** ask again when an answer is not JSON, name failed steps in the recap, skip excluded playlists before reading them, add a WAV to FLAC converter ([171a563](https://github.com/NyanCod3r/Plex-Track-Manager/commit/171a563b9c763b9e6865998a2b429652391b7d90))

## [0.15.4](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.15.3...v0.15.4) (2026-12-20)


### Bug Fixes

* **listenbrainz:** slow down while MusicBrainz is busy, and never trust MP3 ids read through Plex ([f3cc96b](https://github.com/NyanCod3r/Plex-Track-Manager/commit/f3cc96b1b99b90e9150cd7c4d9a33bcc16bcb0bd))

## [0.15.3](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.15.2...v0.15.3) (2026-12-20)


### Bug Fixes

* **app:** skip songs set aside in _quarantine or _review, add --no-lookups to the rectifier ([95f9b49](https://github.com/NyanCod3r/Plex-Track-Manager/commit/95f9b49d72b3a8ab12d350e014300eed7a75aabb))

## [0.15.2](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.15.1...v0.15.2) (2026-12-20)


### Bug Fixes

* **listenbrainz:** add the GitHub URL to the MusicBrainz User-Agent ([95b223d](https://github.com/NyanCod3r/Plex-Track-Manager/commit/95b223d20fca0d9c996d9e94437954bddaa4d155))

## [0.15.1](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.15.0...v0.15.1) (2026-12-20)


### Bug Fixes

* an MD5 match counts only with the same known length; the folder that holds _quarantine is the music folder ([a132535](https://github.com/NyanCod3r/Plex-Track-Manager/commit/a13253560b07f343b7a2c1415c9bf017251f19a7))

## [0.15.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.14.1...v0.15.0) (2026-12-20)


### Features

* dedupe_across_albums.py --review moves the other versions of a song to _review ([55adffc](https://github.com/NyanCod3r/Plex-Track-Manager/commit/55adffc4d9342da5d6d00250f7e6570bd12853e1))

## [0.14.1](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.14.0...v0.14.1) (2026-12-20)


### Bug Fixes

* **scritps:** Correction on deduplication logic ([3ffa032](https://github.com/NyanCod3r/Plex-Track-Manager/commit/3ffa0320115849102917b352d38e370897ed370e))

## [0.14.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.13.4...v0.14.0) (2026-12-19)


### Features

* dedupe_lb_playlists.py removes repeated songs from ListenBrainz playlists, and placeholder entries with --placeholders ([139d3c1](https://github.com/NyanCod3r/Plex-Track-Manager/commit/139d3c125fa60b679d42da03a61d9045895d03df))
* every rename is listed in .ptm_changes.jsonl in the music folder, and the file keeps its previous identity in a ptm_previous tag ([139d3c1](https://github.com/NyanCod3r/Plex-Track-Manager/commit/139d3c125fa60b679d42da03a61d9045895d03df))


### Bug Fixes

* a ListenBrainz add or delete is never re-sent once it may have arrived, so a retried delete cannot remove the next song ([139d3c1](https://github.com/NyanCod3r/Plex-Track-Manager/commit/139d3c125fa60b679d42da03a61d9045895d03df))
* a sound match only confirms a file's name, it never renames the file to another song ([139d3c1](https://github.com/NyanCod3r/Plex-Track-Manager/commit/139d3c125fa60b679d42da03a61d9045895d03df))
* MusicBrainz placeholders such as Various Artists and [unknown] are never taken for songs, pushed to ListenBrainz or downloaded ([139d3c1](https://github.com/NyanCod3r/Plex-Track-Manager/commit/139d3c125fa60b679d42da03a61d9045895d03df))
* the playlist sync and export_plex_playlists.py use each track's own artist, not the album's; the sync pushes each recording once and never pushes an id that several songs share ([139d3c1](https://github.com/NyanCod3r/Plex-Track-Manager/commit/139d3c125fa60b679d42da03a61d9045895d03df))

## [0.13.4](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.13.3...v0.13.4) (2026-12-16)


### Bug Fixes

* the image that is actually built installs fpcalc (chromaprint) ([0c5dfe7](https://github.com/NyanCod3r/Plex-Track-Manager/commit/0c5dfe7ee3392967f10f7972bcbdbdf56bd28d22))

## [0.13.3](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.13.2...v0.13.3) (2026-12-16)


### Bug Fixes

* a track added on ListenBrainz is downloaded, not removed; only stale entries pushed from Plex are removed ([38bc32a](https://github.com/NyanCod3r/Plex-Track-Manager/commit/38bc32a4df93b924ad9d18373245232a024ac5fd))
* folders and playlists are matched by their exact name again ([7d95cd6](https://github.com/NyanCod3r/Plex-Track-Manager/commit/7d95cd6845139662ef32e0c251d2735522a33f73))
* names in any script keep their identity; ListenBrainz mirrors Plex; existing files found in any album folder ([6d50dfe](https://github.com/NyanCod3r/Plex-Track-Manager/commit/6d50dfeae1ebc5739462c640bd8cc4155de5628e))
* the cycle is additive on ListenBrainz again, as documented; removals stay in the rectifier script ([1d95a78](https://github.com/NyanCod3r/Plex-Track-Manager/commit/1d95a789222765944d48b1cbff53d73b7b1e63ef))

## [0.13.2](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.13.1...v0.13.2) (2026-12-16)


### Bug Fixes

* junk words are stripped as whole words in brackets or at the end only; matchers spell symbols like file names ([6d5fdc9](https://github.com/NyanCod3r/Plex-Track-Manager/commit/6d5fdc9f97ac8d3f49e30eb67269caf01a831b01))

## [0.13.1](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.13.0...v0.13.1) (2026-12-16)


### Bug Fixes

* '&' matches 'and' when looking for a track on disk, in Plex and on YouTube ([80fd105](https://github.com/NyanCod3r/Plex-Track-Manager/commit/80fd1053d4c16834d41c48411ecd604f2962c357))
* a playlist renamed by case or punctuation keeps one folder and one ListenBrainz playlist ([cc2cc57](https://github.com/NyanCod3r/Plex-Track-Manager/commit/cc2cc57cee1d05d9dedb733e3a7fa0682e386a35))
* a word behind a bracket keeps its capital in file names ((Tories Are Scum), not (tories Are Scum)) ([fdafa3f](https://github.com/NyanCod3r/Plex-Track-Manager/commit/fdafa3f19636e2e15c97556ea014ae832e8aeeeb))
* scripts never create 'Title (1)' copies; the failure list says why each download failed ([a07f2c7](https://github.com/NyanCod3r/Plex-Track-Manager/commit/a07f2c72b5eff52fac8ace5c1cfd9f4b34942ac1))

## [0.13.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.12.2...v0.13.0) (2026-12-14)


### Features

* identify files by sound with AcoustID before trusting names; manual override with set_track_id.py ([f49bcff](https://github.com/NyanCod3r/Plex-Track-Manager/commit/f49bcffc68247817cdfe6424f9d80e3b727f2e75))


### Bug Fixes

* a track number is never an artist; artists match without a leading The; repair script ([6cd841d](https://github.com/NyanCod3r/Plex-Track-Manager/commit/6cd841d980f38eade85ffe579e705a01ef3942f0))
* repair numbered tracks from disk, not from Plex's memory; exact title beats the album hint ([a688d68](https://github.com/NyanCod3r/Plex-Track-Manager/commit/a688d68ed821f13947e0c7e6c57806205721da68))

## [0.12.2](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.12.1...v0.12.2) (2026-12-13)


### Bug Fixes

* a title ending in a filler qualifier is looked up as the plain song ([d135b16](https://github.com/NyanCod3r/Plex-Track-Manager/commit/d135b1672c509748a65f4ce1cde2ae99287f3d7e))
* a title with qualifiers MusicBrainz lacks matches the plain recording when the hit explains them ([c0ae55f](https://github.com/NyanCod3r/Plex-Track-Manager/commit/c0ae55f721a0f0425c0e6b54c7cb5da16f22d74a))

## [0.12.1](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.12.0...v0.12.1) (2026-12-13)


### Bug Fixes

* loved tracks use the id in the file; channel names as artists are resolved ([164511e](https://github.com/NyanCod3r/Plex-Track-Manager/commit/164511e35f7c0003e35534bfc67ba3f76e487f74))

## [0.12.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.11.0...v0.12.0) (2026-12-13)


### Features

* discovery skips live albums and live recordings ([08c42e7](https://github.com/NyanCod3r/Plex-Track-Manager/commit/08c42e76954f8fb9ffdc3fb8bf3ff2f678227f7b))
* playlist rectifier deletes live files through Plex and runs from any machine ([35e7970](https://github.com/NyanCod3r/Plex-Track-Manager/commit/35e7970a21c2f4659bb75b079d4bb61ae715b33a))
* playlist rectifier reads file ids through the Plex server ([5a34ca2](https://github.com/NyanCod3r/Plex-Track-Manager/commit/5a34ca2b0179e5d6e74a28af51fd4121ba8ab58a))


### Bug Fixes

* concert recordings are looked up once, and their studio track stays downloadable ([2210530](https://github.com/NyanCod3r/Plex-Track-Manager/commit/221053012c2d10420aae48f55299087be110d2ca))
* sanitizer tags every file lacking a MusicBrainz id; playlist sync never removes blind ([6505251](https://github.com/NyanCod3r/Plex-Track-Manager/commit/6505251959dbcfa1697cf6cfcaa5448d9face35d))

## [0.11.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.10.0...v0.11.0) (2026-12-13)


### Features

* live recordings resolved to the studio track, studio-first MusicBrainz ranking, sanitizer idempotency ([7ce9b76](https://github.com/NyanCod3r/Plex-Track-Manager/commit/7ce9b765dd3cdbf7b7643d893c9ae2d04ca5d4c9))

## [0.10.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.9.1...v0.10.0) (2026-12-12)


### Features

* MusicBrainz ids in files, id-first matching, 503 retry, live-recording filter, playlist rectifier ([49f8a1e](https://github.com/NyanCod3r/Plex-Track-Manager/commit/49f8a1e22f44d45c2b723df4cab00137f12d1e76))

## [0.9.1](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.9.0...v0.9.1) (2026-12-08)


### Bug Fixes

* trigger Plex scans after downloads, warn on unmounted paths, respect LB rate limits ([c700ada](https://github.com/NyanCod3r/Plex-Track-Manager/commit/c700ada45f61c6a419734c4dc6aa30862ec18f83))

## [0.9.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.8.0...v0.9.0) (2026-12-08)


### Features

* step-by-step logging and resumable loved-track sync ([6d081c9](https://github.com/NyanCod3r/Plex-Track-Manager/commit/6d081c95e31a181a5d1aec4f216d80cfaafb7219))

## [0.8.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.7.8...v0.8.0) (2026-12-08)


### Features

* use ListenBrainz for listening sync and recommendations, make Last.fm optional ([0491074](https://github.com/NyanCod3r/Plex-Track-Manager/commit/04910746f98bcb83f092e848b387205b541ba393))

## [0.7.8](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.7.7...v0.7.8) (2026-09-12)


### Bug Fixes

* **utils:** preserve playlist casing, skip quarantined tracks, tame MB retry backoff ([7ca2c7e](https://github.com/NyanCod3r/Plex-Track-Manager/commit/7ca2c7e4b10d95fab2546b4791be9e992c0b0fa4))

## [0.7.7](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.7.6...v0.7.7) (2026-09-12)


### Bug Fixes

* **perf:** filter loved tracks server-side and reduce MusicBrainz retry backoff ([0b22362](https://github.com/NyanCod3r/Plex-Track-Manager/commit/0b223620657b03884d5258f015699cf084009fd7))

## [0.7.6](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.7.5...v0.7.6) (2026-09-12)


### Bug Fixes

* **utils:** unify folder/filename naming with sanitize_tracks and fix banner escaping ([6246a4f](https://github.com/NyanCod3r/Plex-Track-Manager/commit/6246a4ff5e953343c39923854598571470e5a556))

## [0.7.5](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.7.4...v0.7.5) (2026-09-11)


### Bug Fixes

* **utils:** preserve playlist folder casing and unify naming with sanitize_tracks ([a4964d4](https://github.com/NyanCod3r/Plex-Track-Manager/commit/a4964d4cb1a83ba7ef509df115742dbc1848df3b))
* **utils:** preserve playlist folder casing and unify naming with sanitize_tracks ([13f79b5](https://github.com/NyanCod3r/Plex-Track-Manager/commit/13f79b51a281b938d3ffc076c665d978ba1823f3))

## [0.7.4](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.7.3...v0.7.4) (2026-09-10)


### Bug Fixes

* **utils:** normalize unicode punctuation and strip soundtrack disambiguation from track titles ([da01425](https://github.com/NyanCod3r/Plex-Track-Manager/commit/da01425ef094425028005fa3f373204195771097))

## [0.7.3](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.7.2...v0.7.3) (2026-09-10)


### Bug Fixes

* **utils:** make download duration tolerance configurable, default 300s ([e1021a7](https://github.com/NyanCod3r/Plex-Track-Manager/commit/e1021a7d70febe0d083a6c6a9bd87c107136d762))

## [0.7.2](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.7.1...v0.7.2) (2026-09-10)


### Bug Fixes

* **utils:** strip disc-track number prefixes from artist names safely ([5c6fe7d](https://github.com/NyanCod3r/Plex-Track-Manager/commit/5c6fe7d07753b70a6d128bbbcb01a9376cc81e44))

## [0.7.1](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.7.0...v0.7.1) (2026-09-10)


### Bug Fixes

* **utils:** strip disc-track number prefixes from artist names [patch] ([f21aea5](https://github.com/NyanCod3r/Plex-Track-Manager/commit/f21aea5ab85f63ac509bf112971ee0e0d7138a14))

## [0.7.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.6.5...v0.7.0) (2026-09-10)


### Features

* **tools:** Added new tool to clean metadata ([27a231f](https://github.com/NyanCod3r/Plex-Track-Manager/commit/27a231f321841b161c33ab5b5ab7369495d41c46))
* validate YouTube downloads and quarantine wrong videos ([f69416e](https://github.com/NyanCod3r/Plex-Track-Manager/commit/f69416edc0adac947776accf31595703240ad84a))

## [0.6.5](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.6.4...v0.6.5) (2026-05-03)


### Bug Fixes

* use MBID-primary check for LB missing tracks; skip text match for app-synced playlists[patch] ([f3dacd2](https://github.com/NyanCod3r/Plex-Track-Manager/commit/f3dacd21919e20a42ae6db86ea9c85e112a61068))

## [0.6.4](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.6.3...v0.6.4) (2026-05-03)


### Bug Fixes

* fetch LB playlist metadata when checking for tracks missing from Plex ([aebc749](https://github.com/NyanCod3r/Plex-Track-Manager/commit/aebc7494f5c87df2aa9c5f85898a503f4701dade))

## [0.6.3](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.6.2...v0.6.3) (2026-05-03)


### Bug Fixes

* log per-playlist result of LB missing-track check at INFO level ([e468eef](https://github.com/NyanCod3r/Plex-Track-Manager/commit/e468eef22baf8481f0e4df6623eaa18332f93201))

## [0.6.2](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.6.1...v0.6.2) (2026-05-03)


### Bug Fixes

* skip LB tracks with empty artist/title in missing-track check ([a8f6ef4](https://github.com/NyanCod3r/Plex-Track-Manager/commit/a8f6ef4a67f8e82802f954fa7d73c2ca488af2ad))

## [0.6.1](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.6.0...v0.6.1) (2026-05-03)


### Performance Improvements

* build Plex track set once per cycle for O(1) LB missing-track checks; fix: add 429 to LB retry list with Retry-After support; fix: rate-limit LB playlist fetches to avoid 429 ([8f1c4d2](https://github.com/NyanCod3r/Plex-Track-Manager/commit/8f1c4d222ff5bcf57cd5c6d759d31d7d38987f8d))

## [0.6.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.5.0...v0.6.0) (2026-05-03)


### Features

* write per-playlist unmatched JSON files to directory after each playlist ([3c50545](https://github.com/NyanCod3r/Plex-Track-Manager/commit/3c505451165dcea076fd2fc6a55ca297df3a69ab))

## [0.5.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.4.5...v0.5.0) (2026-05-03)


### Features

* implement UNMATCHED_TRACKS_JSON -- save tracks with no MBID to file ([925c34e](https://github.com/NyanCod3r/Plex-Track-Manager/commit/925c34e53fe986f52d11ec9642f379efae7e7beb))


### Bug Fixes

* use requests.Session with retry adapter to handle stale LB connections ([55c4d57](https://github.com/NyanCod3r/Plex-Track-Manager/commit/55c4d57ec5e30207c2d70c182a735a105dad3e08))

## [0.4.5](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.4.4...v0.4.5) (2026-05-02)


### Bug Fixes

* serialize MB cache tuple keys as strings; ci: upgrade Node.js 24 actions; fix Dockerfile ENV syntax ([1b59628](https://github.com/NyanCod3r/Plex-Track-Manager/commit/1b59628d9169392e716b265a01a4ef1ab04da705))

## [0.4.4](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.4.3...v0.4.4) (2026-05-02)


### Bug Fixes

* **listenbrainz:** deduplicate by MBID and persist MB lookup cache to disk ([45fc1c5](https://github.com/NyanCod3r/Plex-Track-Manager/commit/45fc1c586f5cb5103a817aac70ff05bab84c362e))

## [Unreleased]

### Bug Fixes

* **listenbrainz:** deduplicate playlist tracks by MusicBrainz MBID to prevent re-adding Spotify-imported tracks on every run

### Features

* **listenbrainz:** persist MusicBrainz MBID lookup cache to disk (`MB_CACHE_FILE`) for faster subsequent sync cycles

## [0.4.3](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.4.2...v0.4.3) (2026-05-02)


### Bug Fixes

* **listenbrainz:** remove duplicate function definitions overriding correct implementations ([433ad81](https://github.com/NyanCod3r/Plex-Track-Manager/commit/433ad8126ca697ed7d2b5b8940355b8779f4c86e))

## [0.4.2](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.4.1...v0.4.2) (2026-05-02)


### Bug Fixes

* **listenbrainz:** exclude Discover Weekly and Release Radar from LB playlist sync ([313756a](https://github.com/NyanCod3r/Plex-Track-Manager/commit/313756a856cfb22cc896d1f24d1c2f5b4f7a81aa))
* **listenbrainz:** log warning when LB token not set instead of silently skipping ([e56dc3e](https://github.com/NyanCod3r/Plex-Track-Manager/commit/e56dc3edf6f3e544a4941ffa04587090c8de6daa))

## [0.4.1](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.4.0...v0.4.1) (2026-05-02)


### Bug Fixes

* **dockerfile:** add missing SYNC_STATE_FILE env var to src/Dockerfile[patch] ([749d489](https://github.com/NyanCod3r/Plex-Track-Manager/commit/749d4898db7c4651da1474428dcd26e292dfea53))

## [0.4.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.3.6...v0.4.0) (2026-05-02)


### Features

* **listenbrainz:** integrate ListenBrainz playlist sync into Plex-Track-Manager ([10b2901](https://github.com/NyanCod3r/Plex-Track-Manager/commit/10b2901c08695b1130d7848b361203a7bd19a634))

## [0.3.6](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.3.5...v0.3.6) (2026-04-14)


### Bug Fixes

* **config:** remove hardcoded SYNC_STATE_FILE from Dockerfile, default in Python ([fb0833f](https://github.com/NyanCod3r/Plex-Track-Manager/commit/fb0833fe1b1de6b3a353686e277d228e00306bcd))

## [0.3.5](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.3.4...v0.3.5) (2026-04-14)


### Bug Fixes

* **state:** make sync state file path configurable and persist in /data for Docker ([ae15cc5](https://github.com/NyanCod3r/Plex-Track-Manager/commit/ae15cc5fdaa537ace8a501d0afe31dc46dd0b6ce))

## [0.3.4](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.3.3...v0.3.4) (2026-03-29)


### Bug Fixes

* **scrobble:** query history per music section instead of server-wide to fix 0 scrobbles ([2cf2132](https://github.com/NyanCod3r/Plex-Track-Manager/commit/2cf2132830e57fef2ec35aea6d6cabb046bbd4d3))

## [0.3.3](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.3.2...v0.3.3) (2026-03-29)


### Bug Fixes

* **scrobble:** default SYNC_FULL_HISTORY to true and reset scrobble timestamp ([a7d9866](https://github.com/NyanCod3r/Plex-Track-Manager/commit/a7d9866cd84b6788ea183eaa5b908d2230bf2469))
* **version:** revert manual manifest edit, let release-please manage it automatically ([e5177f8](https://github.com/NyanCod3r/Plex-Track-Manager/commit/e5177f8c2bf38203d948ac2dbb96bd484b879127))
* **version:** sync VERSION in main.py to 0.3.2 matching release-please manifest ([96ba5a9](https://github.com/NyanCod3r/Plex-Track-Manager/commit/96ba5a9ae1ebd321e102901da610531f15a1b0df))

## [0.3.2](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.3.1...v0.3.2) (2026-03-17)


### Bug Fixes

* **logging:** add stage-level INFO summaries for sync, cleanup, and empty playlists ([c9a2f97](https://github.com/NyanCod3r/Plex-Track-Manager/commit/c9a2f97e5ebd86483ffbe271e2f6158dc6cd17c6))

## [0.3.1](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.3.0...v0.3.1) (2026-03-17)


### Bug Fixes

* **logging:** silence pylast internal logger and add descriptive context to debug messages ([296f72a](https://github.com/NyanCod3r/Plex-Track-Manager/commit/296f72ac73a814a70f1ab308bc414e3408f75f50))
* **version:** correct VERSION from 4.0.0 to 0.3.0 ([0f1a7b1](https://github.com/NyanCod3r/Plex-Track-Manager/commit/0f1a7b1360b8f36396691800a1e1835609dc924f))

## [0.2.0](https://github.com/NyanCod3r/Plex-Track-Manager/compare/v0.1.0...v0.2.0) (2026-03-03)


### Features

* **logging:** add emojis, context tags and ASCII banner to all log messages ([e8c508a](https://github.com/NyanCod3r/Plex-Track-Manager/commit/e8c508aa001e5533fb596c486b2ed8f3a78b255f))

## 0.1.0 (2026-03-02)


### Bug Fixes

* **env:** handle empty string env vars in Docker for int/float parsing ([31747aa](https://github.com/NyanCod3r/Plex-Track-Manager/commit/31747aa40f4bb9dfc676ed03460771d78b55c5c4))


### Documentation

* **init:** Initial commit ([57513d7](https://github.com/NyanCod3r/Plex-Track-Manager/commit/57513d756b9bafc9aa30ee091473f81c00236de8))
