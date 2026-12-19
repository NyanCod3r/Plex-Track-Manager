#!/usr/bin/env python3
"""
Undo one sanitizer mistake on files named "<track number> - <title>".

sanitize_tracks.py versions before 2026-12-13 read "26 - Out Of Time.flac" as
artist "26": the artist tag was overwritten with the number and the file moved
to <playlist>/26/<album>/. This script finds every audio file that sits in such
a numbered folder, works out its real artist, retags it (with the MusicBrainz
ids when the recording is known) and moves it to
<playlist>/<Artist>/<Album>/<Artist> - <Title>.ext, where the sanitizer puts
files. The artist comes from, in this order:

  0. the sound: an AcoustID fingerprint match (ACOUSTID_KEY and fpcalc set
     up, see acoustid_client.py) names the recording outright;
  1. a real artist still present in the file's tags;
  2. Plex: the entry Plex still holds for the file's old path (same file name
     in the same playlist folder, file gone), or another copy of the song in
     that playlist folder, on the same album when the album is known. The file
     is then a duplicate of that copy: it is reported as such, and deleted
     instead of moved with --delete-duplicates;
  3. MusicBrainz: the recording with this title on the release the album
     folder names.

A file whose artist cannot be determined is listed and left alone. Run it
where the music files are. PLEX_URL and PLEX_TOKEN are optional but find far
more:

  python3 repair_numbered_tracks.py                      # dry run, lists what it would do
  python3 repair_numbered_tracks.py --apply
  python3 repair_numbered_tracks.py --apply --delete-duplicates

--root defaults to $MUSIC_PATH, --plex-root to $PLEX_MUSIC_PATH or /music (the
music folder as Plex sees it).
"""
import argparse
import collections
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sanitize_tracks as san  # noqa: E402


def plex_tracks(url, token):
    """Every track Plex knows: its file as Plex sees it, artist, album, title."""
    headers = {"X-Plex-Token": token, "Accept": "application/json"}
    sections = requests.get(f"{url}/library/sections", headers=headers, timeout=60).json()
    for sec in sections.get("MediaContainer", {}).get("Directory", []):
        if sec.get("type") != "artist":
            continue
        data = requests.get(f"{url}/library/sections/{sec['key']}/all", params={"type": 10},
                            headers=headers, timeout=900).json()
        for t in data.get("MediaContainer", {}).get("Metadata", []):
            for media in t.get("Media", []):
                for part in media.get("Part", []):
                    if part.get("file"):
                        # the album artist, unless the album is a compilation: then the track's own
                        album_artist, track_artist = t.get("grandparentTitle") or "", t.get("originalTitle") or ""
                        various = san._folder_key(album_artist) in ("", "variousartists", "various")
                        yield {"file": part["file"], "title": t.get("title") or "", "album": t.get("parentTitle") or "",
                               "artist": track_artist if track_artist and various else album_artist or track_artist}


def local_path(plex_file, plex_root, root):
    plex_root = plex_root.rstrip("/")
    if plex_file.startswith(plex_root + "/"):
        return os.path.join(root, plex_file[len(plex_root) + 1:])
    return ""


def title_of(stem):
    """'26 - Out Of Time' -> 'Out Of Time'; any other stem is returned whole."""
    if " - " in stem:
        number, rest = stem.split(" - ", 1)
        if san.is_track_number(number.strip()):
            return rest.strip()
    return stem.strip()


def numbered_files(root):
    """
    Audio files the sanitizer filed under a track number, with the playlist
    folder they belong to and the album folder they sit in:
      <root>/<playlist>/<NN>/[<album>/]file   root is the music folder
      <root>/<NN>/[<album>/]file              root is one playlist folder
    Yields (path, playlist_base, album_folder).
    """
    for dirpath, _, files in sorted(os.walk(root)):
        rel = os.path.relpath(dirpath, root)
        parts = [] if rel == "." else rel.split(os.sep)
        if parts and san.is_track_number(parts[0]):
            base, inner = root, parts[1:]
        elif len(parts) >= 2 and san.is_track_number(parts[1]):
            base, inner = os.path.join(root, parts[0]), parts[2:]
        else:
            continue
        for name in sorted(files):
            if name.lower().endswith(san.AUDIO_EXTS):
                yield os.path.join(dirpath, name), base, (inner[-1] if inner else "")


class PlexIndex:
    """Plex's tracks by title, so a misfiled file can borrow the artist of the
    entry Plex kept for its old path, or of another copy of the same song."""

    def __init__(self, tracks, plex_root, root):
        self.by_title = collections.defaultdict(list)
        self.by_name = collections.defaultdict(list)
        for t in tracks:
            if not t["artist"] or san.is_track_number(t["artist"]):
                continue
            t = dict(t, local=local_path(t["file"], plex_root, root))
            if t["local"]:
                self.by_name[os.path.basename(t["file"])].append(t)
            if san._folder_key(t["title"]):
                self.by_title[san._folder_key(t["title"])].append(t)

    @staticmethod
    def _one_artist(recs):
        artists = {san._artist_key(t["artist"]): t for t in recs}
        return next(iter(artists.values())) if len(artists) == 1 else None

    def lookup(self, title, base, album_hint, this_file):
        """(artist, album, existing copy or None, how) or None when Plex does not settle it."""
        this_file, base = os.path.abspath(this_file), os.path.abspath(base) + os.sep

        def in_playlist(t):
            return bool(t["local"]) and os.path.abspath(t["local"]).startswith(base)

        # The entry Plex kept for the file's old path: same name, same playlist, file gone.
        ghosts = [t for t in self.by_name.get(os.path.basename(this_file), [])
                  if in_playlist(t) and not os.path.exists(t["local"])]
        pick = self._one_artist(ghosts)
        if pick:
            return pick["artist"], pick["album"], None, "Plex, the entry for the file's old path"

        # Another copy of the song in this playlist, on the same album when one is known.
        copies = [t for t in self.by_title.get(san._folder_key(title), [])
                  if in_playlist(t) and os.path.abspath(t["local"]) != this_file and os.path.exists(t["local"])]
        a_key = san._folder_key(san._bare_album(album_hint)) if album_hint else ""
        on_album = [t for t in copies if a_key and san._folder_key(san._bare_album(t["album"])) == a_key]
        pick = self._one_artist(on_album or copies)
        if pick:
            return copy_artist(pick), pick["album"], pick["local"], "Plex, another copy of the song"

        # No copy of this very recording, but the same album in this playlist has a
        # version of the song ("Japan (instrumental)" for "Japan"): same artist, no duplicate.
        if a_key:
            base_key = san._folder_key(san._bare_album(title))
            versions = [t for ts in self.by_title.values() for t in ts
                        if in_playlist(t) and os.path.exists(t["local"]) and os.path.abspath(t["local"]) != this_file
                        and san._folder_key(san._bare_album(t["title"])) == base_key
                        and san._folder_key(san._bare_album(t["album"])) == a_key]
            pick = self._one_artist(versions)
            if pick:
                return copy_artist(pick), pick["album"], None, "Plex, another version of the song on this album"
        return None


def copy_artist(t):
    """The artist of a copy Plex knows. A file the sanitizer laid out as
    <Artist>/<Album>/<Artist> - <Title> says its artist twice; that beats Plex's
    own idea (a label or a band member Plex matched the album to)."""
    stem = os.path.splitext(os.path.basename(t["local"]))[0]
    folder = os.path.basename(os.path.dirname(os.path.dirname(t["local"])))
    if " - " in stem:
        first = stem.split(" - ", 1)[0].strip()
        if first and not san.is_track_number(first) and san._folder_key(first) == san._folder_key(folder):
            return first
    return t["artist"]


def mb_artist(title, album):
    """The one artist MusicBrainz credits for this title on this release, else None."""
    if not album or san.normalize_album(album) == "Single":
        return None
    bare = san._bare_album(album)
    recs = san._search_recordings(f'recording:"{title}" AND release:"{bare}"', limit=25)
    if not recs:
        return None
    t_key, a_key = san._folder_key(title), san._folder_key(bare)
    artists = {}
    for rec in recs:
        if san._folder_key(rec.get("title") or "") != t_key:
            continue
        if not any(san._release_group_key(rel) == a_key or san._folder_key(rel.get("title") or "") == a_key
                   for rel in rec.get("releases") or []):
            continue
        name = san._first_artist_name(rec)
        if name:
            artists.setdefault(san._artist_key(name), name)
    return next(iter(artists.values())) if len(artists) == 1 else None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Repair tracks the sanitizer filed under their track number.")
    parser.add_argument("--root", default=os.environ.get("MUSIC_PATH"), help="Music root folder here (default: $MUSIC_PATH).")
    parser.add_argument("--plex-root", default=os.environ.get("PLEX_MUSIC_PATH") or "/music", help="Music root as Plex sees it.")
    parser.add_argument("--apply", action="store_true", help="Apply (default is a dry run).")
    parser.add_argument("--delete-duplicates", action="store_true",
                        help="Delete a file that is another copy of a track Plex has in the same playlist, instead of moving it.")
    args = parser.parse_args(argv)
    if not args.root or not os.path.isdir(args.root):
        parser.error("--root must be the music folder on this machine")
    root = os.path.abspath(args.root)

    url, token = os.environ.get("PLEX_URL", "").rstrip("/"), os.environ.get("PLEX_TOKEN", "")
    plex = None
    if url and token:
        try:
            plex = PlexIndex(plex_tracks(url, token), args.plex_root, root)
            print(f"Plex: {sum(len(v) for v in plex.by_title.values())} tracks indexed")
        except Exception as exc:  # noqa: BLE001
            print(f"Plex could not be read ({exc}); going on with tags and MusicBrainz only")
    else:
        print("PLEX_URL/PLEX_TOKEN not set; going on with tags and MusicBrainz only")

    found = repaired = unknown = duplicates = 0
    for path, base, album_folder in numbered_files(root):
        found += 1
        rel = os.path.relpath(path, root)
        tags = san.read_tags(path) or {}
        first = lambda k: (tags.get(k) or [""])[0]  # noqa: E731
        stem, ext = os.path.splitext(os.path.basename(path))
        title = first("title") or title_of(stem)
        album = first("album") or album_folder
        copy = None

        fp = san.fingerprint_metadata(path, "", title)
        if fp and fp.get("error"):
            print(f"\n  {rel}\n    -> skipped, {fp['error']}; rerun later")
            unknown += 1
            continue
        artist = next((a for a in (first("artist"), first("albumartist")) if a and not san.is_track_number(a)), "")
        how = "the file's own tags" if artist else ""
        if not artist and plex:
            hit = plex.lookup(title, base, album, path)
            if hit:
                artist, album, copy, how = hit[0], hit[1] or album, hit[2], hit[3]
        if not artist:
            artist = mb_artist(title, album) or ""
            how = "MusicBrainz, this title on this album" if artist else ""
        # The sound only confirms (sanitize_tracks.fingerprint_trusted): a match by the artist found
        # above and of this song; with no artist found, only a match of this song on the album the
        # file is filed under. Anything else is a wrong AcoustID link or another song: not used.
        canon = fp["canon"] if fp else None
        ignored = ""
        if canon:
            if artist:
                trusted = san.fingerprint_trusted(fp, [(artist, title)])
            else:
                trusted = san.acoustid is not None and san.acoustid.same_title(title, canon["title"]) \
                    and bool(canon.get("options")) and bool(san.canonical_album(album, canon["options"]))
            if trusted:
                artist, title, how = canon["artist"], canon["title"], f"AcoustID fingerprint, score {fp['score']:.2f}"
            else:
                ignored = f"    AcoustID says '{canon['artist']} - {canon['title']}': not confirmed by the name, not used"
                canon, fp = None, dict(fp, acoustid_id="", canon=None)
        print(f"\n  {rel}")
        if ignored:
            print(ignored)
        if not artist:
            unknown += 1
            print("    ? artist unknown: no other copy in Plex, and MusicBrainz has no "
                  f"'{title}' on '{album or '(no album)'}'. Left alone; tag the artist by hand.")
            continue

        mb_ids = san.fingerprint_tags(fp)
        if not canon:
            canon = san.canonical_metadata(artist, title, album)
        if canon and not canon.get("error"):
            artist, title = canon["artist"], canon["title"]
            opt = san.canonical_album(album, canon["options"])
            if opt:
                album = opt["album"]
            mb_ids.update({"musicbrainz_trackid": canon["mbid"], "musicbrainz_artistid": canon["artist_id"],
                           "musicbrainz_releasegroupid": opt["rg_id"] if opt else ""})
        target = san.build_new_path(base, "artist_album", artist, title, album, ext)
        if not copy and os.path.exists(target) and os.path.abspath(target) != os.path.abspath(path):
            copy = target  # the app already downloaded this track again while the numbered file was misfiled
        print(f"    artist: {artist}  (from {how})")
        print(f"    -> {os.path.relpath(target, root)}" + ("" if mb_ids.get("musicbrainz_trackid") else "  (no MusicBrainz id found)"))
        if copy:
            duplicates += 1
            if args.delete_duplicates:
                print(f"    duplicate of {os.path.relpath(copy, root)}: {'deleted' if args.apply else 'would be deleted'}")
                if args.apply:
                    os.remove(path)
                    san.log_change(root, path, "", tags, artist, title, album, mb_ids.get("musicbrainz_trackid", ""),
                                   f"repair_numbered_tracks.py: deleted, duplicate of {copy}")
                    san.remove_empty_parents(os.path.dirname(path), base)
                repaired += 1
                continue
            print(f"    duplicate of {os.path.relpath(copy, root)} (--delete-duplicates deletes this copy instead of moving it)")
        if args.apply:
            if not san.write_tags(path, artist, title, album, mb_ids):
                print("    tag write failed, not moved")
                unknown += 1
                continue
            try:
                moved = san.move_file(path, target, base=base)
            except FileExistsError:
                moved = path
                print(f"    tagged, not moved: {os.path.relpath(target, root)} already exists")
            san.log_change(root, path, moved, tags, artist, title, album, mb_ids.get("musicbrainz_trackid", ""),
                           f"repair_numbered_tracks.py (artist from {how})")
        repaired += 1

    verb = "repaired" if args.apply else "would repair"
    dup_note = f", {duplicates} of them {'deleted as' if args.delete_duplicates else 'are'} duplicates of files you already have"
    print(f"\n{found} files in numbered folders; {verb} {repaired}{dup_note if duplicates else ''}; left alone {unknown}.")
    if not args.apply and repaired:
        print("Dry run: add --apply to do it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
