#!/usr/bin/env python3
"""
Tag one file as a given MusicBrainz recording, by hand.

For a file that the fingerprint and the name lookups could not place, or
placed wrongly: find the recording on musicbrainz.org and pass its id or URL.

  python3 set_track_id.py "<file>"                                   # show tags, fingerprint and AcoustID's opinion
  python3 set_track_id.py "<file>" https://musicbrainz.org/recording/<id>   # dry run: what would be written
  python3 set_track_id.py "<file>" <id> --apply
  python3 set_track_id.py "<file>" <id> --apply --album "Filling"    # choose the album yourself
  python3 set_track_id.py "<file>" <id> --apply --submit             # also teach AcoustID this fingerprint

The file gets MusicBrainz's artist, title and ids, its fingerprint, and is
moved to <playlist>/<Artist>/<Album>/<Artist> - <Title>.ext under --root
($MUSIC_PATH) exactly as sanitize_tracks.py would place it. A file outside
--root is retagged and renamed where it is.

--submit sends the fingerprint and the id to AcoustID (needs ACOUSTID_USER_KEY,
the key shown on your acoustid.org account page), so the same audio is
recognised everywhere from then on. Editing a track in Plex's web UI does none
of this: Plex keeps its edits in its own database and never writes to the file.
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sanitize_tracks as san  # noqa: E402

try:
    import acoustid_client as acoustid  # noqa: E402
except ImportError:
    acoustid = None

_MBID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def parse_mbid(text):
    """The recording id in a bare id or a musicbrainz.org URL, or ''."""
    m = _MBID_RE.search(text or "")
    return m.group(0).lower() if m else ""


def show(path, tags):
    def first(key):
        return (tags.get(key) or [""])[0]
    print(f"  {path}")
    for key in ("artist", "title", "album", "musicbrainz_trackid", "acoustid_id"):
        print(f"    {key:20} {first(key) or '(none)'}")
    for previous in tags.get(san.PREVIOUS_TAG) or []:
        print(f"    {'was':20} {previous}")
    print(f"    {'fingerprint':20} {'stored' if first(acoustid.FINGERPRINT_TAG if acoustid else 'acoustid_fingerprint') else '(none)'}")
    if acoustid is not None and acoustid.enabled():
        ident = acoustid.identify(path, first("artist"), first("title"), min_score=0.0)
        if ident is None:
            print("    AcoustID: could not fingerprint the file")
        elif ident["error"]:
            print(f"    AcoustID: {ident['error']}")
        elif ident["match"]:
            m = ident["match"]
            trust = "trusted" if m["score"] >= acoustid.MIN_SCORE else f"below {acoustid.MIN_SCORE:.2f}, not trusted"
            print(f"    AcoustID: {m['artist']} - {m['title']}  recording {m['mbid']}  (score {m['score']:.2f}, {trust})")
        else:
            print("    AcoustID: no recording linked to this sound yet (--submit teaches it one)")
    else:
        print("    AcoustID: off (set ACOUSTID_KEY and install fpcalc)")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Tag one file as a given MusicBrainz recording.")
    parser.add_argument("file")
    parser.add_argument("recording", nargs="?", default="", help="MusicBrainz recording id or URL")
    parser.add_argument("--root", default=os.environ.get("MUSIC_PATH"), help="Music root (default: $MUSIC_PATH)")
    parser.add_argument("--album", default="", help="Album to file the track under (default: its current album, else MusicBrainz's)")
    parser.add_argument("--apply", action="store_true", help="Write tags and move the file (default is a dry run)")
    parser.add_argument("--submit", action="store_true", help="Also link the fingerprint to the recording on AcoustID (ACOUSTID_USER_KEY)")
    args = parser.parse_args(argv)

    path = os.path.abspath(args.file)
    if not os.path.isfile(path):
        parser.error(f"no such file: {path}")
    tags = san.read_tags(path)
    if tags is None:
        parser.error("the file cannot be read as audio")
    if not args.recording:
        show(path, tags)
        return 0
    mbid = parse_mbid(args.recording)
    if not mbid:
        parser.error("pass a MusicBrainz recording id or a musicbrainz.org/recording/... URL")

    canon = san.canonical_from_recording(mbid)
    if canon and canon.get("error"):
        print(f"MusicBrainz could not be reached ({canon['error']}); try again later")
        return 1
    if canon and canon.get("placeholder"):
        print(f"MusicBrainz recording {mbid} is a placeholder ('{canon['name']}'), not a song: pick the real recording")
        return 1
    if not canon or not canon.get("artist") or not canon.get("title"):
        print(f"MusicBrainz has no recording {mbid}")
        return 1
    artist, title, options = canon["artist"], canon["title"], canon["options"]
    mb_ids = {"musicbrainz_trackid": canon["mbid"], "musicbrainz_artistid": canon["artist_id"]}

    root = os.path.abspath(args.root) if args.root else ""
    inside = bool(root) and path.startswith(root + os.sep)
    # Whether root is one playlist folder or the music folder is read from all its files,
    # so a file lying loose in a playlist, or in a folder that is not its artist, stays in that playlist.
    base, folder_album = (san.locate(root, path, (artist, (tags.get("artist") or [""])[0]),
                                     playlist_root=san.root_is_playlist(root))
                          if inside else (os.path.dirname(path), ""))
    current_album = args.album or (tags.get("album") or [""])[0] or folder_album
    album, album_type = san.choose_album(options, san.normalize_album(current_album) if current_album else "", artist, title)
    chosen = san.canonical_album(album, options) if options else None
    if chosen:
        album, album_type = chosen["album"], "verified"
        mb_ids["musicbrainz_releasegroupid"] = chosen.get("rg_id", "")
    album = san.normalize_album(album)

    fp = None
    if acoustid is not None and acoustid.fpcalc_path():
        fp = acoustid.fingerprint(path)
        if fp:
            mb_ids[acoustid.FINGERPRINT_TAG] = fp[1]
    ext = os.path.splitext(path)[1].lower()
    target = san.build_new_path(base, "artist_album", artist, title, album, ext) if inside \
        else os.path.join(base, os.path.basename(san.build_new_path(base, "flat", artist, title, album, ext)))

    print(f"  {path}")
    print(f"  artist : {artist}\n  title  : {title}\n  album  : {album}  [{album_type}]\n  MBID   : {mbid}")
    print(f"  fingerprint: {'computed, will be stored' if fp else 'not available (fpcalc missing or file unreadable)'}")
    print(f"  -> {target}")
    if not inside:
        print("  (not under --root / MUSIC_PATH: retagged and renamed where it is, not filed under its artist)")
    if not args.apply:
        print("Dry run: add --apply to do it.")
        return 0

    if not san.write_tags(path, artist, title, album, mb_ids):
        print("tag write failed, file left where it is")
        return 1
    try:
        moved = san.move_file(path, target, base=base if inside else None)
    except FileExistsError:
        print(f"  tagged, but not moved: {target} already exists. Keep one of the two and delete the other.")
        moved = path
    else:
        print(f"  tagged and moved to {moved}")
    if inside or os.environ.get("SANITIZE_LOG"):
        san.log_change(root, path, moved, tags, artist, title, album, mbid, "set_track_id.py (chosen by hand)")
    if args.submit:
        user_key = os.environ.get("ACOUSTID_USER_KEY", "").strip()
        if not fp or acoustid is None or not acoustid.api_key():
            print("  not submitted: AcoustID needs ACOUSTID_KEY and a fingerprint")
        elif not user_key:
            print("  not submitted: set ACOUSTID_USER_KEY (your key on acoustid.org)")
        elif acoustid.submit(fp[0], fp[1], mbid, user_key):
            print("  fingerprint submitted to AcoustID; it is matched after AcoustID has processed it")
        else:
            print("  AcoustID refused the submission (see the log line above)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
