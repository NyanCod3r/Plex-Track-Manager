from unittest.mock import patch, MagicMock, PropertyMock
import unittest
import os
import shutil
import tempfile
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


class TestGetLastfmNetwork(unittest.TestCase):

    @patch("lastfm_utils.pylast.LastFMNetwork")
    @patch("lastfm_utils.pylast.md5", return_value="hashed_pw")
    def test_returns_network_on_success(self, mock_md5, mock_lfm):
        mock_network = MagicMock()
        mock_lfm.return_value = mock_network

        from lastfm_utils import get_lastfm_network

        result = get_lastfm_network("key", "secret", "user", "pass")
        self.assertEqual(result, mock_network)
        mock_md5.assert_called_once_with("pass")
        mock_lfm.assert_called_once_with(
            api_key="key",
            api_secret="secret",
            username="user",
            password_hash="hashed_pw",
        )

    @patch("lastfm_utils.pylast.LastFMNetwork", side_effect=Exception("auth fail"))
    @patch("lastfm_utils.pylast.md5", return_value="hashed_pw")
    def test_returns_none_on_failure(self, mock_md5, mock_lfm):
        from lastfm_utils import get_lastfm_network

        result = get_lastfm_network("key", "secret", "user", "pass")
        self.assertIsNone(result)


class TestCheckLbMissingTracks(unittest.TestCase):

    @patch("main.time.sleep")
    @patch("main.ensure_local_files")
    @patch("main.get_lb_playlist_tracks")
    @patch("main.get_lb_playlists", return_value=[{"title": "Metal", "mbid": "pl-1"}])
    def test_missing_track_keeps_its_musicbrainz_ids(self, _pls, mock_tracks, mock_ensure, _sleep):
        from main import check_lb_missing_tracks

        bare = [{"title": "", "creator": "", "album": "", "index": 0, "mbid": "rec-1", "duration": None},
                {"title": "", "creator": "", "album": "", "index": 1, "mbid": "rec-have", "duration": None}]
        meta = [dict(bare[0], title="Snowblind", creator="Black Sabbath", album="Vol 4",
                     artist_mbid="art-1", release_mbid="rel-1", duration=330.0)]
        mock_tracks.side_effect = [bare, meta]

        check_lb_missing_tracks(set(), {"rec-have"}, "token", "user", "/music")

        mock_ensure.assert_called_once_with(
            [{"title": "Snowblind", "artist": "Black Sabbath", "album": "Vol 4", "duration": 330.0,
              "mbid": "rec-1", "artist_mbid": "art-1", "release_mbid": "rel-1"}],
            "Metal", "/music")


class TestProcessOneStarDeletions(unittest.TestCase):

    @patch("main.delete_plex_track")
    @patch("main.get_one_star_tracks")
    def test_deletes_one_star_tracks(self, mock_get, mock_delete):
        mock_section = MagicMock()
        mock_section.type = "artist"
        mock_section.title = "Music"

        mock_plex = MagicMock()
        mock_plex.library.sections.return_value = [mock_section]

        mock_track = MagicMock()
        mock_get.return_value = [{"plex_track": mock_track}]

        from main import process_one_star_deletions

        process_one_star_deletions(mock_plex)

        mock_get.assert_called_once_with(mock_plex, "Music")
        mock_delete.assert_called_once_with(mock_track, "Music")

    @patch("main.get_one_star_tracks", return_value=[])
    def test_no_tracks_does_nothing(self, mock_get):
        mock_section = MagicMock()
        mock_section.type = "artist"
        mock_section.title = "Music"

        mock_plex = MagicMock()
        mock_plex.library.sections.return_value = [mock_section]

        from main import process_one_star_deletions

        process_one_star_deletions(mock_plex)
        mock_get.assert_called_once()


class TestEnsureLocalFiles(unittest.TestCase):

    @patch("plex_utils.download_track")
    @patch("plex_utils._find_under_artist", return_value="/tmp/music/Discover Weekly/Artist A/Other Album/Artist A - Track A.flac")
    @patch("plex_utils.createFolder")
    def test_skips_existing_track(self, mock_folder, mock_exists, mock_dl):
        """A track found under the artist, in any album folder, is not downloaded and no folder is created for it."""
        from plex_utils import ensure_local_files

        tracks = [{"title": "Track A", "artist": "Artist A", "album": "Album A"}]
        ensure_local_files(tracks, "Discover Weekly", "/tmp/music")

        mock_exists.assert_called_once()
        mock_folder.assert_not_called()
        mock_dl.assert_not_called()

    @patch("plex_utils.download_track")
    @patch("plex_utils.find_and_rename_track_by_tag", return_value=False)
    @patch("plex_utils.track_exists_in_directory", return_value=False)
    @patch("plex_utils.createFolder")
    def test_queues_download_for_missing(self, mock_folder, mock_exists, mock_rename, mock_dl):
        from plex_utils import ensure_local_files

        tracks = [{"title": "Track B", "artist": "Artist B", "album": "Album B"}]
        ensure_local_files(tracks, "Release Radar", "/tmp/music")

        mock_dl.assert_called_once()


class TestEnsureLocalFilesByMbid(unittest.TestCase):
    """Tracks that carry a MusicBrainz id are matched by id before any name matching."""

    @patch("plex_utils.download_track")
    @patch("plex_utils.track_exists_in_directory")
    @patch("plex_utils.find_by_mbid", return_value="/tmp/music/Other.Playlist/Artist/Album/Artist - Track.flac")
    @patch("plex_utils.createFolder")
    def test_file_found_by_id_anywhere_skips_name_check_and_download(self, _folder, mock_find, mock_exists, mock_dl):
        from plex_utils import ensure_local_files

        tracks = [{"title": "Track", "artist": "Artist", "album": "Album", "mbid": "rec-1"}]
        ensure_local_files(tracks, "Discover Weekly", "/tmp/music")

        mock_find.assert_called_once_with("rec-1")
        mock_exists.assert_not_called()
        mock_dl.assert_not_called()

    @patch("plex_utils.ensure_mbid_tag")
    @patch("plex_utils._find_under_artist", return_value="/tmp/music/PL/Artist/Album/Artist - Track.flac")
    @patch("plex_utils.track_exists_in_directory", return_value=True)
    @patch("plex_utils.find_by_mbid", return_value=None)
    @patch("plex_utils.createFolder")
    def test_name_match_backfills_ids_into_existing_file(self, _folder, _find, _exists, _path, mock_tag):
        from plex_utils import ensure_local_files

        tracks = [{"title": "Track", "artist": "Artist", "album": "Album", "mbid": "rec-1", "artist_mbid": "art-1"}]
        ensure_local_files(tracks, "PL", "/tmp/music")

        mock_tag.assert_called_once_with(
            "/tmp/music/PL/Artist/Album/Artist - Track.flac",
            {"musicbrainz_trackid": "rec-1", "musicbrainz_artistid": "art-1"}, "Track")

    @patch("plex_utils.download_track")
    @patch("plex_utils.find_and_rename_track_by_tag", return_value=False)
    @patch("plex_utils.track_exists_in_directory", return_value=False)
    @patch("plex_utils.find_by_mbid", return_value=None)
    @patch("plex_utils.createFolder")
    def test_download_receives_ids(self, _folder, _find, _exists, _rename, mock_dl):
        from plex_utils import ensure_local_files

        tracks = [{"title": "Track", "artist": "Artist", "album": "Album", "mbid": "rec-1",
                   "release_group_mbid": "rg-1"}]
        ensure_local_files(tracks, "PL", "/tmp/music")

        self.assertEqual(mock_dl.call_args.args[-1],
                         {"musicbrainz_trackid": "rec-1", "musicbrainz_releasegroupid": "rg-1"})


class TestMbidIndex(unittest.TestCase):
    """The on-disk id index: built from file tags, cached by mtime/size, refreshed per cycle."""

    def setUp(self):
        import tempfile
        import plex_utils
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "music")
        os.makedirs(os.path.join(self.root, "PL", "Artist", "Album"))
        os.makedirs(os.path.join(self.root, "_quarantine"))
        self.a = os.path.join(self.root, "PL", "Artist", "Album", "Artist - A.flac")
        self.b = os.path.join(self.root, "PL", "Artist", "Album", "Artist - B.mp3")
        self.q = os.path.join(self.root, "_quarantine", "Artist - Q.flac")
        for f in (self.a, self.b, self.q):
            with open(f, "wb") as fh:
                fh.write(b"x")
        self.index_file = os.path.join(self.tmp.name, "mbid_index.json")
        self._patch = patch.object(plex_utils, "MBID_INDEX_FILE", self.index_file)
        self._patch.start()
        plex_utils._mbid_index, plex_utils._mbid_to_path, plex_utils._mbid_index_root = {}, {}, None

    def tearDown(self):
        import plex_utils
        self._patch.stop()
        plex_utils._mbid_index, plex_utils._mbid_to_path, plex_utils._mbid_index_root = {}, {}, None
        self.tmp.cleanup()

    def test_index_reads_tags_once_then_uses_cache(self):
        import json
        import plex_utils
        tags = {self.a: "rec-a", self.b: "", self.q: "rec-q"}
        with patch("plex_utils._read_file_mbid", side_effect=lambda p: tags[p]) as mock_read:
            plex_utils.load_mbid_index(self.root)
            self.assertEqual(mock_read.call_count, 2)  # _quarantine is skipped
            self.assertEqual(plex_utils.find_by_mbid("rec-a"), self.a)
            self.assertIsNone(plex_utils.find_by_mbid("rec-q"))
            self.assertEqual(plex_utils.local_mbid_set(), {"rec-a"})
            self.assertTrue(os.path.exists(self.index_file))
            self.assertEqual(set(json.load(open(self.index_file))["files"]),
                             {os.path.relpath(self.a, self.root), os.path.relpath(self.b, self.root)})

            # Fresh process: same files, nothing re-read.
            plex_utils._mbid_index, plex_utils._mbid_to_path, plex_utils._mbid_index_root = {}, {}, None
            plex_utils.load_mbid_index(self.root)
            self.assertEqual(mock_read.call_count, 2)
            self.assertEqual(plex_utils.find_by_mbid("rec-a"), self.a)

            # A deleted file drops out of the index.
            os.remove(self.a)
            plex_utils.load_mbid_index(self.root)
            self.assertIsNone(plex_utils.find_by_mbid("rec-a"))

    def test_register_file_mbid_makes_new_download_findable(self):
        import plex_utils
        with patch("plex_utils._read_file_mbid", return_value=""):
            plex_utils.load_mbid_index(self.root)
        plex_utils.register_file_mbid(self.b, "rec-b")
        self.assertEqual(plex_utils.find_by_mbid("rec-b"), self.b)

    def test_track_mb_ids_drops_empty_values(self):
        from plex_utils import track_mb_ids
        self.assertEqual(track_mb_ids({"mbid": "r", "artist_mbid": "", "release_mbid": None}),
                         {"musicbrainz_trackid": "r"})
        self.assertEqual(track_mb_ids({"title": "no ids"}), {})


class TestEnsureLocalFilesDedup(unittest.TestCase):

    @patch("plex_utils.download_track")
    @patch("plex_utils.find_and_rename_track_by_tag", return_value=False)
    @patch("plex_utils.track_exists_in_directory", return_value=False)
    @patch("plex_utils.createFolder")
    def test_duplicate_playlist_entries_download_once(self, _folder, _exists, _rename, mock_dl):
        from plex_utils import ensure_local_files

        track = {"title": "Ilion", "artist": "SLIFT", "album": "Ilion"}
        ensure_local_files([track, dict(track)], "Stoner.Blues.Rock", "/tmp/music")

        mock_dl.assert_called_once()


class TestTriggerPlexScan(unittest.TestCase):

    def _plex(self, *sections):
        plex = MagicMock()
        plex.library.sections.return_value = list(sections)
        return plex

    def _section(self, title, *locations):
        s = MagicMock(type="artist", locations=list(locations))
        s.title = title
        return s

    def setUp(self):
        import plex_utils

        plex_utils.reset_stats()
        plex_utils.track_download_success("Discover Weekly", "A", "T")

    def test_partial_scan_when_library_contains_music_path(self):
        from plex_utils import trigger_plex_scan

        music = self._section("Music", "/Volume3/Archive/Music")
        other = self._section("Audiobooks", "/Volume3/Books")
        with patch.dict("os.environ", {}, clear=True):
            trigger_plex_scan(self._plex(music, other), "/Volume3/Archive/Music")

        music.update.assert_called_once_with(path="/Volume3/Archive/Music/Discover Weekly")
        other.update.assert_not_called()

    def test_full_scan_when_library_is_the_playlist_folder(self):
        from plex_utils import trigger_plex_scan

        dw = self._section("Discover", "/Volume3/Archive/Music/Discover Weekly")
        rr = self._section("Radar", "/Volume3/Archive/Music/Release Radar")
        with patch.dict("os.environ", {}, clear=True):
            trigger_plex_scan(self._plex(dw, rr), "/Volume3/Archive/Music/")

        dw.update.assert_called_once_with()
        rr.update.assert_not_called()

    def test_plex_music_path_maps_container_path_to_plex_path(self):
        from plex_utils import trigger_plex_scan

        music = self._section("Music", "/Volume3/Archive/Music")
        with patch.dict("os.environ", {"PLEX_MUSIC_PATH": "/Volume3/Archive/Music/"}, clear=True):
            trigger_plex_scan(self._plex(music), "/music")

        music.update.assert_called_once_with(path="/Volume3/Archive/Music/Discover Weekly")

    def test_no_match_warns_with_library_locations(self):
        from plex_utils import trigger_plex_scan

        music = self._section("Music", "/Volume3/Archive/Music")
        with patch.dict("os.environ", {}, clear=True), self.assertLogs(level="WARNING") as logs:
            trigger_plex_scan(self._plex(music), "/music")

        music.update.assert_not_called()
        self.assertIn("/Volume3/Archive/Music", logs.output[0])
        self.assertIn("PLEX_MUSIC_PATH", logs.output[0])

    def test_explicit_library_names(self):
        from plex_utils import trigger_plex_scan

        a = self._section("Music", "/plex/music")
        b = self._section("Other", "/plex/other")
        with patch.dict("os.environ", {"PLEX_SCAN_LIBRARIES": "Other"}, clear=True):
            trigger_plex_scan(self._plex(a, b), "/music")

        b.update.assert_called_once_with()
        a.update.assert_not_called()

    def test_no_downloads_no_scan(self):
        import plex_utils

        plex_utils.reset_stats()
        plex = self._plex(self._section("Music", "/music"))
        plex_utils.trigger_plex_scan(plex, "/music")
        plex.library.sections.assert_not_called()


class TestWarnIfNotMounted(unittest.TestCase):

    MOUNTS = "overlay / overlay rw 0 0\n/dev/sda1 /music ext4 rw 0 0\n//nas/share /mnt/My\\040Music cifs rw 0 0\n"

    def _run(self, path):
        from unittest.mock import mock_open
        from common_utils import warn_if_not_mounted

        real_exists = os.path.exists
        with patch("common_utils.os.path.exists", side_effect=lambda p: True if p == "/.dockerenv" else real_exists(p)), \
             patch("builtins.open", mock_open(read_data=self.MOUNTS)):
            return warn_if_not_mounted(path, "MUSIC_PATH")

    def test_volume_paths_are_fine(self):
        self.assertTrue(self._run("/music"))
        self.assertTrue(self._run("/music/Discover Weekly"))
        self.assertTrue(self._run("/mnt/My Music/sub"))

    def test_container_local_path_warns(self):
        with self.assertLogs(level="WARNING") as logs:
            self.assertFalse(self._run("/Volume3/Archive/Music"))
        self.assertIn("NOT on a mounted volume", logs.output[0])

    def test_outside_docker_is_silent(self):
        from common_utils import warn_if_not_mounted

        with patch("common_utils.os.path.exists", return_value=False):
            self.assertTrue(warn_if_not_mounted("/anything", "MUSIC_PATH"))


class TestSanitizeFilename(unittest.TestCase):

    def test_removes_special_characters(self):
        from plex_utils import sanitizeFilename

        self.assertEqual(sanitizeFilename('AC/DC'), "ACDC")
        self.assertEqual(sanitizeFilename("Fight Against The System (tories Are Scum)"), "Fight Against The System (Tories Are Scum)")
        self.assertEqual(sanitizeFilename("(what's the story) morning glory?"), "(What's The Story) Morning Glory")
        self.assertEqual(sanitizeFilename("[hidden] track (KEK mix)"), "[Hidden] Track (KEK Mix)")
        self.assertEqual(sanitizeFilename("Benji 303 - 2nd Life"), "Benji 303 - 2nd Life")
        self.assertEqual(sanitizeFilename('Track: "Live"'), "Track Live")

    def test_empty_input(self):
        from plex_utils import sanitizeFilename

        self.assertEqual(sanitizeFilename(""), "")


class TestWriteAudioMetadata(unittest.TestCase):

    class _FakeAudio(dict):
        def __init__(self):
            super().__init__()
            self.saved = False

        def save(self):
            self.saved = True

    @patch("plex_utils.mutagen.File")
    def test_writes_source_metadata(self, mock_mutagen_file):
        from plex_utils import write_audio_metadata

        fake_audio = self._FakeAudio()
        mock_mutagen_file.return_value = fake_audio

        result = write_audio_metadata("/tmp/Artist - Track.flac", "Artist", "Track", "Album")

        self.assertTrue(result)
        mock_mutagen_file.assert_called_once_with("/tmp/Artist - Track.flac", easy=True)
        self.assertEqual(fake_audio["title"], "Track")
        self.assertEqual(fake_audio["artist"], "Artist")
        self.assertEqual(fake_audio["albumartist"], "Artist")
        self.assertEqual(fake_audio["album"], "Album")
        self.assertTrue(fake_audio.saved)

    @patch("plex_utils.mutagen.File", return_value=None)
    def test_unsupported_file_returns_false(self, mock_mutagen_file):
        from plex_utils import write_audio_metadata

        result = write_audio_metadata("/tmp/x.bin", "Artist", "Track", "")

        self.assertFalse(result)

    def test_empty_metadata_returns_false(self):
        from plex_utils import write_audio_metadata

        result = write_audio_metadata("/tmp/x.flac", "", "", "")

        self.assertFalse(result)

    @patch("plex_utils.register_file_mbid")
    @patch("plex_utils.mutagen.File")
    def test_writes_musicbrainz_ids(self, mock_mutagen_file, mock_register):
        from plex_utils import write_audio_metadata

        fake_audio = self._FakeAudio()
        mock_mutagen_file.return_value = fake_audio

        ids = {"musicbrainz_trackid": "rec-1", "musicbrainz_artistid": "art-1", "musicbrainz_releasegroupid": "rg-1"}
        result = write_audio_metadata("/tmp/x.flac", "Artist", "Track", "Album", ids)

        self.assertTrue(result)
        self.assertEqual(fake_audio["musicbrainz_trackid"], "rec-1")
        self.assertEqual(fake_audio["musicbrainz_artistid"], "art-1")
        self.assertEqual(fake_audio["musicbrainz_releasegroupid"], "rg-1")
        self.assertNotIn("musicbrainz_albumid", fake_audio)
        mock_register.assert_called_once_with("/tmp/x.flac", "rec-1")

    @patch("plex_utils.mutagen.File")
    def test_normalizes_single_album_and_clears_junk_tags(self, mock_mutagen_file):
        from plex_utils import write_audio_metadata

        fake_audio = self._FakeAudio()
        fake_audio["synopsis"] = ["Official HD Video ..."]
        fake_audio["purl"] = ["https://www.youtube.com/watch?v=x"]
        mock_mutagen_file.return_value = fake_audio

        result = write_audio_metadata("/tmp/x.flac", "Artist", "Track", "Unknown Album")

        self.assertTrue(result)
        self.assertEqual(fake_audio["album"], "Single")
        self.assertNotIn("synopsis", fake_audio)
        self.assertNotIn("purl", fake_audio)
        self.assertTrue(fake_audio.saved)


class TestStripWords(unittest.TestCase):

    def test_strips_junk_words(self):
        from plex_utils import strip_words

        self.assertEqual(
            strip_words("The Buggles - Video Killed The Radio Star (Official Music Video)"),
            "The Buggles - Video Killed The Radio Star",
        )
        self.assertEqual(
            strip_words("Bonnie Tyler - Holding Out for a Hero (Official HD Video)"),
            "Bonnie Tyler - Holding Out for a Hero",
        )

    def test_preserves_clean_text(self):
        from plex_utils import strip_words

        self.assertEqual(strip_words("Holding Out for a Hero"), "Holding Out for a Hero")


class TestNormalizeAlbum(unittest.TestCase):

    def test_maps_missing_and_placeholders_to_single(self):
        from plex_utils import normalize_album

        self.assertEqual(normalize_album(""), "Single")
        self.assertEqual(normalize_album("Unknown Album"), "Single")
        self.assertEqual(normalize_album("UnknownAlbum"), "Single")
        self.assertEqual(normalize_album("[standalone recordings]"), "Single")

    def test_keeps_real_album(self):
        from plex_utils import normalize_album

        self.assertEqual(normalize_album("The Age of Plastic"), "The Age of Plastic")


class TestDownloadValidation(unittest.TestCase):

    def test_youtube_title_score_prefers_matching_title(self):
        from plex_utils import _youtube_title_score

        good = _youtube_title_score("Faces - Statement (Official Video)", "Faces", "Statement")
        bad = _youtube_title_score("Sibiya faces questions about bank transactions", "Faces", "Statement")
        self.assertGreater(good, bad)
        self.assertGreaterEqual(good, 0.7)

    def test_metadata_mismatch_detects_wrong_video(self):
        from plex_utils import _metadata_mismatch

        self.assertTrue(_metadata_mismatch(
            "Newzroom Afrika", "Sibiya faces questions about bank transactions", "Faces", "Statement"))
        self.assertFalse(_metadata_mismatch(
            "FosterThePeople", "Foster The People - Pumped Up Kicks (Official Video)", "Foster The People", "Pumped Up Kicks"))
        self.assertFalse(_metadata_mismatch("", "", "Faces", "Statement"))
        # hyphenated title in the request vs joined in the tag (and vice versa)
        self.assertFalse(_metadata_mismatch(
            "Sabrina Musiani", '"NANO NANO" Bruno D\'Andrea', "Bruno D'Andrea", "Na-no Na-no"))

    @patch("plex_utils._read_embedded_artist_title", return_value=("Newzroom Afrika", "Sibiya faces questions about bank transactions"))
    def test_download_invalid_on_metadata_mismatch(self, _mock_read):
        from plex_utils import _download_is_valid

        ok, reason = _download_is_valid("/tmp/x.flac", "Faces", "Statement", None)
        self.assertFalse(ok)
        self.assertIn("metadata mismatch", reason)

    @patch("plex_utils._audio_duration", return_value=120.0)
    def test_download_invalid_on_duration_mismatch(self, _mock_dur):
        from plex_utils import _download_is_valid

        ok, reason = _download_is_valid("/tmp/x.flac", "Faces", "Statement", 600.0)
        self.assertFalse(ok)
        self.assertIn("duration mismatch", reason)

    @patch("plex_utils._audio_duration", return_value=280.0)
    @patch("plex_utils._read_embedded_artist_title", return_value=("Faces", "Statement"))
    def test_download_valid_within_duration_tolerance(self, _mock_read, _mock_dur):
        from plex_utils import _download_is_valid

        ok, _ = _download_is_valid("/tmp/x.flac", "Faces", "Statement", 300.0)
        self.assertTrue(ok)

    def test_quarantine_file_moves_file(self):
        import tempfile
        from plex_utils import _quarantine_file

        with tempfile.TemporaryDirectory() as tmp:
            src_dir = os.path.join(tmp, "album")
            q_dir = os.path.join(tmp, "_quarantine")
            os.makedirs(src_dir)
            f = os.path.join(src_dir, "x.flac")
            with open(f, "w") as fh:
                fh.write("x")
            dest = _quarantine_file(f, q_dir, "test")
            self.assertIsNotNone(dest)
            self.assertTrue(os.path.exists(dest))
            self.assertFalse(os.path.exists(f))


class TestLooksLive(unittest.TestCase):
    """M16: concert uploads are recognised from their titles; songs with 'live' in the name are not."""

    LIVE = [
        "Metallica: Orion (Turin, Italy - February 10, 2018)",
        "Queen - Bohemian Rhapsody (Live at Wembley 1986)",
        "Slayer - Raining Blood live in Tokyo",
        "Anthrax - Indians @ Wacken 2019",
        "Tool - Schism 4/20/2011 Oakland",
        "Metallica - One [Rock Am Ring Festival]",
        "Nirvana - About A Girl (Unplugged)",
    ]
    STUDIO = [
        "Metallica - Orion (Remastered)",
        "Metallica - Master of Puppets (2017 Remaster)",
        "Guns N' Roses - November Rain (Official Music Video)",
        "Black Sabbath - Snowblind (Official Video) [4K]",
        "Rammstein - Deutschland (Official Video, 2019)",
    ]

    def test_live_titles(self):
        from plex_utils import looks_live
        for t in self.LIVE:
            self.assertTrue(looks_live(t, "Some Song"), t)

    def test_studio_titles(self):
        from plex_utils import looks_live
        for t in self.STUDIO:
            self.assertFalse(looks_live(t, "Some Song"), t)

    def test_track_that_is_itself_live_is_fine(self):
        from plex_utils import looks_live
        self.assertFalse(looks_live("AC/DC - Live Wire (Official Audio)", "Live Wire"))
        self.assertFalse(looks_live("Beatles - Magical Mystery Tour", "Magical Mystery Tour"))

    def test_best_candidate_skips_live_upload(self):
        from plex_utils import _best_youtube_candidate
        candidates = [("live", "Metallica: Orion (Turin, Italy - February 10, 2018)"),
                      ("studio", "Metallica - Orion (Remastered)")]
        key, title, score = _best_youtube_candidate(candidates, "Metallica", "Orion")
        self.assertEqual(key, "studio")
        self.assertGreaterEqual(score, 0.7)
        key, _, _ = _best_youtube_candidate(candidates[:1], "Metallica", "Orion")
        self.assertIsNone(key)

    @patch("plex_utils._read_embedded_artist_title",
           return_value=("Metallica", "Metallica: Orion (Turin, Italy - February 10, 2018)"))
    @patch("plex_utils._audio_duration", return_value=500.0)
    def test_download_invalid_when_embedded_title_is_live(self, _dur, _read):
        from plex_utils import _download_is_valid
        ok, reason = _download_is_valid("/tmp/x.flac", "Metallica", "Orion", 507.0)
        self.assertFalse(ok)
        self.assertIn("live recording", reason)


class TestStripTrackPrefix(unittest.TestCase):

    def test_strips_disc_track_prefix(self):
        from plex_utils import strip_track_prefix

        self.assertEqual(strip_track_prefix("2-07 Buggles"), "Buggles")
        self.assertEqual(strip_track_prefix("1-10 Lina Santiago"), "Lina Santiago")
        self.assertEqual(strip_track_prefix("08-dan_le_sac"), "dan_le_sac")

    def test_preserves_plain_artists(self):
        from plex_utils import strip_track_prefix

        self.assertEqual(strip_track_prefix("Buggles"), "Buggles")
        self.assertEqual(strip_track_prefix("50 Cent"), "50 Cent")
        self.assertEqual(strip_track_prefix("10cc"), "10cc")


class TestStripTrackPrefixHeuristic(unittest.TestCase):

    def test_strips_number_space_when_known_artist(self):
        import tempfile
        from plex_utils import strip_track_prefix, load_known_artists

        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "Cringe.80", "Bran Van 3000"))
            os.makedirs(os.path.join(tmp, "Cringe.80", "Paul Hertzog"))
            load_known_artists(tmp)

            self.assertEqual(strip_track_prefix("01 Bran Van 3000"), "Bran Van 3000")
            self.assertEqual(strip_track_prefix("30 Paul Hertzog"), "Paul Hertzog")
            self.assertEqual(strip_track_prefix("50 Cent"), "50 Cent")
            self.assertEqual(strip_track_prefix("8 Bit Universe"), "8 Bit Universe")
            self.assertEqual(strip_track_prefix("10cc"), "10cc")
            self.assertEqual(strip_track_prefix("2Pac"), "2Pac")
            self.assertEqual(strip_track_prefix("311"), "311")

    def test_dash_prefixes_stripped_without_known_artists(self):
        from plex_utils import strip_track_prefix

        self.assertEqual(strip_track_prefix("2-07 Buggles"), "Buggles")
        self.assertEqual(strip_track_prefix("08-dan_le_sac"), "dan_le_sac")


class TestSanitizeFolderName(unittest.TestCase):

    def test_preserves_case_and_dots(self):
        from plex_utils import sanitizeFolderName

        self.assertEqual(sanitizeFolderName("Punk.Pool.Party"), "Punk.Pool.Party")
        self.assertEqual(sanitizeFolderName("Cringe.80"), "Cringe.80")
        self.assertEqual(sanitizeFolderName("Release Radar"), "Release Radar")
        self.assertEqual(sanitizeFolderName("Discover Weekly"), "Discover Weekly")

    def test_strips_invalid_characters(self):
        from plex_utils import sanitizeFolderName

        self.assertEqual(sanitizeFolderName("Bad:Name"), "BadName")
        self.assertEqual(sanitizeFolderName("a/b\\c"), "abc")


class TestSanitizerParity(unittest.TestCase):
    """PROCESS_FLOW rules M2/M6/M7/M8: the sanitizer script must match plex_utils."""

    def _sanitizer(self):
        import importlib.util

        path = os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", "sanitize_tracks.py")
        spec = importlib.util.spec_from_file_location("sanitize_tracks", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_constants_match(self):
        import plex_utils

        san = self._sanitizer()
        self.assertEqual(set(plex_utils.STRIP_WORDS), set(san.STRIP_WORDS))
        self.assertEqual(set(plex_utils.SINGLE_ALIASES), set(san.SINGLE_ALIASES))
        self.assertEqual(set(plex_utils.YOUTUBE_JUNK_TAGS), set(san.YOUTUBE_JUNK_TAGS))
        self.assertEqual(plex_utils.LIVE_MARKERS, san.LIVE_MARKERS)
        import listenbrainz_utils
        self.assertEqual(listenbrainz_utils.FILLER_WORDS, san.FILLER_WORDS)
        for t in TestFillerQualifier.CASES:
            self.assertEqual(listenbrainz_utils.drop_filler_qualifier(t), san.drop_filler_qualifier(t), t)
            self.assertEqual(listenbrainz_utils.title_candidates(t), san.title_candidates(t), t)
        rec = {"title": "Puercos", "disambiguation": 'spanish edit of "Pigs", explicit'}
        for q in ("Pigs", "Spanish Version", "feat. Mellow Man Ace", "Club Mix", "Original Mix", "Explicit"):
            self.assertEqual(listenbrainz_utils.qualifier_explained(q, rec), san.qualifier_explained(q, rec), q)

    def test_track_number_is_never_an_artist(self):
        """'26 - Out Of Time.flac' from a ripped album: the artist comes from the tags, never the number."""
        san = self._sanitizer()
        for n in ("26", "01", "A1", "1-02", "2-10"):
            self.assertTrue(san.is_track_number(n), n)
        for n in ("Rolling Stones", "Benji303", "2Pac", "311", "207", "U2"):
            self.assertFalse(san.is_track_number(n), n)
        self.assertEqual(san.derive_query("/m/26 - Out Of Time.flac", {"artist": ["Rolling Stones"], "title": ["Out Of Time"]}),
                         ("Rolling Stones", "Out Of Time"))
        self.assertEqual(san.derive_query("/m/26 - Out Of Time.flac", {"albumartist": ["Rolling Stones"]}),
                         ("Rolling Stones", "Out Of Time"))
        self.assertEqual(san.derive_query("/m/26 - Out Of Time.flac", {}), ("", "Out Of Time"))
        self.assertEqual(san.derive_query("/m/207 - Gipsy Dub.mp3", {"artist": ["207"], "title": ["Gipsy Dub"]}), ("207", "Gipsy Dub"))
        # No artist at all: the file is skipped, never tagged or moved.
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "P", "26 - Out Of Time.flac")
            os.makedirs(os.path.dirname(path))
            open(path, "wb").close()
            stats = {"skipped": 0, "unreadable": 0, "mb_failed": 0, "mb_failed_run": 0}
            with patch.object(san, "read_tags", return_value={"title": ["Out Of Time"]}), \
                 patch.object(san, "canonical_metadata", return_value=None), \
                 patch.object(san, "write_tags", side_effect=AssertionError("must not write")), \
                 patch.object(san, "move_file", side_effect=AssertionError("must not move")):
                san.process_track(path, root, "artist_album", True, True, stats)
            self.assertEqual(stats["skipped"], 1)

    def test_artist_compared_without_leading_the(self):
        san = self._sanitizer()
        import listenbrainz_utils as lb
        self.assertEqual(san._artist_key("Rolling Stones"), san._artist_key("The Rolling Stones"))
        self.assertEqual(lb._artist_key("Rolling Stones"), lb._artist_key("The Rolling Stones"))
        rec = {"id": "oot", "title": "Out of Time", "artist-credit": [{"name": "The Rolling Stones", "artist": {"name": "The Rolling Stones", "id": "rs"}}],
               "releases": [{"title": "Aftermath", "release-group": {"title": "Aftermath", "primary-type": "Album", "secondary-types": []}}]}
        self.assertTrue(lb._is_this_song(rec, "Rolling Stones", "Out Of Time"))
        san._canonical_cache.clear()
        with patch.object(san, "_search_recordings", side_effect=[[], [rec]]):
            result = san.canonical_metadata("Rolling Stones", "Out Of Time", "Greatest Hits")
        self.assertEqual((result["artist"], result["mbid"]), ("The Rolling Stones", "oot"))

    def test_album_hint_never_picks_a_variant_over_the_exact_title(self):
        san = self._sanitizer()
        instrumental = {"id": "inst", "title": "Japan (instrumental)", "artist-credit": [{"name": "Tycho"}],
                        "releases": [{"title": "Japan", "status": "Official", "release-group": {"title": "Japan", "primary-type": "Single"}}]}
        plain = {"id": "plain", "title": "Japan", "artist-credit": [{"name": "Tycho"}],
                 "releases": [{"title": "Weather", "status": "Official", "release-group": {"title": "Weather", "primary-type": "Album"}}]}
        self.assertEqual(san._pick_recording([instrumental, plain], "Japan", "Japan")["id"], "plain")
        self.assertEqual(san._pick_recording([instrumental], "Japan", "Japan")["id"], "inst")

    def test_repair_recovers_the_artist_of_numbered_tracks(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", "repair_numbered_tracks.py")
        spec = importlib.util.spec_from_file_location("repair_numbered_tracks", path)
        repair = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(repair)
        san = repair.san
        with tempfile.TemporaryDirectory() as root:
            def touch(*parts):
                full = os.path.join(root, *parts)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                open(full, "wb").close()
                return full
            # Plex still lists the old path of this ripped-album track (file gone)
            stones = touch("Lsd", "26", "Greatest Hits", "26 - Out Of Time.flac")
            # Plex knows another copy of this song, which exists on disk
            funk = touch("Atmo", "04", "2020", "04 - Inside All The People.mp3")
            twin = touch("Atmo", "Planet Funk", "2020", "Planet Funk - Inside All The People.flac")
            # Plex knows nothing: MusicBrainz is asked for the title on the album
            love = touch("Atmo", "05", "Blade Runner", "05 - Love Theme.mp3")
            # Plex knows two artists with this title, neither on the album folder
            japan = touch("Atmo", "03", "Nowhere", "03 - Japan.mp3")
            # a real artist called 207 in a three-digit folder is not a track number
            touch("Dark", "207", "Album", "207 - Gipsy Dub.mp3")
            tracks = [{"file": "/music/Lsd/The Rolling Stones/Rolling Stones - Greatest Hits (2001) [FLAC]/26 - Out Of Time.flac",
                       "artist": "The Rolling Stones", "album": "Greatest Hits", "title": "Out Of Time"},
                      {"file": "/music/Atmo/04/2020/04 - Inside All The People.mp3", "artist": "04", "album": "20:20", "title": "Inside All The People"},
                      {"file": "/music/Atmo/Planet Funk/2020/Planet Funk - Inside All The People.flac", "artist": "Planet Funk", "album": "20:20", "title": "Inside All The People"},
                      {"file": "/music/Atmo/Tycho/Japan/Tycho - Japan.mp3", "artist": "Tycho", "album": "Japan", "title": "Japan"},
                      {"file": "/music/Dark/Plastician/Beg To Differ/Plastician - Japan.mp3", "artist": "Plastician", "album": "Beg to Differ", "title": "Japan"},
                      {"file": "/music/Dark/207/Album/207 - Gipsy Dub.mp3", "artist": "207", "album": "A", "title": "Gipsy Dub"}]
            vangelis = {"id": "lt", "title": "Love Theme", "artist-credit": [{"name": "Vangelis", "artist": {"name": "Vangelis", "id": "v"}}],
                        "releases": [{"title": "Blade Runner", "release-group": {"id": "br", "title": "Blade Runner", "primary-type": "Album", "secondary-types": ["Soundtrack"]}}]}

            def search(query, limit=10):
                return [vangelis] if "Love Theme" in query else []

            def read_tags(p):
                return {"artist": [os.path.basename(p).split(" - ")[0]], "title": [repair.title_of(os.path.splitext(os.path.basename(p))[0])]}

            written = []
            with patch.object(repair, "plex_tracks", return_value=tracks), \
                 patch.object(san, "read_tags", side_effect=read_tags), \
                 patch.object(san, "_search_recordings", side_effect=search), \
                 patch.object(san, "write_tags", side_effect=lambda p, a, t, al, ids=None: written.append((a, t, al, ids)) or True), \
                 patch.dict(os.environ, {"PLEX_URL": "http://plex", "PLEX_TOKEN": "t"}):
                san._canonical_cache.clear()
                repair.main(["--root", root, "--plex-root", "/music"])  # dry run
                self.assertTrue(all(os.path.exists(p) for p in (stones, funk, love, japan)) and not written)
                san._canonical_cache.clear()
                repair.main(["--root", root, "--plex-root", "/music", "--apply", "--delete-duplicates"])
            self.assertTrue(os.path.exists(os.path.join(root, "Lsd", "The Rolling Stones", "Greatest Hits", "The Rolling Stones - Out Of Time.flac")))
            self.assertFalse(os.path.exists(funk), "the duplicate copy is deleted, not moved")
            self.assertTrue(os.path.exists(twin))
            self.assertTrue(os.path.exists(os.path.join(root, "Atmo", "Vangelis", "Blade Runner", "Vangelis - Love Theme.mp3")))
            self.assertTrue(os.path.exists(japan), "an undetermined artist leaves the file alone")
            self.assertTrue(os.path.exists(os.path.join(root, "Dark", "207", "Album", "207 - Gipsy Dub.mp3")))
            for gone in ("26", "04", "05"):
                self.assertFalse(os.path.exists(os.path.join(root, "Lsd" if gone == "26" else "Atmo", gone)))
            self.assertEqual([(a, t, al) for a, t, al, _ in written],
                             [("Vangelis", "Love Theme", "Blade Runner"),
                              ("The Rolling Stones", "Out Of Time", "Greatest Hits")])
            self.assertEqual(written[0][3]["musicbrainz_trackid"], "lt")

    def test_sanitizer_matches_a_qualified_title_to_the_plain_recording(self):
        san = self._sanitizer()
        san._canonical_cache.clear()
        puercos = {"id": "puercos", "title": "Puercos", "disambiguation": 'spanish edit of "Pigs", explicit',
                   "artist-credit": [{"name": "Cypress Hill", "artist": {"name": "Cypress Hill", "id": "ch"}}],
                   "releases": [{"title": "Los grandes éxitos en español",
                                 "release-group": {"title": "Los grandes éxitos en español", "primary-type": "Album", "secondary-types": ["Compilation"]}}]}
        # strict full title: nothing; loose: the hit, rejected by the exact-title rule; base title: the hit
        with patch.object(san, "_search_recordings", side_effect=[[], [puercos], [puercos]]) as search:
            result = san.canonical_metadata("Cypress Hill", "Puercos (Pigs) - Spanish Version", "Los Grandes Éxitos En Español")
        self.assertEqual(search.call_args.args[0], 'recording:"Puercos" AND artist:"Cypress Hill" AND NOT secondarytype:live')
        self.assertEqual((result["title"], result["mbid"]), ("Puercos", "puercos"))
        # "Pigs - Spanish Version" must not become the English "Pigs": nothing explains "Spanish".
        san._canonical_cache.clear()
        pigs = dict(puercos, id="pigs", title="Pigs", disambiguation="")
        with patch.object(san, "_search_recordings", side_effect=[[], [pigs], [pigs]]):
            self.assertIsNone(san.canonical_metadata("Cypress Hill", "Pigs - Spanish Version"))

    def test_sanitizer_derives_the_plain_title_from_a_mix_leftover(self):
        san = self._sanitizer()
        self.assertEqual(san.derive_query("/m/Trentemøller - Take Me Into Your Skin - Mix.flac", {}),
                         ("Trentemøller", "Take Me Into Your Skin"))
        self.assertEqual(san.derive_query("/m/Sterling Moss - Down Underground - Original Mix.flac", {}),
                         ("Sterling Moss", "Down Underground"))
        self.assertEqual(san.derive_query("/m/x.flac", {"artist": ["Ciuciek"], "title": ["We're Going To London (Original Mix)"]}),
                         ("Ciuciek", "We're Going To London"))
        san._canonical_cache.clear()
        rec = {"id": "tmiys", "title": "Take Me Into Your Skin", "artist-credit": [{"name": "Trentemøller", "artist": {"name": "Trentemøller", "id": "a"}}],
               "releases": [{"title": "The Last Resort", "release-group": {"primary-type": "Album", "secondary-types": []}}]}
        with patch.object(san, "_search_recordings", return_value=[rec]) as search:
            result = san.canonical_metadata("Trentemøller", "Take Me Into Your Skin - Mix")
        self.assertEqual(search.call_args.args[0], 'recording:"Take Me Into Your Skin" AND artist:"Trentemøller" AND NOT secondarytype:live')
        self.assertEqual((result["title"], result["mbid"]), ("Take Me Into Your Skin", "tmiys"))

    def test_looks_live_matches(self):
        import plex_utils

        san = self._sanitizer()
        for t in TestLooksLive.LIVE + TestLooksLive.STUDIO:
            self.assertEqual(plex_utils.looks_live(t, "Some Song"), san.looks_live(t, "Some Song"), t)

    def test_sanitizer_matches_channel_name_artist_by_title_and_spelling(self):
        san = self._sanitizer()
        san._canonical_cache.clear()
        muddy = {"id": "muddy", "title": "Mannish Boy", "artist-credit": [{"name": "Muddy Waters", "artist": {"name": "Muddy Waters", "id": "art"}}],
                 "releases": [{"release-group": {"primary-type": "Album", "secondary-types": []}}]}
        cover = dict(muddy, id="cover", **{"artist-credit": [{"name": "Some Tribute Band", "artist": {"name": "Some Tribute Band"}}]})
        with patch.object(san, "_search_recordings", side_effect=[[], [], [], [cover, muddy]]) as search:
            result = san.canonical_metadata("MUDDYWATERSVEVO", "Mannish Boy")
        self.assertEqual((result["artist"], result["mbid"]), ("Muddy Waters", "muddy"))
        self.assertEqual([c.args[0] for c in search.call_args_list][2:],
                         ['recording:"Mannish Boy" AND artist:"MUDDYWATERS" AND NOT secondarytype:live',
                          'recording:"Mannish Boy" AND NOT secondarytype:live'])
        import listenbrainz_utils as lb
        for name in ("MUDDYWATERSVEVO", "Queen Official", "trebusckar", "KEXP", "Dior", "Black Sabbath", "Tom Waits"):
            self.assertEqual(san._looks_like_channel(name), lb._looks_like_channel(name), name)
            self.assertEqual(san._channel_artist(name), lb._channel_artist(name), name)

    def test_sanitizer_flags_live_recording_without_asking_musicbrainz(self):
        san = self._sanitizer()
        tags = {"title": ["Metallica: Orion (Turin, Italy - February 10, 2018)"], "artist": ["Metallica"],
                "album": ["Master Of Puppets (Remastered)"], "purl": ["https://www.youtube.com/watch?v=x"]}
        stats = {"applied": 0, "preview": 0, "skipped": 0, "flagged": 0, "unreadable": 0, "errors": 0, "mb_failed": 0}
        with patch.object(san, "read_tags", return_value=tags), \
             patch.object(san, "canonical_metadata", side_effect=AssertionError("MusicBrainz must not be asked")), \
             patch.object(san, "write_tags", side_effect=AssertionError("must not retag")), \
             patch("sys.stdout"):
            result = san.process_track("/m/Metallica/Master Of Puppets (Remastered)/Metallica - Orion.flac",
                                       "/m", "artist_album", True, True, stats)
        self.assertIsNone(result)
        self.assertEqual(stats["flagged"], 1)
        self.assertEqual(stats["applied"], 0)

    def test_label_tag_does_not_trigger(self):
        """'Rhino' as the record label (organization tag) is not YouTube junk."""
        san = self._sanitizer()
        tags = {"title": ["A Real Indication"], "artist": ["Angelo Badalamenti"], "organization": ["Rhino"]}
        self.assertEqual(san.find_triggers("/m/Angelo Badalamenti - A Real Indication.mp3", tags), [])
        tags["purl"] = ["https://www.youtube.com/watch?v=x"]
        self.assertEqual(san.find_triggers("/m/x.mp3", tags), [("youtube", "tag 'purl'")])

    def test_file_without_id_is_processed_even_without_trigger_words(self):
        """An app download: clean tags, no YouTube junk, but no MusicBrainz id -> looked up and tagged."""
        san = self._sanitizer()
        tags = {"title": ["Down Underground"], "artist": ["Chris Liberator"], "albumartist": ["Chris Liberator"],
                "album": ["Techno Punks"]}
        canon = {"artist": "Chris Liberator", "title": "Down Underground", "mbid": "rec-du", "artist_id": "", "options": []}
        stats = {"applied": 0, "preview": 0, "skipped": 0, "flagged": 0, "unreadable": 0, "errors": 0,
                 "mb_failed": 0, "clean": 0}
        path = "/m/PL/Chris Liberator/Techno Punks/Chris Liberator - Down Underground.flac"
        with patch.object(san, "read_tags", return_value=tags), \
             patch.object(san, "canonical_metadata", return_value=canon), \
             patch.object(san, "write_tags", return_value=True) as write, \
             patch.object(san, "move_file", side_effect=lambda p, n, b: n), \
             patch("sys.stdout"):
            san.process_track(path, "/m", "artist_album", True, True, stats)
        self.assertEqual(stats["applied"], 1)
        self.assertEqual(write.call_args.args[4]["musicbrainz_trackid"], "rec-du")

    def test_already_clean_file_is_not_rewritten(self):
        """A file that already carries the sanitizer's result is counted as clean, not applied again."""
        san = self._sanitizer()
        mbid = "3b4db0b0-dbfc-456b-8edb-3f371135238c"
        tags = {"title": ["Pt. 1"], "artist": ["Band"], "albumartist": ["Band"], "album": ["Album"],
                "musicbrainz_trackid": [mbid]}
        canon = {"artist": "Band", "title": "Pt. 1", "mbid": mbid, "artist_id": "", "options": []}
        stats = {"applied": 0, "preview": 0, "skipped": 0, "flagged": 0, "unreadable": 0, "errors": 0,
                 "mb_failed": 0, "clean": 0}
        path = "/m/PL/Band/Album/Band - Pt. 1.flac"
        with patch.object(san, "read_tags", return_value=tags), \
             patch.object(san, "canonical_metadata", return_value=canon), \
             patch.object(san, "write_tags", side_effect=AssertionError("must not retag")), \
             patch("sys.stdout"):
            self.assertIsNone(san.process_track(path, "/m", "artist_album", True, True, stats))
        self.assertEqual((stats["clean"], stats["applied"]), (1, 0))
        # the same file with the YouTube URL still in it is not clean
        self.assertFalse(san.already_clean(path, path, dict(tags, purl=["https://youtu.be/x"]),
                                           "Band", "Pt. 1", "Album", {"musicbrainz_trackid": mbid}))
        self.assertFalse(san.already_clean(path, path, dict(tags, musicbrainz_trackid=[]),
                                           "Band", "Pt. 1", "Album", {"musicbrainz_trackid": mbid}))

    def test_sanitize_functions_match(self):
        import plex_utils

        san = self._sanitizer()
        for name in ("AC/DC", "rain_dead", "Tom & Jerry", "50 Cent", "ABBA gold", 'a#b %c @d! "e":f'):
            self.assertEqual(plex_utils.sanitizeFilename(name), san.sanitize_name(name), name)

    def test_strip_words_match(self):
        """M6: junk-word stripping is identical, including whole bracketed qualifiers."""
        import plex_utils

        san = self._sanitizer()
        cases = {
            "Vol. 4 (2009 Remastered Version)": "Vol. 4",
            "Snowblind (Official Video)": "Snowblind",
            "Paranoid [Deluxe Edition]": "Paranoid",
            "Bon Jovi - Livin' On A Prayer (Official Video)": "Bon Jovi - Livin' On A Prayer",
            "Back In Black": "Back In Black",
        }
        for text, expected in cases.items():
            self.assertEqual(plex_utils.strip_words(text), expected, text)
            self.assertEqual(san.strip_words(text), expected, text)

    def test_normalize_album_matches(self):
        """M9: no real album -> 'Single' in both app and sanitizer."""
        import plex_utils

        san = self._sanitizer()
        for album in ("", None, "Unknown Album", "[standalone recordings]", "Non-Album Tracks", "Back In Black "):
            self.assertEqual(plex_utils.normalize_album(album), san.normalize_album(album), repr(album))
        self.assertEqual(san.normalize_album(""), "Single")

    def test_build_new_path_never_unknown_album(self):
        """M9: the sanitizer puts album-less tracks under Artist/Single/, never 'Unknown Album' or no folder."""
        san = self._sanitizer()
        for album in ("", None, "Unknown Album"):
            path = san.build_new_path("/m/PL", "artist_album", "AC/DC", "Back In Black", album, ".flac")
            self.assertEqual(path, "/m/PL/ACDC/Single/ACDC - Back In Black.flac", repr(album))
        self.assertEqual(san.choose_album([], "", "a", "t"), ("Single", "single"))


class TestMusicBrainzLookupResilience(unittest.TestCase):
    """503 "busy" answers are retried and never cached as "no such recording"."""

    def setUp(self):
        import listenbrainz_utils as lb
        self.lb = lb
        lb._mb_cache.clear()
        lb._mb_miss_checked.clear()
        lb._mb_consecutive_failures = 0
        lb._mb_down_until = 0.0
        lb._mb_last_request = 0.0
        lb._mb_interval = lb.MB_RATE_LIMIT
        lb.reset_mb_stats()

    tearDown = setUp

    @staticmethod
    def _resp(status, body=None, headers=None):
        r = MagicMock()
        r.status_code = status
        r.headers = headers or {}
        r.json.return_value = body or {}
        return r

    @patch("listenbrainz_utils.time.sleep")
    def test_busy_then_hit_is_retried_with_retry_after(self, mock_sleep):
        with patch.object(self.lb._session, "get", side_effect=[
            self._resp(503, headers={"Retry-After": "3"}),
            self._resp(200, {"recordings": [{"id": "rec-1"}]}),
        ]) as mock_get:
            self.assertEqual(self.lb._lookup_mbid("Black Sabbath", "Snowblind"), "rec-1")
        self.assertEqual(mock_get.call_count, 2)
        self.assertIn(3, [c.args[0] for c in mock_sleep.call_args_list])
        self.assertEqual(self.lb._mb_cache, {("black sabbath", "snowblind"): "rec-1"})

    @patch("listenbrainz_utils.time.sleep")
    def test_unreachable_is_not_cached_and_is_counted(self, _sleep):
        with patch.object(self.lb._session, "get", return_value=self._resp(503)) as mock_get:
            self.assertIsNone(self.lb._lookup_mbid("A", "T"))
        self.assertEqual(mock_get.call_count, self.lb.MB_MAX_ATTEMPTS)
        self.assertEqual(self.lb._mb_cache, {})
        self.assertEqual(self.lb.mb_stats["unreachable"], 1)

    @patch("listenbrainz_utils.time.sleep")
    def test_genuine_miss_is_cached_after_both_searches(self, _sleep):
        with patch.object(self.lb._session, "get", return_value=self._resp(200, {"recordings": []})) as mock_get:
            self.assertEqual(self.lb._lookup_mbid("A", "T"), "")
        self.assertEqual(mock_get.call_count, 2)  # strict + loose query
        self.assertEqual(self.lb._mb_cache, {("a", "t"): ""})

    @patch("listenbrainz_utils.time.sleep")
    def test_circuit_breaker_pauses_lookups(self, _sleep):
        with patch.object(self.lb._session, "get", return_value=self._resp(503)) as mock_get:
            for _ in range(self.lb.MB_TRIP_AFTER):
                self.lb._mb_search("q")
            tripped_calls = mock_get.call_count
            self.assertIsNone(self.lb._mb_search("q"))
        self.assertEqual(mock_get.call_count, tripped_calls)  # no network while paused
        self.assertGreater(self.lb._mb_down_until, 0)

    @patch("listenbrainz_utils.time.sleep")
    def test_busy_answers_widen_the_gap_and_hits_narrow_it(self, mock_sleep):
        with patch.object(self.lb._session, "get", side_effect=[
            self._resp(503), self._resp(503), self._resp(200, {"recordings": [{"id": "rec-1"}]}),
        ]):
            self.assertEqual(self.lb._mb_search("q"), [{"id": "rec-1"}])
        self.assertEqual(self.lb._mb_interval, 2 * self.lb.MB_RATE_LIMIT, "1 s, doubled twice, halved once")
        waits = [c.args[0] for c in mock_sleep.call_args_list]
        self.assertTrue(any(w > 3 * self.lb.MB_RATE_LIMIT for w in waits), "the gap before the third try is 4 s")
        self.lb._mb_interval = self.lb.MB_MAX_INTERVAL
        with patch.object(self.lb._session, "get", return_value=self._resp(503)):
            self.lb._mb_search("q")
        self.assertEqual(self.lb._mb_interval, self.lb.MB_MAX_INTERVAL, "never wider than the cap")

    @staticmethod
    def _rec(mbid, title, artist):
        return {"id": mbid, "title": title, "artist-credit": [{"name": artist, "artist": {"name": artist}}]}

    @patch("listenbrainz_utils.time.sleep")
    def test_channel_name_as_artist_is_matched_by_title_and_spelling(self, _sleep):
        """'MUDDYWATERSVEVO - Mannish Boy': the YouTube channel stands in for the artist."""
        empty = self._resp(200, {"recordings": []})
        by_title = self._resp(200, {"recordings": [
            self._rec("cover", "Mannish Boy", "Some Tribute Band"),
            self._rec("muddy", "Mannish Boy", "Muddy Waters"),
            self._rec("other", "Mannish Boy Blues", "Muddy Waters"),
        ]})
        # strict, loose, then "MUDDYWATERS" as the artist (nothing), then the title alone
        with patch.object(self.lb._session, "get", side_effect=[empty, empty, empty, by_title]) as mock_get:
            self.assertEqual(self.lb._lookup_mbid("MUDDYWATERSVEVO", "Mannish Boy"), "muddy")
        queries = [c.kwargs["params"]["query"] for c in mock_get.call_args_list]
        self.assertEqual(queries[2], 'recording:"Mannish Boy" AND artist:"MUDDYWATERS" AND NOT secondarytype:live')
        self.assertEqual(queries[3], 'recording:"Mannish Boy" AND NOT secondarytype:live')
        self.assertEqual(self.lb._mb_cache[("muddywatersvevo", "mannish boy")], "muddy")

    @patch("listenbrainz_utils.time.sleep")
    def test_channel_suffix_is_stripped_before_the_title_only_search(self, _sleep):
        """'Queen Official': the covers fill a title-only page, so 'Queen' is tried as the artist first."""
        self.assertEqual(self.lb._channel_artist("Queen Official"), "Queen")
        self.assertEqual(self.lb._channel_artist("MUDDYWATERSVEVO"), "MUDDYWATERS")
        self.assertEqual(self.lb._channel_artist("trebusckar"), "")
        empty = self._resp(200, {"recordings": []})
        queen = self._resp(200, {"recordings": [self._rec("queen", "Another One Bites the Dust", "Queen")]})
        with patch.object(self.lb._session, "get", side_effect=[empty, empty, queen]) as mock_get:
            self.assertEqual(self.lb._lookup_mbid("Queen Official", "Another One Bites The Dust"), "queen")
        self.assertEqual(mock_get.call_args.kwargs["params"]["query"],
                         'recording:"Another One Bites The Dust" AND artist:"Queen" AND NOT secondarytype:live')

    @patch("listenbrainz_utils.time.sleep")
    def test_channel_fallback_only_for_channel_like_names(self, _sleep):
        self.assertTrue(self.lb._looks_like_channel("MUDDYWATERSVEVO"))
        self.assertTrue(self.lb._looks_like_channel("Queen Official"))
        self.assertTrue(self.lb._looks_like_channel("trebusckar"))
        for name in ("KEXP", "Dior", "Black Sabbath", "A", "Tom Waits", ""):
            self.assertFalse(self.lb._looks_like_channel(name), name)
        empty = self._resp(200, {"recordings": []})
        # A short channel name such as KEXP never matches an artist by spelling: two searches, as before.
        with patch.object(self.lb._session, "get", return_value=empty) as mock_get:
            self.assertEqual(self.lb._lookup_mbid("KEXP", "Old Devils"), "")
        self.assertEqual(mock_get.call_count, 2)
        # A long channel name whose title search finds no artist spelled inside it is still a miss.
        by_title = self._resp(200, {"recordings": [self._rec("x", "Old Devils", "William Elliott Whitmore")]})
        with patch.object(self.lb._session, "get", side_effect=[empty, empty, by_title]):
            self.assertEqual(self.lb._lookup_mbid("somechannelname", "Old Devils"), "")

    @patch("listenbrainz_utils.time.sleep")
    def test_loose_fallback_rejects_other_songs_and_covers(self, _sleep):
        strict_empty = self._resp(200, {"recordings": []})
        loose = self._resp(200, {"recordings": [
            self._rec("cover", "Snowblind", "Some Tribute Band"),
            self._rec("other", "Snowblind Friend", "Black Sabbath"),
        ]})
        with patch.object(self.lb._session, "get", side_effect=[strict_empty, loose]):
            self.assertEqual(self.lb._lookup_mbid("Black Sabbath", "Snowblind"), "")

    @patch("listenbrainz_utils.time.sleep")
    def test_loose_fallback_accepts_exact_song_ignoring_qualifiers(self, _sleep):
        strict_empty = self._resp(200, {"recordings": []})
        loose = self._resp(200, {"recordings": [
            self._rec("cover", "Snowblind", "Some Tribute Band"),
            self._rec("real", "Snowblind (2009 Remaster)", "Black Sabbath"),
        ]})
        with patch.object(self.lb._session, "get", side_effect=[strict_empty, loose]):
            self.assertEqual(self.lb._lookup_mbid("Black Sabbath", "Snowblind"), "real")

    @patch("listenbrainz_utils.time.sleep")
    def test_strict_search_prefers_exact_title_over_first_hit(self, _sleep):
        strict = self._resp(200, {"recordings": [
            self._rec("other", "Snowblind Friend", "Black Sabbath"),
            self._rec("real", "Snowblind", "Black Sabbath"),
        ]})
        with patch.object(self.lb._session, "get", return_value=strict) as mock_get:
            self.assertEqual(self.lb._lookup_mbid("Black Sabbath", "Snowblind"), "real")
        self.assertEqual(mock_get.call_count, 1)

    def test_cache_file_keeps_only_hits(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "mb_cache.json")
            with open(path, "w") as fh:
                json.dump({"a\x1fhit": "rec-1", "a\x1fpoisoned-by-503": ""}, fh)
            self.lb._load_mb_cache(path)
            self.assertEqual(self.lb._mb_cache, {("a", "hit"): "rec-1"})
            self.lb._mb_cache[("a", "miss")] = ""
            self.lb._save_mb_cache(path)
            self.assertEqual(json.load(open(path)), {"a\x1fhit": "rec-1"}, "a miss nobody checked is not kept")

    @patch("listenbrainz_utils.time.sleep")
    def test_a_checked_miss_is_not_asked_again_for_30_days(self, _sleep):
        import json
        nothing = self._resp(200, {"recordings": []})
        with patch.object(self.lb._session, "get", return_value=nothing) as mock_get:
            self.assertEqual(self.lb._lookup_mbid("Dank Tank", "Pokemon Theme"), "")
        searches = mock_get.call_count
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "mb.json")
            self.lb._save_mb_cache(path)
            self.lb._load_mb_cache(path)  # every cycle reloads the file
            with patch.object(self.lb._session, "get") as mock_get:
                self.assertEqual(self.lb._lookup_mbid("Dank Tank", "Pokemon Theme"), "")
            mock_get.assert_not_called()
            self.assertEqual(self.lb.get_plex_mbid_set(), set())
            raw = json.load(open(path))
            key = next(k for k in raw if k.startswith(self.lb.MB_MISS_PREFIX))
            raw[key] -= 31 * 24 * 3600  # the check was 31 days ago
            json.dump(raw, open(path, "w"))
            self.lb._load_mb_cache(path)
            with patch.object(self.lb._session, "get", return_value=nothing) as mock_get:
                self.assertEqual(self.lb._lookup_mbid("Dank Tank", "Pokemon Theme"), "")
            self.assertEqual(mock_get.call_count, searches, "asked again, once")

    @patch("listenbrainz_utils.time.sleep")
    def test_a_miss_older_than_30_days_in_memory_is_asked_again(self, _sleep):
        import time as real_time
        key = ("dank tank", "pokemon theme")
        self.lb._mb_cache[key] = ""
        self.lb._mb_miss_checked[key] = real_time.time() - 31 * 24 * 3600
        hit = self._resp(200, {"recordings": [self._rec("rec-new", "Pokemon Theme", "Dank Tank")]})
        with patch.object(self.lb._session, "get", return_value=hit):
            self.assertEqual(self.lb._lookup_mbid("Dank Tank", "Pokemon Theme"), "rec-new")
        self.assertNotIn(key, self.lb._mb_miss_checked, "a hit is no miss any more")

    @patch("listenbrainz_utils._lb_post")
    def test_unreachable_tracks_are_not_reported_as_unmatched(self, mock_post):
        from listenbrainz_utils import add_tracks_to_lb_playlist
        answers = {"ok": "rec-ok", "miss": "", "down": None}
        unmatched = []
        with patch("listenbrainz_utils._lookup_mbid", side_effect=lambda a, t: answers[t]):
            matched, skipped = add_tracks_to_lb_playlist("pl", "tok", [
                {"artist": "A", "title": "ok"}, {"artist": "A", "title": "miss"}, {"artist": "A", "title": "down"}])
        self.assertEqual((matched, skipped), (1, 2))
        self.assertEqual(unmatched, [])
        mock_post.assert_called_once()
        with patch("listenbrainz_utils._lookup_mbid", side_effect=lambda a, t: answers[t]):
            add_tracks_to_lb_playlist("pl", "tok", [{"artist": "A", "title": "miss"}, {"artist": "A", "title": "down"}],
                                      unmatched_out=unmatched)
        self.assertEqual(unmatched, [{"artist": "A", "title": "miss"}])


class TestPlaylistSyncRectify(unittest.TestCase):
    """sync_playlists_to_lb: file-tag ids first, remove_extra makes Plex the source of truth, dry_run only reports."""

    PLEX = [{"title": "Metal", "items": [
        {"title": "Snowblind", "artist": "Black Sabbath", "mbid": "rec-snow"},     # in LB already
        {"title": "Orion", "artist": "Metallica", "mbid": "rec-orion"},            # missing from LB
        {"title": "Untagged", "artist": "Someone", "mbid": ""},                    # resolved by name
        {"title": "Joey Risdon - The Show Never Ends", "artist": "HRco045", "mbid": ""},  # uploader as artist: unidentified
    ]}]
    LB = [
        {"title": "Snowblind", "creator": "Black Sabbath", "mbid": "rec-snow", "index": 0, "album": "", "duration": None},
        {"title": "Snowblind", "creator": "Tribute Band", "mbid": "rec-cover", "index": 1, "album": "", "duration": None},
        {"title": "Untagged", "creator": "Someone", "mbid": "rec-untagged", "index": 2, "album": "", "duration": None},
        {"title": "Gone From Plex", "creator": "X", "mbid": "rec-gone", "index": 3, "album": "", "duration": None},
        {"title": "The Show Never Ends", "creator": "Joey Risdon", "mbid": "rec-show", "index": 4, "album": "", "duration": None},
    ]

    def _run(self, plex=None, existing=({"title": "Metal", "mbid": "pl-1"},), **kwargs):
        import listenbrainz_utils as lb
        lb._mb_cache.clear()
        with patch("listenbrainz_utils._load_plex_playlists", return_value=[dict(p, items=[dict(i) for i in p["items"]]) for p in plex or self.PLEX]), \
             patch("listenbrainz_utils._load_json_playlists", return_value=[]), \
             patch("listenbrainz_utils.get_lb_playlists", return_value=list(existing)), \
             patch("listenbrainz_utils.get_lb_playlist_tracks", return_value=[dict(t) for t in self.LB]) as get_tracks, \
             patch("listenbrainz_utils._lookup_mbid", side_effect=lambda a, t: {"Untagged": "rec-untagged"}.get(t, "")) as lookup, \
             patch("listenbrainz_utils.add_tracks_to_lb_playlist", return_value=(1, 0)) as add, \
             patch("listenbrainz_utils.remove_track_from_lb_playlist") as remove, \
             patch("listenbrainz_utils.time.sleep"):
            summary = lb.sync_playlists_to_lb(MagicMock(), "", "tok", "user", **kwargs)
        return summary, add, remove, lookup, get_tracks

    def test_additive_default_never_removes(self):
        summary, add, remove, lookup, _ = self._run()
        add.assert_called_once()
        self.assertEqual([t["title"] for t in add.call_args.args[2]], ["Orion", "Joey Risdon - The Show Never Ends"])
        remove.assert_not_called()
        self.assertEqual(lookup.call_count, 2)  # only the two tracks without a file tag needed a name lookup
        self.assertEqual((summary["added"], summary["removed"], summary["unidentified"]), (1, 0, 1))

    def test_remove_extra_drops_cover_and_gone_tracks_highest_index_first(self):
        summary, add, remove, _, get_tracks = self._run(remove_extra=True)
        get_tracks.assert_called_once_with("pl-1", "tok", fetch_metadata=True)
        # index 4 (Joey Risdon) is kept: it is probably the unidentified 'HRco045 - Joey Risdon - ...' Plex file
        self.assertEqual([c.args[2] for c in remove.call_args_list], [3, 1])
        add.assert_called_once()
        self.assertEqual((summary["added"], summary["removed"]), (1, 2))

    def test_dry_run_changes_nothing(self):
        summary, add, remove, _, _ = self._run(remove_extra=True, dry_run=True)
        add.assert_not_called()
        remove.assert_not_called()
        self.assertEqual((summary["added"], summary["removed"], summary["updated"]), (1, 2, 1))

    def _read(self, playlist, unread=()):
        """The playlist as _load_plex_playlists returns it: every file read, except the titles in unread."""
        return dict(playlist, items=[dict(i, tag_read=i["title"] not in unread) for i in playlist["items"]])

    def test_no_removal_from_a_playlist_with_a_file_that_could_not_be_read(self):
        every = [i["title"] for i in self.PLEX[0]["items"]]
        for unread in (every, ["Untagged"]):
            summary, add, remove, _, _ = self._run(plex=[self._read(self.PLEX[0], unread)], remove_extra=True)
            remove.assert_not_called()
            add.assert_called_once()
            self.assertEqual((summary["removed"], summary["removal_blocked"]), (0, 1), unread)
        summary, _, remove, _, _ = self._run(plex=[self._read(self.PLEX[0])], remove_extra=True)
        self.assertEqual((summary["removed"], summary["removal_blocked"]), (2, 0),
                         "a file that was read and has no id blocks nothing")

    def test_an_unreadable_playlist_does_not_hold_the_others_back(self):
        """On 20/12/2026 the 439 MP3 chapters of an audiobook playlist outside MUSIC_PATH blocked every removal."""
        audiobook = {"title": "Dune 1", "items": [
            {"title": "Chapter 1", "artist": "Frank Herbert", "mbid": "", "tag_read": False}]}
        summary, _, remove, _, get_tracks = self._run(
            plex=[audiobook, self._read(self.PLEX[0])], remove_extra=True,
            existing=[{"title": "Dune 1", "mbid": "pl-dune"}, {"title": "Metal", "mbid": "pl-1"}])
        self.assertEqual([(c.args[0], c.args[2]) for c in remove.call_args_list], [("pl-1", 3), ("pl-1", 1)])
        self.assertEqual((summary["removed"], summary["removal_blocked"]), (2, 1))
        self.assertEqual([(c.args[0], c.kwargs["fetch_metadata"]) for c in get_tracks.call_args_list],
                         [("pl-dune", False), ("pl-1", True)], "names are only asked for where something may go")

    def test_playlists_that_are_never_synced_are_not_read(self):
        import listenbrainz_utils as lb

        def playlist(title):
            pl = MagicMock(title=title)
            pl.items.return_value = []
            return pl

        metal, dune, weekly = playlist("Metal"), playlist("Dune 1"), playlist("Discover Weekly")
        plex = MagicMock()
        plex.playlists.return_value = [metal, dune, weekly]
        with patch.dict(os.environ, {"LB_EXCLUDE_PLAYLISTS": "dune 1"}):
            lb._load_plex_playlists(plex, "/music", "")
        metal.items.assert_called_once()
        dune.items.assert_not_called()
        weekly.items.assert_not_called()

    def test_only_filters_playlists(self):
        summary, add, _, _, _ = self._run(only={"Other"})
        add.assert_not_called()
        self.assertEqual(summary["updated"], 0)

    def test_typographic_punctuation_does_not_break_protection(self):
        """'Ramones - Surfin’ Bird' on ListenBrainz is the unidentified Plex file 'Ramones - "Surfin' Bird" - Rocket to Russia'."""
        import listenbrainz_utils as lb
        self.assertEqual(lb._normalize("Surfin’ Bird"), lb._normalize("Surfin' Bird"))
        self.assertEqual(lb._normalize("A+E Dept"), lb._normalize("A&E Dept"))
        self.assertEqual(lb._normalize("AC/DC"), "acdc")
        keeper = lb._protected_by_unidentified({"creator": "Ramones", "title": "Surfin’ Bird"},
                                               [{"artist": "Ramones", "title": "Ramones - \"Surfin' Bird\" - Rocket to Russia"}])
        self.assertIsNotNone(keeper)

    def test_merge_takes_file_id_over_json_entry(self):
        from listenbrainz_utils import _merge_playlists
        merged = _merge_playlists([{"title": "P", "items": [{"title": "T", "artist": "A"}]}],
                                  [{"title": "P", "items": [{"title": "T", "artist": "A", "mbid": "rec-1"}]}])
        self.assertEqual(merged, [{"title": "P", "items": [{"title": "T", "artist": "A", "mbid": "rec-1"}]}])

    def test_plex_paths_are_mapped_and_tags_read(self):
        import listenbrainz_utils as lb
        track = MagicMock(type="track", title="Orion", grandparentTitle="Metallica")
        track.media = [MagicMock(parts=[MagicMock(file="/Volume3/Archive/Music/Metal/Metallica/MOP/Metallica - Orion.flac")])]
        pl = MagicMock(title="Metal"); pl.items.return_value = [track]
        plex = MagicMock(); plex.playlists.return_value = [pl]
        with patch("plex_utils._read_file_mbid", return_value="rec-orion") as read, \
             patch("listenbrainz_utils.os.path.isfile", return_value=True):
            out = lb._load_plex_playlists(plex, "/music", "/Volume3/Archive/Music")
        read.assert_called_once_with("/music/Metal/Metallica/MOP/Metallica - Orion.flac")
        self.assertEqual(out, [{"title": "Metal", "items": [{"title": "Orion", "artist": "Metallica", "mbid": "rec-orion",
                                                            "file": "/Volume3/Archive/Music/Metal/Metallica/MOP/Metallica - Orion.flac",
                                                            "local": "/music/Metal/Metallica/MOP/Metallica - Orion.flac",
                                                            "tag_read": True, "rating_key": track.ratingKey}]}])


class TestListenBrainzReplacements(unittest.TestCase):

    def _history_item(self, ts, title):
        from datetime import datetime

        return MagicMock(originalTitle=None, grandparentTitle="Artist", parentTitle="",
                         title=title, viewedAt=datetime.fromtimestamp(ts))

    @patch("listenbrainz_utils.save_sync_state")
    @patch("listenbrainz_utils._lb_post")
    def test_listens_sent_oldest_first_and_timestamp_advances(self, mock_post, _save):
        from listenbrainz_utils import _sync_listens

        mock_post.return_value = MagicMock(status_code=200)
        section = MagicMock()
        section.history.return_value = [self._history_item(2000000000, "B"), self._history_item(1900000000, "A")]
        state = {"lb_last_listen_timestamp": 0}

        _sync_listens([section], "token", state)

        payload = mock_post.call_args[0][2]["payload"]
        self.assertEqual([p["track_metadata"]["track_name"] for p in payload], ["A", "B"])
        self.assertNotIn("release_name", payload[0]["track_metadata"])
        self.assertEqual(state["lb_last_listen_timestamp"], 2000000000)

    @patch("listenbrainz_utils.save_sync_state")
    @patch("listenbrainz_utils._lb_post")
    def test_timestamp_kept_when_submission_fails(self, mock_post, _save):
        from listenbrainz_utils import _sync_listens

        mock_post.return_value.raise_for_status.side_effect = Exception("503")
        section = MagicMock()
        section.history.return_value = [self._history_item(2000000000, "A")]
        state = {"lb_last_listen_timestamp": 5}

        with self.assertRaises(Exception):
            _sync_listens([section], "token", state)
        self.assertEqual(state["lb_last_listen_timestamp"], 5)

    @patch("listenbrainz_utils.save_sync_state")
    @patch("listenbrainz_utils.load_sync_state", return_value={"recommendation_history": {}})
    @patch("listenbrainz_utils.get_lb_playlist_tracks")
    @patch("listenbrainz_utils._lb_request")
    def test_discover_uses_newest_weekly_exploration(self, mock_get, mock_tracks, _load, _save):
        from listenbrainz_utils import generate_lb_discover_weekly

        def playlist(mbid, patch_name, date):
            return {"playlist": {
                "identifier": f"https://listenbrainz.org/playlist/{mbid}", "date": date,
                "extension": {"https://musicbrainz.org/doc/jspf#playlist": {
                    "additional_metadata": {"algorithm_metadata": {"source_patch": patch_name}}}}}}

        mock_get.return_value.json.return_value = {"playlists": [
            playlist("jams", "weekly-jams", "2026-12-07"),
            playlist("old", "weekly-exploration", "2026-11-30"),
            playlist("new", "weekly-exploration", "2026-12-07"),
        ]}
        mock_tracks.return_value = [{"title": "T", "creator": "A", "album": "Al", "duration": 10.0,
                                     "mbid": "rec-1", "artist_mbid": "art-1", "release_mbid": "rel-1"}]

        result = generate_lb_discover_weekly("user", "token")

        mock_tracks.assert_called_once_with("new", "token", fetch_metadata=True)
        # The MusicBrainz ids travel with the track so the download gets tagged with them.
        self.assertEqual(result, [{"title": "T", "artist": "A", "album": "Al", "duration": 10.0,
                                   "mbid": "rec-1", "artist_mbid": "art-1", "release_mbid": "rel-1"}])

    @patch("listenbrainz_utils.save_sync_state")
    @patch("listenbrainz_utils.load_sync_state")
    @patch("listenbrainz_utils._release_tracks")
    @patch("listenbrainz_utils._lb_request")
    def test_release_radar_skips_cooled_down_releases_before_counting(self, mock_get, mock_release_tracks, mock_load, _save):
        import time
        from listenbrainz_utils import generate_lb_release_radar

        mock_get.return_value.json.return_value = {"payload": {"releases": [
            {"release_mbid": "old", "release_group_primary_type": "Album", "confidence": 9, "release_name": "Old"},
            {"release_mbid": "new", "release_group_primary_type": "Single", "confidence": 1, "release_name": "New"},
            {"release_mbid": "live", "release_group_primary_type": "Other", "confidence": 5, "release_name": "X"},
        ]}}
        mock_release_tracks.side_effect = lambda r: [{"title": f"{r['release_mbid']} {i}", "artist": "A"} for i in range(3)]
        mock_load.return_value = {"recommendation_history": {f"a:old {i}": int(time.time()) for i in range(3)}}

        result = generate_lb_release_radar("user", "token", max_tracks=2)

        self.assertEqual([t["title"] for t in result], ["new 0", "new 1"])
        self.assertEqual([c.args[0]["release_mbid"] for c in mock_release_tracks.call_args_list], ["old", "new"])

    @patch("listenbrainz_utils.save_sync_state")
    @patch("listenbrainz_utils.load_sync_state", return_value={})
    @patch("listenbrainz_utils._release_tracks")
    @patch("listenbrainz_utils._lb_request")
    def test_release_radar_skips_live_releases_and_live_tracks(self, mock_get, mock_release_tracks, _load, _save):
        """A live album (secondary type Live, or a live title) is not a release to discover."""
        from listenbrainz_utils import generate_lb_release_radar

        mock_get.return_value.json.return_value = {"payload": {"releases": [
            {"release_mbid": "bttb", "release_group_primary_type": "Album", "confidence": 20,
             "release_group_secondary_type": "Live", "release_name": "Back to the Beginning",
             "artist_credit_name": "Ozzy Osbourne & Black Sabbath"},
            {"release_mbid": "wembley", "release_group_primary_type": "Album", "confidence": 15,
             "release_group_secondary_type": None, "release_name": "Live at Wembley 1992"},
            {"release_mbid": "studio", "release_group_primary_type": "Album", "confidence": 1,
             "release_group_secondary_type": None, "release_name": "Patient Number 9"},
        ]}}
        mock_release_tracks.return_value = [
            {"title": "Patient Number 9", "artist": "Ozzy Osbourne"},
            {"title": "Crazy Train (Live from Back to the Beginning)", "artist": "Ozzy Osbourne"},
            {"title": "Live Wire", "artist": "Ozzy Osbourne"},  # a studio song that merely contains the word
        ]

        result = generate_lb_release_radar("user", "token", max_tracks=10)

        self.assertEqual([c.args[0]["release_mbid"] for c in mock_release_tracks.call_args_list], ["studio"])
        self.assertEqual([t["title"] for t in result], ["Patient Number 9", "Live Wire"])

    def test_is_live_release_accepts_list_or_string_secondary_types(self):
        from listenbrainz_utils import _is_live_release

        self.assertTrue(_is_live_release({"release_group_secondary_type": ["Compilation", "Live"], "release_name": "X"}))
        self.assertTrue(_is_live_release({"release_group_secondary_type": "live", "release_name": "X"}))
        self.assertFalse(_is_live_release({"release_group_secondary_type": "Compilation", "release_name": "Greatest Hits"}))
        self.assertFalse(_is_live_release({"release_group_secondary_type": None, "release_name": "Live and Let Die"}))

    def test_is_live_release_name(self):
        from listenbrainz_utils import _is_live_release_name

        for name in ("Live at Wembley 1992", "Live in Texas", "Live!", "Live 2019", "MTV Unplugged",
                     "Live", "Live: Rock in Rio", "Orion (Live in Turin 2018)"):
            self.assertTrue(_is_live_release_name(name, "Metallica"), name)
        for name in ("Live Through This", "Live Wire", "Live and Let Die", "Alive 2007",
                     "Back to the Beginning", "Master of Puppets", ""):
            self.assertFalse(_is_live_release_name(name, "Hole"), name)

    @patch("listenbrainz_utils.save_sync_state")
    @patch("listenbrainz_utils.load_sync_state", return_value={})
    @patch("listenbrainz_utils.get_lb_playlist_tracks")
    @patch("listenbrainz_utils._lb_request")
    def test_discover_weekly_drops_live_recordings(self, mock_get, mock_tracks, _load, _save):
        from listenbrainz_utils import generate_lb_discover_weekly

        ext = "https://musicbrainz.org/doc/jspf#playlist"
        mock_get.return_value.json.return_value = {"playlists": [{"playlist": {
            "identifier": "https://listenbrainz.org/playlist/p1", "date": "2026-12-07",
            "extension": {ext: {"additional_metadata": {"algorithm_metadata": {"source_patch": "weekly-exploration"}}}},
        }}]}
        mock_tracks.return_value = [
            {"title": "Orion (Live in Turin 2018)", "creator": "Metallica", "album": "L", "duration": 1},
            {"title": "Orion", "creator": "Metallica", "album": "Master of Puppets", "duration": 1},
        ]

        result = generate_lb_discover_weekly("user", "token")

        self.assertEqual([t["title"] for t in result], ["Orion"])


if __name__ == "__main__":
    unittest.main()

class TestLiveRecordingRecovery(unittest.TestCase):
    """M16 in the Plex -> ListenBrainz sync: a live recording stands for its studio track, then its file goes."""

    def setUp(self):
        import listenbrainz_utils as lb
        self.lb = lb
        lb._mb_cache.clear()

    def test_studio_title(self):
        cases = {
            "Orion (Turin, Italy - February 10, 2018)": "Orion",
            "One - Live at Wembley 1992": "One",
            "Metallica: Orion (Live)": "Orion",
            "Enter Sandman (Live in Moscow 1991)": "Enter Sandman",
            "Metallica - Orion - Live @ Wacken 2019": "Orion",
            "Whiplash live at Donington 1985": "Whiplash",
            "Live and Let Die": "Live and Let Die",
            "Live Wire": "Live Wire",
            "Orion": "Orion",
        }
        for title, expected in cases.items():
            self.assertEqual(self.lb._studio_title(title, "Metallica"), expected, title)
        self.assertTrue(self.lb._live_qualified("One - Live at Wembley 1992", "Metallica"))
        for plain in ("Live and Let Die", "Live Wire", "Orion"):
            self.assertFalse(self.lb._live_qualified(plain, "Metallica"), plain)

    @staticmethod
    def _rec(rid, title, secondary=(), disambiguation="", releases=True):
        rec = {"id": rid, "title": title, "disambiguation": disambiguation,
               "artist-credit": [{"name": "Metallica", "artist": {"name": "Metallica"}}]}
        if releases:
            rec["releases"] = [{"release-group": {"primary-type": "Album", "secondary-types": list(secondary)}}]
        return rec

    def test_pick_recording_prefers_studio_and_studio_only_refuses_live(self):
        live = self._rec("rec-live", "Orion", secondary=["Live"])
        studio = self._rec("rec-studio", "Orion")
        titled = self._rec("rec-titled", "Orion (live)", releases=False)
        self.assertTrue(self.lb._is_live_recording(live, "Orion"))
        self.assertTrue(self.lb._is_live_recording(titled, "Orion"))
        self.assertFalse(self.lb._is_live_recording(studio, "Orion"))
        self.assertFalse(self.lb._is_live_recording(self._rec("x", "Live Wire"), "Live Wire"))
        self.assertEqual(self.lb._pick_recording([live, studio], "Metallica", "Orion", exact_only=True), "rec-studio")
        self.assertEqual(self.lb._pick_recording([live], "Metallica", "Orion", exact_only=True), "rec-live")
        self.assertEqual(self.lb._pick_recording([live], "Metallica", "Orion", exact_only=True, studio_only=True), "")

    RECS = [  # what MusicBrainz returns for Orion by Metallica, in its own order
        {"id": "demo", "title": "Orion", "disambiguation": "1985-07 Master of Puppets demo",
         "releases": [{"status": "Official", "release-group": {"primary-type": "Album", "secondary-types": ["Compilation"]}}]},
        {"id": "album", "title": "Orion", "disambiguation": "",
         "releases": [{"status": "Official", "release-group": {"primary-type": "Album", "secondary-types": []}}]},
        {"id": "bootleg", "title": "Orion", "disambiguation": "bootleg edited version",
         "releases": [{"status": "Official", "release-group": {"primary-type": "Album", "secondary-types": ["Compilation"]}}]},
        {"id": "instrumental", "title": "Orion (instrumental)", "disambiguation": "",
         "releases": [{"status": "Official", "release-group": {"primary-type": "Album", "secondary-types": ["Compilation"]}}]},
        {"id": "live", "title": "Orion", "disambiguation": "",
         "releases": [{"status": "Official", "release-group": {"primary-type": "Album", "secondary-types": ["Live"]}}]},
    ]

    def test_plain_album_version_outranks_demos_edits_and_variants(self):
        recs = [dict(r, **{"artist-credit": [{"name": "Metallica", "artist": {"name": "Metallica"}}]}) for r in self.RECS]
        self.assertEqual(self.lb._pick_recording(recs, "Metallica", "Orion", exact_only=True), "album")
        ranks = {r["id"]: self.lb._recording_rank(r, "Orion") for r in recs}
        self.assertGreater(ranks["album"], max(v for k, v in ranks.items() if k != "album"))
        self.assertLess(ranks["instrumental"], ranks["demo"])  # a different title is worse than a demo of this one
        # the sanitizer ranks and picks the same way
        san = TestSanitizerParity._sanitizer(self)
        self.assertEqual({r["id"]: san._recording_rank(r, "Orion") for r in recs}, ranks)
        self.assertEqual(san._pick_recording(recs, "", "Orion")["id"], "album")
        self.assertEqual([san._is_live_recording(r, "Orion") for r in recs], [self.lb._is_live_recording(r, "Orion") for r in recs])

    def test_strict_query_excludes_live_releases_unless_asked_for(self):
        self.assertEqual(self.lb._strict_query("Metallica", "Orion"),
                         'recording:"Orion" AND artist:"Metallica" AND NOT secondarytype:live')
        self.assertEqual(self.lb._strict_query("Metallica", "Orion (Live)"), 'recording:"Orion (Live)" AND artist:"Metallica"')
        self.assertEqual(self.lb._strict_query("AC/DC", "Live Wire"),  # a song called Live Wire still wants its studio recording
                         'recording:"Live Wire" AND artist:"AC/DC" AND NOT secondarytype:live')

    def test_studio_lookup_replaces_cached_concert_id(self):
        self.lb._mb_cache[("metallica", "orion")] = "rec-live"
        live = self._rec("rec-live", "Orion", secondary=["Live"])
        studio = self._rec("rec-studio", "Orion")
        with patch.object(self.lb, "_mb_search", return_value=[live, studio]) as search:
            self.assertEqual(self.lb._lookup_studio_mbid("Metallica", "Orion"), "rec-studio")
            # The concert id is gone from the plain cache, and the studio id is not put there:
            # there it would count as "already in Plex" and never be downloaded.
            self.assertNotIn(("metallica", "orion"), self.lb._mb_cache)
            self.assertNotIn("rec-studio", self.lb.get_plex_mbid_set())
            self.assertEqual(self.lb._lookup_mbid("Metallica", "Orion"), "rec-studio")  # a fresh lookup finds the fix
            # Asked once in its life, not once per cycle.
            calls = search.call_count
            self.assertEqual(self.lb._lookup_studio_mbid("Metallica", "Orion"), "rec-studio")
            self.assertEqual(search.call_count, calls)

    def test_studio_lookup_remembers_a_miss_across_cycles(self):
        with patch.object(self.lb, "_mb_search", return_value=[]) as search:
            self.assertEqual(self.lb._lookup_studio_mbid("KEXP", "Old Devils"), "")
            self.assertEqual(search.call_count, 2)  # strict then loose
            self.assertEqual(self.lb._lookup_studio_mbid("KEXP", "Old Devils"), "")
            self.assertEqual(search.call_count, 2)
        # The miss survives a save/load round trip.
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "mb.json")
            self.lb._save_mb_cache(path)
            self.lb._mb_cache.clear()
            self.lb._load_mb_cache(path)
        with patch.object(self.lb, "_mb_search") as search:
            self.assertEqual(self.lb._lookup_studio_mbid("KEXP", "Old Devils"), "")
            search.assert_not_called()
        self.assertEqual(self.lb.get_plex_mbid_set(), set())

    def test_studio_lookup_unreachable_is_not_remembered(self):
        with patch.object(self.lb, "_mb_search", return_value=None):
            self.assertIsNone(self.lb._lookup_studio_mbid("Metallica", "Orion"))
        self.assertNotIn(self.lb._studio_key("Metallica", "Orion"), self.lb._mb_cache)

    def test_substitute_live_by_title_or_file_name_and_leaves_unresolved_alone(self):
        tracks = [
            {"title": "Orion (Turin, Italy - February 10, 2018)", "artist": "Metallica", "mbid": "rec-live", "file": "/music/a.flac"},
            {"title": "One", "artist": "Metallica", "mbid": "", "file": "/music/Metallica - One (Live at Wembley 1992).flac"},
            {"title": "Fade to Black (Live in Seattle 1989)", "artist": "Metallica", "mbid": "", "file": "/music/c.flac"},
            {"title": "Live Wire", "artist": "AC/DC", "mbid": "rec-wire", "file": "/music/d.flac"},
        ]
        answers = {"Orion": "rec-orion", "One": "rec-one", "Fade to Black": ""}
        with patch.object(self.lb, "_lookup_studio_mbid", side_effect=lambda a, t: answers[t]) as look:
            out, replaced, unresolved = self.lb._substitute_live(tracks)
        self.assertEqual([c.args for c in look.call_args_list],
                         [("Metallica", "Orion"), ("Metallica", "One"), ("Metallica", "Fade to Black")])
        self.assertEqual([(t["title"], t["mbid"]) for t in out], [("Orion", "rec-orion"), ("One", "rec-one"), ("Live Wire", "rec-wire")])
        self.assertEqual([t["live_title"] for t in replaced], ["Orion (Turin, Italy - February 10, 2018)", "One"])
        self.assertEqual([t["title"] for t in unresolved], ["Fade to Black (Live in Seattle 1989)"])

    def _sync(self, music_dir, lb_tracks, add_result=(1, 0), **kwargs):
        live_file = os.path.join(music_dir, "Metallica - Orion.flac")
        with open(live_file, "wb") as fh:
            fh.write(b"x")
        plex = [{"title": "Metal", "items": [
            {"title": "Orion (Turin, Italy - February 10, 2018)", "artist": "Metallica", "mbid": "", "file": "/music/Metallica - Orion.flac"},
            {"title": "Fade to Black (Live in Seattle 1989)", "artist": "Metallica", "mbid": "", "file": "/music/Metallica - Fade to Black.flac"},
            {"title": "Battery", "artist": "Metallica", "mbid": "rec-battery", "file": "/music/Metallica - Battery.flac"},
        ]}]
        answers = {"Orion": "rec-orion-studio", "Fade to Black": ""}
        with patch("listenbrainz_utils._load_plex_playlists", return_value=plex), \
             patch("listenbrainz_utils._load_json_playlists", return_value=[]), \
             patch("listenbrainz_utils.get_lb_playlists", return_value=[{"title": "Metal", "mbid": "pl-1"}]), \
             patch("listenbrainz_utils.get_lb_playlist_tracks", return_value=[dict(t) for t in lb_tracks]), \
             patch("listenbrainz_utils._lookup_studio_mbid", side_effect=lambda a, t: answers[t]), \
             patch("listenbrainz_utils._lookup_mbid", side_effect=AssertionError("live tracks must not use the plain lookup")), \
             patch("listenbrainz_utils.add_tracks_to_lb_playlist", return_value=add_result) as add, \
             patch("listenbrainz_utils.remove_track_from_lb_playlist") as remove, \
             patch("listenbrainz_utils.time.sleep"):
            summary = self.lb.sync_playlists_to_lb(MagicMock(), "", "tok", "user", music_path=music_dir,
                                                   plex_music_path="/music", **kwargs)
        return summary, add, remove, live_file

    LB = [
        {"title": "Orion", "creator": "Metallica", "mbid": "rec-orion-live", "index": 0, "album": "", "duration": None},
        {"title": "Fade to Black", "creator": "Metallica", "mbid": "rec-fade-live", "index": 1, "album": "", "duration": None},
        {"title": "Battery", "creator": "Metallica", "mbid": "rec-battery", "index": 2, "album": "", "duration": None},
    ]

    def test_rectifier_adds_studio_removes_live_entry_and_deletes_file(self):
        """No Plex id on the track: the file is deleted from disk and its folder reported for a scan."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            summary, add, remove, live_file = self._sync(d, self.LB, remove_extra=True, delete_live=True)
            self.assertEqual([(t["title"], t["mbid"]) for t in add.call_args.args[2]], [("Orion", "rec-orion-studio")])
            # the concert recording of Orion goes; Fade to Black (no studio recording found) is left alone
            self.assertEqual([c.args[2] for c in remove.call_args_list], [0])
            self.assertFalse(os.path.exists(live_file))
        self.assertEqual((summary["live_replaced"], summary["live_deleted"], summary["added"], summary["removed"]), (1, 1, 1, 1))
        self.assertEqual(summary["scan_folders"], ["/music"])

    def test_live_file_is_deleted_through_plex_when_it_has_a_rating_key(self):
        """Run from a desktop without the files: Plex deletes the file, no scan is needed."""
        plex = MagicMock()
        tracks = [{"artist": "Metallica", "live_title": "Orion (Live)", "file": "/music/Metallica - Orion.flac", "rating_key": 42}]
        deleted, folders = self.lb._delete_live_files(tracks, "/nowhere", "/music", False, plex)
        plex.fetchItem.assert_called_once_with(42)
        plex.fetchItem.return_value.delete.assert_called_once_with()
        self.assertEqual((deleted, folders), (1, []))
        # Plex refuses and the file is not reachable: nothing deleted, nothing to scan
        plex.fetchItem.return_value.delete.side_effect = RuntimeError("deletion disabled")
        self.assertEqual(self.lb._delete_live_files(tracks, "/nowhere", "/music", False, plex), (0, []))
        # dry run touches nothing
        plex.reset_mock()
        self.assertEqual(self.lb._delete_live_files(tracks, "/nowhere", "/music", True, plex), (1, []))
        plex.fetchItem.assert_not_called()

    def test_dry_run_and_keep_live_do_not_delete(self):
        import tempfile
        for kwargs in ({"remove_extra": True, "delete_live": True, "dry_run": True}, {"remove_extra": True}):
            with tempfile.TemporaryDirectory() as d:
                summary, add, remove, live_file = self._sync(d, self.LB, **kwargs)
                self.assertTrue(os.path.exists(live_file), kwargs)
                remove.assert_not_called() if kwargs.get("dry_run") else remove.assert_called()
            self.assertEqual(summary["live_replaced"], 1, kwargs)
            self.assertEqual(summary["live_deleted"], 1 if kwargs.get("dry_run") else 0, kwargs)

    def test_file_not_deleted_when_push_failed(self):
        import tempfile
        lb_tracks = [t for t in self.LB if t["title"] != "Orion"]
        with tempfile.TemporaryDirectory() as d:
            summary, _, _, live_file = self._sync(d, lb_tracks, add_result=(0, 0), delete_live=True)
            self.assertTrue(os.path.exists(live_file))
        self.assertEqual(summary["live_deleted"], 0)


class TestTagsThroughPlex(unittest.TestCase):
    """Without the music mounted, a file's id is read from its first bytes served by the Plex server."""

    @staticmethod
    def flac_bytes(mbid):
        import struct
        si = struct.pack(">HH", 4096, 4096) + b"\x00\x00\x00" * 2
        si += ((44100 << 44) | (1 << 41) | (15 << 36) | 441000).to_bytes(8, "big") + b"\x00" * 16
        vendor = b"test"
        comments = [f"MUSICBRAINZ_TRACKID={mbid}".encode(), b"TITLE=Orion"]
        vc = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(comments))
        for c in comments:
            vc += struct.pack("<I", len(c)) + c
        return (b"fLaC" + bytes([0]) + len(si).to_bytes(3, "big") + si
                + bytes([0x84]) + len(vc).to_bytes(3, "big") + vc + b"\xff\xf8" * 100)

    def test_mbid_from_bytes(self):
        import tempfile
        import mutagen.id3
        from mutagen.easyid3 import EasyID3
        import listenbrainz_utils as lb
        data = self.flac_bytes("rec-flac")
        self.assertEqual(lb._mbid_from_bytes(data, ".flac"), ("rec-flac", True))
        self.assertEqual(lb._mbid_from_bytes(data[:60], ".flac"), ("", False))  # tags cut off: fetch more
        fd, path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        try:
            mutagen.id3.ID3().save(path)
            tags = EasyID3(path)
            tags["musicbrainz_trackid"] = "rec-mp3"
            tags.save(path)
            with open(path, "rb") as fh:
                mp3 = fh.read()
        finally:
            os.unlink(path)
        self.assertEqual(lb._mbid_from_bytes(mp3, ".mp3"), ("rec-mp3", True))
        self.assertEqual(lb._mbid_from_bytes(mp3[:20], ".mp3"), ("", False))
        self.assertEqual(lb._mbid_from_bytes(b"\xff\xfb" * 100, ".mp3"), ("", True))  # no ID3 tag at all: no id

    def _plex(self, data, status=206):
        plex = MagicMock()
        plex.url.side_effect = lambda key, includeToken=False: f"http://plex{key}?token"
        plex._session.get.return_value = MagicMock(status_code=status, content=data)
        return plex

    def _track(self, file="/music/Metal/Metallica/MOP/Metallica - Orion.flac", key="/library/parts/7/1/file.flac"):
        part = MagicMock(key=key, size=1234, file=file)
        return MagicMock(media=[MagicMock(parts=[part])], ratingKey=42, title="Orion", grandparentTitle="Metallica", type="track")

    def test_read_via_plex_uses_range_request_and_cache(self):
        import listenbrainz_utils as lb
        plex = self._plex(self.flac_bytes("rec-orion"))
        cache = {}
        self.assertEqual(lb._read_mbid_via_plex(plex, self._track(), cache), ("rec-orion", True))
        self.assertEqual(plex._session.get.call_args.kwargs["headers"], {"Range": "bytes=0-65535"})
        self.assertEqual(cache, {"/library/parts/7/1/file.flac|1234": "rec-orion"})
        plex._session.get.reset_mock()
        self.assertEqual(lb._read_mbid_via_plex(plex, self._track(), cache), ("rec-orion", True))
        plex._session.get.assert_not_called()  # second time from the cache
        # Plex refuses to serve the file: not read, nothing cached
        denied = self._plex(b"", status=403)
        self.assertEqual(lb._read_mbid_via_plex(denied, self._track(key="/library/parts/8/1/file.flac"), cache), ("", False))
        self.assertNotIn("/library/parts/8/1/file.flac|1234", cache)

    def test_an_mp3_through_plex_is_unread_not_without_id(self):
        """Plex serves an MP3 from its first audio frame, without the ID3 tag that holds the id."""
        import listenbrainz_utils as lb
        plex = self._plex(b"\xff\xfb\x94" + b"\x00" * 65533)
        cache = {}
        mp3 = self._track(file="/music/Metal/ACDC/Back In Black/ACDC - Hells Bells.mp3",
                          key="/library/parts/9/1/file.mp3")
        self.assertEqual(lb._read_mbid_via_plex(plex, mp3, cache), ("", False))
        self.assertEqual(cache, {}, "not remembered as a file without an id")
        self.assertEqual(plex._session.get.call_count, 1, "no bigger ranges fetched for it")

    def test_load_plex_playlists_falls_back_to_plex_and_persists_cache(self):
        import tempfile
        import listenbrainz_utils as lb
        plex = self._plex(self.flac_bytes("rec-orion"))
        playlist = MagicMock(title="Metal")
        playlist.items.return_value = [self._track()]
        other = MagicMock(title="Jazz")
        plex.playlists.return_value = [playlist, other]
        with tempfile.TemporaryDirectory() as d:
            cache_file = os.path.join(d, "plex_tags.json")
            out = lb._load_plex_playlists(plex, "/nowhere", "/music", cache_file, only={"Metal"})
            self.assertTrue(os.path.isfile(cache_file))
        other.items.assert_not_called()  # playlists outside --playlist are not read
        self.assertEqual([(t["mbid"], t["tag_read"], t["local"]) for t in out[0]["items"]], [("rec-orion", True, "")])
        self.assertEqual((lb.plex_load_stats["read"], lb.plex_load_stats["tagged"], lb.plex_load_stats["unreachable"]), (1, 1, 0))


class TestScanPlexFolders(unittest.TestCase):
    def test_libraries_matched_against_plex_side_folders(self):
        import plex_utils
        metal = MagicMock(type="artist", title="Metal", locations=["/music/Metal"])
        root = MagicMock(type="artist", title="All", locations=["/music"])
        other = MagicMock(type="artist", title="Jazz", locations=["/music/Jazz"])
        plex = MagicMock()
        plex.library.sections.return_value = [metal, root, other]
        with patch.dict(os.environ, {"PLEX_SCAN_LIBRARIES": ""}):
            scanned = plex_utils.scan_plex_folders(plex, ["/music/Metal/Metallica/MOP"])
        metal.update.assert_called_once_with(path="/music/Metal/Metallica/MOP")
        root.update.assert_called_once_with(path="/music/Metal/Metallica/MOP")
        other.update.assert_not_called()
        self.assertEqual(len(scanned), 2)
        self.assertEqual(plex_utils.scan_plex_folders(plex, []), [])


class TestEnsureMbidTagRefusesLiveFile(unittest.TestCase):
    class FakeAudio(dict):
        saved = False

        def save(self):
            self.saved = True

    @patch("plex_utils.os.path.isfile", return_value=True)
    @patch("plex_utils.register_file_mbid")
    def test_live_title_is_not_given_the_studio_id(self, register, _isfile):
        import plex_utils
        audio = self.FakeAudio({"title": ["Metallica: Orion (Turin, Italy - February 10, 2018)"]})
        with patch("plex_utils.mutagen.File", return_value=audio):
            self.assertFalse(plex_utils.ensure_mbid_tag("/m/Metallica - Orion.flac", {"musicbrainz_trackid": "rec-orion"}, "Orion"))
        self.assertFalse(audio.saved)
        register.assert_not_called()
        clean = self.FakeAudio({"title": ["Orion"]})
        with patch("plex_utils.mutagen.File", return_value=clean):
            self.assertTrue(plex_utils.ensure_mbid_tag("/m/Metallica - Orion.flac", {"musicbrainz_trackid": "rec-orion"}, "Orion"))
        self.assertEqual(clean["musicbrainz_trackid"], "rec-orion")


class TestLovedTracksUseFileIds(unittest.TestCase):
    """4-5 star tracks are loved by the id in their file tags; Plex's names are only a fallback."""

    def setUp(self):
        import listenbrainz_utils as lb
        self.lb = lb
        lb._mb_cache.clear()

    def _track(self, artist, title, rating=10.0):
        t = MagicMock()
        t.userRating = rating
        t.originalTitle = None
        t.grandparentTitle = artist
        t.title = title
        return t

    def test_file_id_wins_over_stale_plex_names(self):
        section = MagicMock()
        section.searchTracks.return_value = [self._track("JettKuso", "What REALLY Happened To ZOIDS?"),
                                             self._track("MUDDYWATERSVEVO", "Mannish Boy"),
                                             self._track("Ghost", "Gone")]
        ids = {"What REALLY Happened To ZOIDS?": ("rec-choci", True), "Mannish Boy": ("", True), "Gone": ("", False)}
        state = {}
        with patch.object(self.lb, "_track_file_mbid", side_effect=lambda plex, t, *a: ids[t.title] + ("", "")), \
             patch.object(self.lb, "_lookup_mbid", side_effect=lambda a, t: {"Mannish Boy": "rec-muddy", "Gone": ""}[t]) as look, \
             patch.object(self.lb, "_lb_post", return_value=MagicMock(ok=True)) as post, \
             patch.object(self.lb, "_save_tag_cache"):
            self.lb._sync_loved([section], "tok", state, plex=MagicMock(), music_path="/music")
        # The sanitized file's id was used as is: no name lookup for the stale Plex title.
        self.assertEqual([c.args[1] for c in look.call_args_list], ["Mannish Boy", "Gone"])
        self.assertEqual([c.args[2]["recording_mbid"] for c in post.call_args_list], ["rec-choci", "rec-muddy"])
        self.assertEqual(sorted(state["lb_loved_hashes"]),
                         sorted(["jettkuso:what really happened to zoids?", "muddywatersvevo:mannish boy"]))

    def test_without_plex_or_music_path_names_are_used_as_before(self):
        section = MagicMock()
        section.searchTracks.return_value = [self._track("Muddy Waters", "Mannish Boy")]
        with patch.object(self.lb, "_track_file_mbid") as read, \
             patch.object(self.lb, "_lookup_mbid", return_value="rec-muddy"), \
             patch.object(self.lb, "_lb_post", return_value=MagicMock(ok=True)) as post:
            self.lb._sync_loved([section], "tok", {})
        read.assert_not_called()
        self.assertEqual(post.call_args.args[2]["recording_mbid"], "rec-muddy")


class TestFillerQualifier(unittest.TestCase):
    """'Song - Mix' and 'Song (Original Mix)' are the plain song; 'Song - Club Mix' is another recording."""

    CASES = ["Take Me Into Your Skin - Mix", "Down Underground - Original Mix", "We're Going To London (Original Mix)",
             "Black Mud [Official Audio]", "Song (Album Version)", "Song - Club Mix", "Song - Radio Edit",
             "Infected Rejected - Infect The Acid Remix", "Song (Live)", "Mix", "Original", "A - B - Mix", "Song (feat. X) (Original Mix)"]

    def test_drop_filler_qualifier(self):
        from listenbrainz_utils import drop_filler_qualifier as d
        self.assertEqual(d("Take Me Into Your Skin - Mix"), "Take Me Into Your Skin")
        self.assertEqual(d("Down Underground - Original Mix"), "Down Underground")
        self.assertEqual(d("We're Going To London (Original Mix)"), "We're Going To London")
        self.assertEqual(d("Black Mud [Official Audio]"), "Black Mud")
        self.assertEqual(d("Song (Album Version)"), "Song")
        self.assertEqual(d("A - B - Mix"), "A - B")
        self.assertEqual(d("Song (feat. X) (Original Mix)"), "Song (feat. X)")
        for same in ("Song - Club Mix", "Song - Radio Edit", "Infected Rejected - Infect The Acid Remix", "Song (Live)",
                     "Mix", "Original", "Song - Trentemøller Remix", ""):
            self.assertEqual(d(same), same, same)

    @patch("listenbrainz_utils.time.sleep")
    def test_lookup_asks_for_the_plain_title(self, _sleep):
        import listenbrainz_utils as lb
        lb._mb_cache.clear()
        rec = {"id": "tmiys", "title": "Take Me Into Your Skin",
               "artist-credit": [{"name": "Trentemøller", "artist": {"name": "Trentemøller"}}]}
        resp = MagicMock(status_code=200, headers={}); resp.json.return_value = {"recordings": [rec]}
        with patch.object(lb._session, "get", return_value=resp) as mock_get:
            self.assertEqual(lb._lookup_mbid("Trentemøller", "Take Me Into Your Skin - Mix"), "tmiys")
        self.assertEqual(mock_get.call_args.kwargs["params"]["query"],
                         'recording:"Take Me Into Your Skin" AND artist:"Trentemøller" AND NOT secondarytype:live')
        self.assertEqual(lb._mb_cache[("trentemøller", "take me into your skin mix")], "tmiys")


class TestQualifiedTitleMatch(unittest.TestCase):
    """A title with qualifiers MusicBrainz does not carry matches the plain recording when the hit explains them."""

    def setUp(self):
        import listenbrainz_utils as lb
        self.lb = lb
        lb._mb_cache.clear()

    @staticmethod
    def _rec(rid, title, disambiguation="", artist="Cypress Hill"):
        return {"id": rid, "title": title, "disambiguation": disambiguation,
                "artist-credit": [{"name": artist, "artist": {"name": artist}}],
                "releases": [{"release-group": {"primary-type": "Album", "secondary-types": []}}]}

    def test_title_candidates(self):
        self.assertEqual(self.lb.title_candidates("Puercos (Pigs) - Spanish Version"),
                         [("Puercos (Pigs) - Spanish Version", []), ("Puercos (Pigs)", ["Spanish Version"]),
                          ("Puercos", ["Spanish Version", "Pigs"])])
        self.assertEqual(self.lb.title_candidates("Highway 49 (feat. Eric Clapton)"),
                         [("Highway 49 (feat. Eric Clapton)", []), ("Highway 49", ["feat. Eric Clapton"])])
        self.assertEqual(self.lb.title_candidates("Orion"), [("Orion", [])])

    def test_qualifier_explained(self):
        puercos = self._rec("p", "Puercos", 'spanish edit of "Pigs", explicit')
        pigs = self._rec("g", "Pigs")
        self.assertTrue(self.lb.qualifier_explained("Pigs", puercos))
        self.assertTrue(self.lb.qualifier_explained("Spanish Version", puercos))
        self.assertTrue(self.lb.qualifier_explained("feat. Mellow Man Ace", pigs))
        self.assertTrue(self.lb.qualifier_explained("Original Mix", pigs))
        self.assertFalse(self.lb.qualifier_explained("Spanish Version", pigs))
        self.assertFalse(self.lb.qualifier_explained("Club Mix", pigs))
        self.assertFalse(self.lb.qualifier_explained("Jah Scoop Remix", pigs))

    def _lookup(self, artist, title, base_hits):
        empty = MagicMock(status_code=200, headers={}); empty.json.return_value = {"recordings": []}
        base = MagicMock(status_code=200, headers={}); base.json.return_value = {"recordings": base_hits}
        with patch("listenbrainz_utils.time.sleep"), \
             patch.object(self.lb._session, "get", side_effect=[empty, empty, base]) as get:
            mbid = self.lb._lookup_mbid(artist, title)
        return mbid, get.call_args.kwargs["params"]["query"]

    def test_spanish_version_matches_the_spanish_recording_only(self):
        puercos = self._rec("puercos", "Puercos", 'spanish edit of "Pigs", explicit')
        mbid, query = self._lookup("Cypress Hill", "Puercos (Pigs) - Spanish Version", [puercos])
        self.assertEqual(mbid, "puercos")
        self.assertEqual(query, 'recording:"Puercos" AND artist:"Cypress Hill" AND NOT secondarytype:live')
        self.lb._mb_cache.clear()
        mbid, _ = self._lookup("Cypress Hill", "Pigs - Spanish Version", [self._rec("pigs", "Pigs")])
        self.assertEqual(mbid, "")

    def test_feat_credit_and_club_mix(self):
        mbid, _ = self._lookup("Howlin' Wolf", "Highway 49 (feat. Eric Clapton)",
                               [self._rec("h49", "Highway 49", artist="Howlin' Wolf")])
        self.assertEqual(mbid, "h49")
        self.lb._mb_cache.clear()
        mbid, _ = self._lookup("Black Sabbath", "Snowblind - Club Mix", [self._rec("snow", "Snowblind", artist="Black Sabbath")])
        self.assertEqual(mbid, "")


class TestAcoustID(unittest.TestCase):
    """Files are identified by their sound first (AcoustID, score >= 0.9), by name only when that finds nothing."""

    def _client(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", "acoustid_client.py")
        spec = importlib.util.spec_from_file_location("acoustid_client_scripts", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _sanitizer(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", "sanitize_tracks.py")
        spec = importlib.util.spec_from_file_location("sanitize_tracks", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    RESULTS = [
        {"id": "aid-1", "score": 0.97, "recordings": [
            {"id": "rec-remaster", "title": "Out of Time (2002 remaster)", "sources": 3, "artists": [{"id": "rs", "name": "The Rolling Stones"}]},
            {"id": "rec-plain", "title": "Out of Time", "sources": 40, "artists": [{"id": "rs", "name": "The Rolling Stones"}]}]},
        {"id": "aid-2", "score": 0.41, "recordings": [{"id": "rec-other", "title": "Something Else", "sources": 9, "artists": [{"name": "Nobody"}]}]},
    ]

    def test_client_copies_are_identical(self):
        here = os.path.dirname(__file__)
        a = open(os.path.join(here, "..", "src", "acoustid_client.py")).read()
        b = open(os.path.join(here, "..", "tools", "scripts", "acoustid_client.py")).read()
        self.assertEqual(a, b, "src/acoustid_client.py and tools/scripts/acoustid_client.py must stay identical")

    def test_choose_recording_trusts_only_a_strong_match_and_prefers_the_named_recording(self):
        ac = self._client()
        pick = ac.choose_recording(self.RESULTS, "Rolling Stones", "Out Of Time")
        self.assertEqual((pick["mbid"], pick["acoustid_id"], pick["score"]), ("rec-plain", "aid-1", 0.97))
        # no title hint: the recording most users submitted
        self.assertEqual(ac.choose_recording(self.RESULTS)["mbid"], "rec-plain")
        # the only strong result's recordings; 0.41 is never trusted
        self.assertIsNone(ac.choose_recording(self.RESULTS[1:], "Nobody", "Something Else"))
        self.assertIsNone(ac.choose_recording([]))

    def test_identify_runs_fpcalc_and_returns_the_fingerprint_even_without_a_match(self):
        ac = self._client()
        proc = MagicMock(returncode=0, stdout='{"duration": 215.4, "fingerprint": "AQADtEm"}')
        with patch.dict(os.environ, {"ACOUSTID_KEY": "k"}), patch.object(ac, "_fpcalc", "/usr/bin/fpcalc"), \
             patch.object(ac.subprocess, "run", return_value=proc) as run, \
             patch.object(ac, "lookup", return_value=self.RESULTS) as lookup:
            ident = ac.identify("/m/x.flac", "Rolling Stones", "Out Of Time")
            self.assertEqual(run.call_args[0][0], ["/usr/bin/fpcalc", "-json", "/m/x.flac"])
            self.assertEqual(lookup.call_args[0], (215, "AQADtEm"))
            self.assertEqual((ident["fingerprint"], ident["duration"], ident["match"]["mbid"]), ("AQADtEm", 215, "rec-plain"))
            with patch.object(ac, "lookup", return_value=[]):
                self.assertEqual(ac.identify("/m/x.flac")["match"], None)
                self.assertEqual(ac.identify("/m/x.flac")["fingerprint"], "AQADtEm")
            with patch.object(ac, "lookup", return_value=None):
                self.assertEqual(ac.identify("/m/x.flac")["error"], "AcoustID could not be reached")
        with patch.dict(os.environ, {"ACOUSTID_KEY": ""}):
            self.assertFalse(ac.enabled())
            self.assertIsNone(ac.identify("/m/x.flac"))

    def _canon(self):
        return {"artist": "The Rolling Stones", "title": "Out of Time", "mbid": "rec-plain", "artist_id": "rs",
                "options": [{"album": "Aftermath", "type": "Album", "date": "1966", "secondary": [], "rg_id": "rg-after"}]}

    def test_sanitizer_uses_a_fingerprint_that_confirms_the_name(self):
        san = self._sanitizer()
        fp = {"fingerprint": "AQADtEm", "acoustid_id": "aid-1", "score": 0.97, "canon": self._canon(),
              "artists": ["The Rolling Stones"], "sources": 40}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "P", "Rolling Stones - Out Of Time (official video).mp3")
            os.makedirs(os.path.dirname(path))
            open(path, "wb").close()
            stats = {"applied": 0, "preview": 0, "skipped": 0, "flagged": 0, "unreadable": 0, "errors": 0, "mb_failed": 0,
                     "clean": 0, "fingerprinted": 0, "reidentified": 0}
            written, moved = [], []
            with patch.object(san, "read_tags", return_value={"artist": ["Rolling Stones"], "title": ["Out Of Time (official video)"]}), \
                 patch.object(san, "fingerprint_metadata", return_value=fp), \
                 patch.object(san, "canonical_metadata", side_effect=AssertionError("the sound confirmed the name")), \
                 patch.object(san, "write_tags", side_effect=lambda p, a, t, al, ids=None: written.append((a, t, al, ids)) or True), \
                 patch.object(san, "move_file", side_effect=lambda src, dst, base=None: moved.append(dst) or dst):
                san.process_track(path, root, "artist_album", True, True, stats)
            self.assertEqual(stats["applied"], 1)
            self.assertEqual(stats.get("disagreed", 0), 0)
            a, t, al, ids = written[0]
            self.assertEqual((a, t, al), ("The Rolling Stones", "Out of Time", "Aftermath"))
            self.assertEqual(ids["musicbrainz_trackid"], "rec-plain")
            self.assertEqual(ids["acoustid_fingerprint"], "AQADtEm")
            self.assertEqual(ids["acoustid_id"], "aid-1")
            self.assertTrue(moved[0].endswith(os.path.join("P", "The Rolling Stones", "Aftermath", "The Rolling Stones - Out Of Time.mp3")), moved[0])
            self.assertTrue(os.path.isfile(os.path.join(root, san.CHANGE_LOG_NAME)), "applied changes are logged in the music root")

    def test_sanitizer_falls_back_to_names_below_the_score_and_stores_the_fingerprint(self):
        san = self._sanitizer()
        fp = {"fingerprint": "AQADtEm", "acoustid_id": "", "score": 0.0, "canon": None}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "P", "Rolling Stones - Out Of Time.flac")
            os.makedirs(os.path.dirname(path))
            open(path, "wb").close()
            stats = {"applied": 0, "preview": 0, "skipped": 0, "flagged": 0, "unreadable": 0, "errors": 0, "mb_failed": 0,
                     "clean": 0, "fingerprinted": 0, "reidentified": 0}
            written = []
            with patch.object(san, "read_tags", return_value={"artist": ["Rolling Stones"], "title": ["Out Of Time"]}), \
                 patch.object(san, "fingerprint_metadata", return_value=fp), \
                 patch.object(san, "canonical_metadata", return_value=self._canon()) as by_name, \
                 patch.object(san, "write_tags", side_effect=lambda p, a, t, al, ids=None: written.append(ids) or True), \
                 patch.object(san, "move_file", side_effect=lambda src, dst, base=None: dst):
                san.process_track(path, root, "artist_album", True, True, stats)
            self.assertTrue(by_name.called)
            self.assertEqual(written[0]["musicbrainz_trackid"], "rec-plain")
            self.assertEqual(written[0]["acoustid_fingerprint"], "AQADtEm")
            self.assertNotIn("acoustid_id", written[0])

    def test_sanitizer_only_stores_the_fingerprint_on_a_clean_tagged_file_without_a_match(self):
        san = self._sanitizer()
        fp = {"fingerprint": "AQADtEm", "acoustid_id": "", "score": 0.0, "canon": None}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "P", "The Rolling Stones", "Aftermath", "The Rolling Stones - Out Of Time.flac")
            os.makedirs(os.path.dirname(path))
            open(path, "wb").close()
            stats = {"applied": 0, "preview": 0, "skipped": 0, "flagged": 0, "unreadable": 0, "errors": 0, "mb_failed": 0,
                     "clean": 0, "fingerprinted": 0, "reidentified": 0}
            written = []
            tags = {"artist": ["The Rolling Stones"], "title": ["Out of Time"], "album": ["Aftermath"], "musicbrainz_trackid": ["rec-plain"]}
            with patch.object(san, "fingerprinting", return_value=True), \
                 patch.object(san, "read_tags", return_value=tags), \
                 patch.object(san, "fingerprint_metadata", return_value=fp), \
                 patch.object(san, "canonical_metadata", side_effect=AssertionError("a tagged file is not re-looked-up by name")), \
                 patch.object(san, "write_tags", side_effect=lambda p, a, t, al, ids=None: written.append((a, t, al, ids)) or True), \
                 patch.object(san, "move_file", side_effect=AssertionError("must not move")):
                san.process_track(path, root, "artist_album", True, True, stats)
            self.assertEqual(stats["fingerprinted"], 1)
            self.assertEqual(written, [("The Rolling Stones", "Out of Time", "Aftermath", {"acoustid_fingerprint": "AQADtEm"})])
            # with the fingerprint stored the file is not touched again
            tags["acoustid_fingerprint"] = ["AQADtEm"]
            with patch.object(san, "fingerprinting", return_value=True), patch.object(san, "read_tags", return_value=tags), \
                 patch.object(san, "fingerprint_metadata", side_effect=AssertionError("already fingerprinted")):
                self.assertIsNone(san.process_track(path, root, "artist_album", True, True, stats))

    def test_sanitizer_stops_when_acoustid_is_unreachable(self):
        san = self._sanitizer()
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "P", "Rolling Stones - Out Of Time.flac")
            os.makedirs(os.path.dirname(path))
            open(path, "wb").close()
            stats = {"applied": 0, "preview": 0, "skipped": 0, "flagged": 0, "unreadable": 0, "errors": 0, "mb_failed": 0,
                     "clean": 0, "fingerprinted": 0, "reidentified": 0, "mb_failed_run": 2}
            with patch.object(san, "read_tags", return_value={"artist": ["Rolling Stones"], "title": ["Out Of Time"]}), \
                 patch.object(san, "fingerprint_metadata", return_value={"error": "AcoustID could not be reached"}), \
                 patch.object(san, "write_tags", side_effect=AssertionError("must not write")):
                self.assertEqual(san.process_track(path, root, "artist_album", True, True, stats), "mb_down")
            self.assertEqual(stats["mb_failed"], 1)

    def test_canonical_from_recording_uses_one_lookup_and_404_is_unknown_not_an_outage(self):
        san = self._sanitizer()
        rec = {"id": "rec-plain", "title": "Out of Time", "artist-credit": [{"name": "The Rolling Stones", "artist": {"name": "The Rolling Stones", "id": "rs"}}],
               "releases": [{"title": "Aftermath", "status": "Official", "date": "1966-04-15",
                             "release-group": {"id": "rg-after", "title": "Aftermath", "primary-type": "Album", "secondary-types": []}}]}
        with patch.object(san, "_mb_get", return_value=rec) as get:
            canon = san.canonical_from_recording("rec-plain")
            san.canonical_from_recording("rec-plain")
        self.assertEqual(get.call_count, 1)
        self.assertEqual((canon["artist"], canon["title"], canon["mbid"], canon["artist_id"]), ("The Rolling Stones", "Out of Time", "rec-plain", "rs"))
        self.assertEqual(canon["options"][0]["album"], "Aftermath")
        with patch.object(san, "_mb_get", return_value={}):
            self.assertIsNone(san.canonical_from_recording("nope"))
        with patch.object(san, "_mb_get", return_value=None):
            self.assertIn("error", san.canonical_from_recording("down"))
        resp = MagicMock(status_code=404)
        with patch.object(san.requests, "get", return_value=resp), patch.object(san.time, "sleep"):
            self.assertEqual(san._mb_get("/recording/nope", {}), {})

    def test_app_quarantines_a_download_whose_sound_is_another_song(self):
        import plex_utils
        match = {"mbid": "rec-live", "title": "Orion (live, Turin 2018)", "artist": "Metallica", "artist_id": "m", "score": 0.95, "acoustid_id": "aid-l", "sources": 2}
        ident = {"fingerprint": "AQADtEm", "duration": 500, "match": match, "error": ""}
        with patch.object(plex_utils.acoustid, "identify", return_value=ident):
            ok, reason, tags = plex_utils._fingerprint_check("/m/x.flac", "Metallica", "Orion", {"musicbrainz_trackid": "rec-orion"})
        self.assertFalse(ok)
        self.assertIn("Orion (live, Turin 2018)", reason)
        self.assertEqual(tags, {"acoustid_fingerprint": "AQADtEm", "acoustid_id": "aid-l"})
        # the same song on another release: fine, the playlist's id is kept
        ident["match"] = dict(match, mbid="rec-remaster", title="Orion (remastered version)")
        with patch.object(plex_utils.acoustid, "identify", return_value=ident):
            ok, _, tags = plex_utils._fingerprint_check("/m/x.flac", "Metallica", "Orion", {"musicbrainz_trackid": "rec-orion"})
        self.assertTrue(ok)
        for other in ("Orion (Satin Jackets remix)", "Orion (instrumental)", "Orion (demo)", "Orion - Live at Wembley"):
            self.assertFalse(plex_utils._same_song(other, "Orion"), other)
        self.assertTrue(plex_utils._same_song("Orion (2002 remaster)", "Orion"))
        self.assertTrue(plex_utils._same_song("Japan (Satin Jackets remix)", "Japan (Satin Jackets Remix)"))
        # no match or AcoustID off: nothing concluded, the fingerprint is still stored when there is one
        ident["match"] = None
        with patch.object(plex_utils.acoustid, "identify", return_value=ident):
            self.assertEqual(plex_utils._fingerprint_check("/m/x.flac", "Metallica", "Orion"), (True, "", {"acoustid_fingerprint": "AQADtEm"}))
        with patch.object(plex_utils.acoustid, "identify", return_value=None):
            self.assertEqual(plex_utils._fingerprint_check("/m/x.flac", "Metallica", "Orion"), (True, "", {}))

    def test_app_identifies_an_untagged_file_by_sound_and_writes_the_id(self):
        import plex_utils
        import listenbrainz_utils as lb
        match = {"mbid": "rec-plain", "title": "Out of Time", "artist": "The Rolling Stones", "artist_id": "rs", "score": 0.97, "acoustid_id": "aid-1", "sources": 40}
        ident = {"fingerprint": "AQADtEm", "duration": 215, "match": match, "error": ""}
        audio = MagicMock()
        audio.__setitem__ = MagicMock()
        with patch.object(plex_utils.acoustid, "identify", return_value=ident), \
             patch.object(plex_utils.mutagen, "File", return_value=audio), \
             patch.object(plex_utils, "register_file_mbid") as reg:
            self.assertEqual(plex_utils.identify_file_by_sound("/m/x.flac", "Rolling Stones", "Out Of Time"), "rec-plain")
        written = {k.args[0]: k.args[1] for k in audio.__setitem__.call_args_list}
        self.assertEqual(written, {"musicbrainz_trackid": "rec-plain", "musicbrainz_artistid": "rs",
                                   "acoustid_fingerprint": "AQADtEm", "acoustid_id": "aid-1"})
        audio.save.assert_called_once()
        reg.assert_called_once_with("/m/x.flac", "rec-plain")
        with patch.object(plex_utils.acoustid, "identify", return_value=None):
            self.assertEqual(plex_utils.identify_file_by_sound("/m/x.flac"), "")
        # _track_file_mbid: a reachable file without an id is identified by sound
        track = MagicMock(title="Out Of Time", grandparentTitle="Rolling Stones", originalTitle=None)
        with tempfile.TemporaryDirectory() as music:
            local = os.path.join(music, "P", "x.flac")
            os.makedirs(os.path.dirname(local))
            open(local, "wb").close()
            with patch.object(lb, "_plex_track_file", return_value="/music/P/x.flac"), \
                 patch.object(plex_utils, "_read_file_mbid", return_value=""), \
                 patch.object(plex_utils, "identify_file_by_sound", return_value="rec-plain") as by_sound:
                mbid, ok, path, _ = lb._track_file_mbid(None, track, music, "/music", {})
            self.assertEqual((mbid, ok, path), ("rec-plain", True, local))
            self.assertEqual(by_sound.call_args[0], (local, "Rolling Stones", "Out Of Time"))

    def test_set_track_id_tags_and_files_a_track_by_hand(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", "set_track_id.py")
        spec = importlib.util.spec_from_file_location("set_track_id", path)
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        self.assertEqual(tool.parse_mbid("https://musicbrainz.org/recording/0f3a7a2e-1b2c-4d5e-8f90-123456789abc"), "0f3a7a2e-1b2c-4d5e-8f90-123456789abc")
        self.assertEqual(tool.parse_mbid("nonsense"), "")
        with tempfile.TemporaryDirectory() as root:
            src = os.path.join(root, "Acid", "B1", "Filling", "B1 - Gonch.mp3")
            os.makedirs(os.path.dirname(src))
            open(src, "wb").close()
            canon = {"artist": "Dave Clarke", "title": "Gonch", "mbid": "0f3a7a2e-1b2c-4d5e-8f90-123456789abc", "artist_id": "dc",
                     "options": [{"album": "Filling", "type": "EP", "date": "1998", "secondary": [], "rg_id": "rg-fill"}]}
            written = []
            with patch.object(tool.san, "read_tags", return_value={"artist": ["B1"], "title": ["Gonch"]}), \
                 patch.object(tool.san, "canonical_from_recording", return_value=canon), \
                 patch.object(tool.san, "write_tags", side_effect=lambda p, a, t, al, ids=None: written.append((a, t, al, ids)) or True), \
                 patch.object(tool.acoustid, "fpcalc_path", return_value="/usr/bin/fpcalc"), \
                 patch.object(tool.acoustid, "fingerprint", return_value=(300, "AQADgonch")), \
                 patch.object(tool.acoustid, "api_key", return_value="k"), \
                 patch.object(tool.acoustid, "submit", return_value=True) as submit, \
                 patch.dict(os.environ, {"ACOUSTID_USER_KEY": "u"}):
                tool.main([src, "https://musicbrainz.org/recording/0f3a7a2e-1b2c-4d5e-8f90-123456789abc", "--root", root])
                self.assertTrue(os.path.exists(src) and not written, "dry run changes nothing")
                tool.main([src, "0f3a7a2e-1b2c-4d5e-8f90-123456789abc", "--root", root, "--apply", "--submit"])
            self.assertTrue(os.path.exists(os.path.join(root, "Acid", "Dave Clarke", "Filling", "Dave Clarke - Gonch.mp3")))
            self.assertFalse(os.path.exists(os.path.join(root, "Acid", "B1")))
            a, t, al, ids = written[0]
            self.assertEqual((a, t, al), ("Dave Clarke", "Gonch", "Filling"))
            self.assertEqual(ids["musicbrainz_trackid"], "0f3a7a2e-1b2c-4d5e-8f90-123456789abc")
            self.assertEqual(ids["musicbrainz_releasegroupid"], "rg-fill")
            self.assertEqual(ids["acoustid_fingerprint"], "AQADgonch")
            submit.assert_called_once_with(300, "AQADgonch", "0f3a7a2e-1b2c-4d5e-8f90-123456789abc", "u")


class TestDuplicatesAndFailureReasons:
    """Scripts never invent "Title (1).flac" names; the app says why a download failed."""

    def test_move_file_refuses_to_overwrite_or_number_a_copy(self, tmp_path):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "san", os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", "sanitize_tracks.py"))
        san = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(san)
        a = tmp_path / "A" / "x.flac"
        b = tmp_path / "B" / "x.flac"
        a.parent.mkdir(); b.parent.mkdir()
        a.write_bytes(b"one"); b.write_bytes(b"two")
        import pytest
        with pytest.raises(FileExistsError):
            san.move_file(str(a), str(b), base=str(tmp_path))
        assert a.read_bytes() == b"one" and b.read_bytes() == b"two"
        assert not list(tmp_path.glob("**/x (1).flac"))

    def test_dedupe_groups_the_numbered_copy_with_the_original(self, tmp_path):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "dedupe", os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", "dedupe_music.py"))
        dedupe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dedupe)
        root = str(tmp_path)
        orig = os.path.join(root, "Metal", "Pantera", "Cowboys From Hell", "Pantera - Cowboys From Hell.flac")
        copy = os.path.join(root, "Metal", "Pantera", "Cowboys From Hell", "Pantera - Cowboys From Hell (1).flac")
        assert dedupe.norm_key(orig, root) == dedupe.norm_key(copy, root)
        assert dedupe.keep_score(copy) > dedupe.keep_score(orig)
        # a real "(1)" in a title that is not a copy suffix is left alone
        assert dedupe.norm_key(os.path.join(root, "X - Part (1 of 2).flac"), root) != \
            dedupe.norm_key(os.path.join(root, "X - Part.flac"), root)

    def test_failure_summary_names_the_reason(self):
        import plex_utils
        from plex_utils import reset_stats, track_download_failure, _ytdlp_error
        reset_stats()
        track_download_failure("Metal", "Pantera", "Cowboys From Hell", "quarantined: duration mismatch (expected ~245s, got ~601s)")
        track_download_failure("Metal", "D.F.A.", "Pantera", "no YouTube video matched the title")
        assert plex_utils.download_stats["failed_tracks"][0]["reason"].startswith("quarantined")
        from plex_utils import print_sync_recap
        import logging as _logging
        lines = []
        orig = _logging.info
        try:
            _logging.info = lambda msg, *a, **k: lines.append(str(msg))
            print_sync_recap()
        finally:
            _logging.info = orig
        text = "\n".join(lines)
        assert "Pantera - Cowboys From Hell  (quarantined: duration mismatch" in text
        assert "D.F.A. - Pantera  (no YouTube video matched the title)" in text

        class P:
            returncode = 1
            stderr = "WARNING: something\nERROR: [youtube] dQw4w9WgXcQ: Video unavailable. This video is private"
        assert _ytdlp_error(P()) == "Video unavailable. This video is private"
        P.returncode = 0
        assert _ytdlp_error(P()) == ""


class TestDedupeStaysInOneFolder:
    def test_dedupe_never_crosses_folders(self, tmp_path):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "dedupe", os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", "dedupe_music.py"))
        dedupe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dedupe)
        root = str(tmp_path)
        a = os.path.join(root, "Neon.Sunset", "X", "Y", "X - Song.flac")
        b = os.path.join(root, "NeonSunset", "X", "Y", "X - Song.flac")
        assert dedupe.norm_key(a, root) != dedupe.norm_key(b, root)
        c = os.path.join(root, "Neon.Sunset", "X", "Y", "X - Song (1).flac")
        assert dedupe.norm_key(a, root) == dedupe.norm_key(c, root)


class TestAmpersandIsAnd:
    """'Supa Scoopa & Mighty Scoop' is the file 'Kyuss - Supa Scoopa and Mighty Scoop.flac', the Plex title
    'Supa Scoopa and Mighty Scoop' and the YouTube video of that name."""

    def test_normalisers_agree(self):
        from plex_utils import normalize_for_matching, _youtube_title_score, sanitizeFilename
        from listenbrainz_utils import _normalize
        assert normalize_for_matching("Supa Scoopa & Mighty Scoop") == normalize_for_matching("Supa Scoopa and Mighty Scoop")
        assert _normalize("Supa Scoopa & Mighty Scoop") == _normalize("Supa Scoopa And Mighty Scoop")
        assert normalize_for_matching("A&E Dept") == normalize_for_matching("A+E Dept") == normalize_for_matching("AandE Dept")
        assert normalize_for_matching(sanitizeFilename("Supa Scoopa & Mighty Scoop")) == normalize_for_matching("Supa Scoopa & Mighty Scoop")
        assert _youtube_title_score("Kyuss - Supa Scoopa and Mighty Scoop", "Kyuss", "Supa Scoopa & Mighty Scoop") >= 0.7

    def test_existing_file_with_and_is_found(self, tmp_path):
        from plex_utils import find_track_in_directory
        (tmp_path / "Kyuss - Supa Scoopa and Mighty Scoop.flac").write_bytes(b"")
        assert find_track_in_directory(str(tmp_path), "Supa Scoopa & Mighty Scoop") is not None


class TestJunkWordsAreWholeWordsOnly:
    """strip_words never takes a junk word out of a real name; app and sanitizer agree."""

    CASES = {
        "Original Sin": "Original Sin",
        "The Originals": "The Originals",
        "Rhinoceros": "Rhinoceros",
        "Rhino Bucket": "Rhino Bucket",
        "Deluxe": "Deluxe",
        "Original of the Species": "Original of the Species",
        "Unoriginal": "Unoriginal",
        "Song - Remastered": "Song",
        "Song (Remastered 2011)": "Song",
        "Album (Deluxe Edition)": "Album",
        "Album [Deluxe]": "Album",
        "KyussVEVO": "Kyuss",
        "Metallica - Orion Remastered": "Metallica - Orion",
        "Video Killed The Radio Star (Official Music Video)": "Video Killed The Radio Star",
    }

    def test_cases(self):
        import importlib.util
        import plex_utils
        spec = importlib.util.spec_from_file_location(
            "san", os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", "sanitize_tracks.py"))
        san = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(san)
        for text, expected in self.CASES.items():
            assert plex_utils.strip_words(text) == expected, text
            assert san.strip_words(text) == expected, text


class TestMatchersSpellSymbolsLikeFileNames:
    def test_symbols_and_accents(self):
        from plex_utils import normalize_for_matching as n, sanitizeFilename as sf, _youtube_title_score
        for title in ["Track #1", "100% Pure Love", "Live @ Home", "Supa Scoopa & Mighty Scoop", "Mötley Crüe"]:
            assert n(title) == n(sf(title)), title
        assert n("Mötley Crüe") == n("Motley Crue")
        assert n("Beyoncé") == n("Beyonce")
        # whole-word scoring: a short title no longer hides inside another word
        assert _youtube_title_score("Adele - Someone Like You", "Metallica", "One") < 0.7
        assert _youtube_title_score("Metallica - One (Official Video)", "Metallica", "One") >= 0.7


class TestReviewFixes:
    """Fixes from the December logic review."""

    def test_non_latin_names_are_not_all_the_same(self, tmp_path):
        import importlib.util
        import acoustid_client
        assert acoustid_client._key("蒸気の波") != acoustid_client._key("行います")

        def load(name):
            spec = importlib.util.spec_from_file_location(
                name, os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", name + ".py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        dedupe, merge, san = load("dedupe_music"), load("merge_duplicate_folders"), load("sanitize_tracks")
        root = str(tmp_path)
        assert dedupe.norm_key(root + "/A/VITO - 蒸気の波.flac", root) != dedupe.norm_key(root + "/A/VITO - 行います.flac", root)
        assert dedupe.norm_key(root + "/A/X - Song.flac", root) == dedupe.norm_key(root + "/A/x - song (1).flac", root)
        assert dedupe.norm_key(root + "/A/X - Song.flac", root) != dedupe.norm_key(root + "/A/X - Song.mp3", root)
        assert merge.norm("Кино") != merge.norm("Алиса") and merge.norm("AC_DC") == merge.norm("ACDC")
        assert san._normalize_text("蒸気の波") != san._normalize_text("行います")
        assert san._folder_key("Кино") != san._folder_key("Алиса")

    def test_track_in_another_album_folder_of_the_artist_is_found(self, tmp_path):
        from plex_utils import _find_under_artist
        artist = tmp_path / "Kyuss"
        (artist / "Welcome To Sky Valley").mkdir(parents=True)
        f = artist / "Welcome To Sky Valley" / "Kyuss - Supa Scoopa and Mighty Scoop.flac"
        f.write_bytes(b"")
        assert _find_under_artist(str(artist), str(artist / "Sky Valley"), "Supa Scoopa & Mighty Scoop") == str(f)
        assert _find_under_artist(str(artist), str(artist / "Sky Valley"), "Gardenia") is None

    def test_duration_tolerance_follows_the_track_length(self):
        from plex_utils import duration_tolerance
        assert duration_tolerance(240) == 60      # 4 min: 3:00 to 5:00
        assert duration_tolerance(60) == 45       # never tighter than 45s
        assert duration_tolerance(1200) == 300    # a 20-minute piece

    def test_youtube_titles_with_punctuation_between_words(self):
        from plex_utils import _youtube_title_score as score
        assert score("Kyuss-Green Machine", "Kyuss", "Green Machine") >= 0.7
        assert score("Green Machine/Kyuss", "Kyuss", "Green Machine") >= 0.7
        assert score("AC/DC - T.N.T.", "AC/DC", "T.N.T.") >= 0.7
        assert score("Adele - Someone Like You", "Metallica", "One") < 0.7

    def test_failed_download_leaves_no_empty_folders(self, tmp_path):
        import plex_utils
        with patch("plex_utils.download_track", return_value=False), patch("plex_utils.load_mbid_index"), \
                patch("plex_utils.load_known_artists"):
            plex_utils.ensure_local_files([{"title": "Track", "artist": "Artist", "album": "Album"}], "PL", str(tmp_path))
        assert not (tmp_path / "PL" / "Artist").exists()

    def test_excluded_playlists(self):
        from listenbrainz_utils import excluded_playlist
        with patch.dict(os.environ, {"LB_EXCLUDE_PLAYLISTS": "Mashup, Boot.Legs"}):
            assert excluded_playlist("Mashup") and excluded_playlist("mashup") and excluded_playlist("Bootlegs")
            assert not excluded_playlist("Metal")
        with patch.dict(os.environ, {"LB_EXCLUDE_PLAYLISTS": ""}):
            assert not excluded_playlist("Mashup")



def test_the_built_dockerfile_installs_fpcalc():
    """CI builds src/Dockerfile. It must install chromaprint (fpcalc) and stay identical to the root Dockerfile."""
    root = os.path.join(os.path.dirname(__file__), "..")
    built = open(os.path.join(root, "src", "Dockerfile")).read()
    assert "chromaprint" in built
    assert built == open(os.path.join(root, "Dockerfile")).read()
    workflow = open(os.path.join(root, ".github", "workflows", "build.yaml")).read()
    assert "file: ./src/Dockerfile" in workflow


def _load_script(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        name + "_under_test", os.path.join(os.path.dirname(__file__), "..", "tools", "scripts", name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestFingerprintNeverRenamesAnotherSong(unittest.TestCase):
    """2026-12-14: AcoustID's links named The Dead South's 'Banjo Odyssey' as 'MYTK - Various Artists', COC's
    'Albatross' as Per Frost's. A fingerprint may confirm a name or an id; it never renames a file another song."""

    STATS = {"applied": 0, "preview": 0, "skipped": 0, "flagged": 0, "unreadable": 0, "errors": 0, "mb_failed": 0,
             "clean": 0, "fingerprinted": 0, "reidentified": 0}

    def test_names_agree_or_not(self):
        ac = _load_script("acoustid_client")
        for a, b in (("Rolling Stones", "The Rolling Stones"), ("Gang Starr Feat. M.O.P.", "Gang Starr"),
                     ("AC/DC", "ACDC"), ("The Jimi Hendrix Experience", "Jimi Hendrix"), ("Perturbator & Dynatron", "Perturbator and Dynatron")):
            self.assertTrue(ac.same_artist(a, b), (a, b))
        for a, b in (("Zakk Wylde", "Zakk Sabbath"), ("MYTK", "The Dead South"), ("Nas", "Nasty C"), ("Per Frost", "Corrosion Of Conformity"), ("", "X"),
                     ("Queen", "Queen Latifah"), ("Metallica", "Metallica Tribute Band"), ("Earth", "Earth, Wind & Fire"), ("Pink", "Pink Floyd")):
            self.assertFalse(ac.same_artist(a, b), (a, b))
        self.assertTrue(ac.same_title("Out Of Time", "Out of Time (2002 remaster)"))
        self.assertTrue(ac.same_title("Supa Scoopa & Mighty Scoop", "Supa Scoopa and Mighty Scoop"))
        for a, b in (("Hey Jude (Remastered 2015)", "Hey Jude (2009 Remaster)"), ("Don't Stop Me Now", "Dont Stop Me Now"),
                     ("T.N.T.", "TNT"), ("Love the Way You Lie ft. Rihanna", "Love the Way You Lie"), ("Song - Part 1 - Remastered", "Song - Part 1")):
            self.assertTrue(ac.same_title(a, b), (a, b))
        for a, b in (("Orion", "Orion (live)"), ("Orion", "Orion (Satin Jackets remix)"), ("Banjo Odyssey", "Various Artists"),
                     ("Song (Club Mix)", "Song (Radio Edit)"), ("Shine On (Parts I-V)", "Shine On (Parts VI-IX)"), ("X", "X (Reprise)"),
                     ("[Live] Orion", "Orion"), ("Orion", "Orion (Turin, Italy - February 10, 2018)"), ("The Dead South - Achilles", "The Dead South")):
            self.assertFalse(ac.same_title(a, b), (a, b))
        dead_south = {"artists": ["The Dead South"], "title": "Achilles"}
        self.assertTrue(ac.agrees(dead_south, "The Dead South", "The Dead South - Achilles"))
        self.assertFalse(ac.agrees(dead_south, "Dead South"), "no title: nothing is confirmed")
        self.assertTrue(ac.agrees(dead_south, "DevilDuck Records", "The Dead South - Achilles"), "an uploader's file")
        self.assertFalse(ac.agrees(dead_south, "The Dead South", "Banjo Odyssey"))
        self.assertFalse(ac.agrees({"artists": ["Per Frost"], "title": "Albatross"}, "Corrosion Of Conformity", "Albatross"))

    def test_placeholders(self):
        ac, san = _load_script("acoustid_client"), _load_script("sanitize_tracks")
        import listenbrainz_utils as lb
        names = ["Various Artists", "various artists", "Various artist", "[unknown]", "[anonymous]", "[no artist]",
                 "Unknown Artist", "The Dead South", "Unknown Pleasures", "Various", "", None, "[traditional]",
                 "[dunkelbunt]", "[spunge]", "[silence]", "[untitled]"]
        for name in names:
            self.assertEqual(ac.is_placeholder(name), san.is_placeholder(name), name)
        self.assertEqual([n for n in names if ac.is_placeholder(n)],
                         ["Various Artists", "various artists", "Various artist", "[unknown]", "[anonymous]", "[no artist]",
                          "Unknown Artist", "[traditional]"])
        recs = [{"title": "Various Artists", "artist-credit": [{"name": "MYTK", "artist": {"id": "x", "name": "MYTK"}}]},
                {"title": "Sommer", "artist-credit": [{"name": "?", "artist": {"id": "125ec42a-7229-4250-afc5-e057484327fe", "name": "?"}}]},
                {"title": "What A Wonderful World", "artist-credit": [{"name": "Various Artists", "artist": {"name": "Various Artists"}}]},
                {"title": "Banjo Odyssey", "artist-credit": [{"name": "The Dead South", "artist": {"id": "y", "name": "The Dead South"}}]}]
        self.assertEqual([san._placeholder_recording(r) for r in recs], [True, True, True, False])
        self.assertEqual([lb._placeholder_recording(r) for r in recs], [True, True, True, False])

    def test_choose_recording_skips_placeholders_and_prefers_the_files_artist(self):
        ac = _load_script("acoustid_client")
        results = [{"id": "aid", "score": 0.96, "recordings": [
            {"id": "rec-va", "title": "Various Artists", "sources": 9, "artists": [{"id": "m", "name": "MYTK"}]},
            {"id": "rec-unknown", "title": "Albatross", "sources": 9, "artists": [{"id": "125ec42a-7229-4250-afc5-e057484327fe", "name": "x"}]},
            {"id": "rec-frost", "title": "Albatross", "sources": 5, "artists": [{"id": "f", "name": "Per Frost"}]},
            {"id": "rec-coc", "title": "Albatross (2023 remaster)", "sources": 1, "artists": [{"id": "c", "name": "Corrosion of Conformity"}]}]}]
        self.assertEqual(ac.choose_recording(results, "Corrosion Of Conformity", "Albatross")["mbid"], "rec-coc")
        self.assertEqual(ac.choose_recording(results)["mbid"], "rec-frost")
        self.assertIsNone(ac.choose_recording([dict(results[0], recordings=results[0]["recordings"][:2])]))

    def _process(self, san, path, root, tags, fp, canon_by_name=None):
        stats = dict(self.STATS)
        written, moved = [], []
        with patch.object(san, "fingerprinting", return_value=True), \
             patch.object(san, "read_tags", return_value=tags), \
             patch.object(san, "fingerprint_metadata", return_value=fp), \
             patch.object(san, "canonical_metadata", return_value=canon_by_name) as by_name, \
             patch.object(san, "write_tags", side_effect=lambda p, a, t, al, ids=None: written.append((a, t, al, ids)) or True), \
             patch.object(san, "move_file", side_effect=lambda src, dst, base=None: moved.append(dst) or dst):
            san.process_track(path, root, "artist_album", True, True, stats)
        return stats, written, moved, by_name

    def test_a_tagged_file_keeps_its_id_when_acoustid_names_another_song(self):
        san = _load_script("sanitize_tracks")
        wrong = {"artist": "MYTK", "title": "Banjo Hour", "mbid": "rec-wrong", "artist_id": "m", "options": []}
        fp = {"fingerprint": "AQADbanjo", "acoustid_id": "aid-wrong", "score": 0.95, "canon": wrong, "artists": ["MYTK"], "sources": 1}
        tags = {"artist": ["The Dead South"], "title": ["Banjo Odyssey"], "album": ["Good Company"], "musicbrainz_trackid": ["rec-banjo"]}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "P", "The Dead South", "Good Company", "The Dead South - Banjo Odyssey.flac")
            os.makedirs(os.path.dirname(path))
            open(path, "wb").close()
            with patch("builtins.print"):
                stats, written, moved, by_name = self._process(san, path, root, tags, fp)
        self.assertEqual(written, [("The Dead South", "Banjo Odyssey", "Good Company", {"acoustid_fingerprint": "AQADbanjo"})],
                         "only the fingerprint is stored: no new id, no acoustid_id of the untrusted link, no rename")
        self.assertEqual(moved, [])
        self.assertFalse(by_name.called)
        self.assertEqual(stats["disagreed"], 1)
        self.assertIn("rec-wrong", stats["review"][0][1])

    def test_an_untagged_file_is_named_by_name_when_acoustid_disagrees(self):
        san = _load_script("sanitize_tracks")
        frost = {"artist": "Per Frost", "title": "Albatross", "mbid": "rec-frost", "artist_id": "f", "options": []}
        coc = {"artist": "Corrosion of Conformity", "title": "Albatross", "mbid": "rec-coc", "artist_id": "c",
               "options": [{"album": "Deliverance", "type": "Album", "date": "1994", "secondary": [], "rg_id": "rg-del"}]}
        fp = {"fingerprint": "AQADalba", "acoustid_id": "aid-frost", "score": 0.93, "canon": frost, "artists": ["Per Frost"], "sources": 2}
        tags = {"artist": ["Corrosion Of Conformity"], "title": ["Albatross"], "album": ["Deliverance"]}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "Metal", "Corrosion Of Conformity", "Deliverance", "Corrosion Of Conformity - Albatross.flac")
            os.makedirs(os.path.dirname(path))
            open(path, "wb").close()
            with patch("builtins.print"):
                stats, written, _, by_name = self._process(san, path, root, tags, fp, canon_by_name=coc)
        self.assertTrue(by_name.called)
        a, t, _, ids = written[0]
        self.assertEqual((a, t, ids["musicbrainz_trackid"]), ("Corrosion of Conformity", "Albatross", "rec-coc"))
        self.assertNotIn("acoustid_id", ids)
        self.assertEqual(stats["disagreed"], 1)

    def test_a_file_named_after_a_placeholder_is_flagged_and_left_alone(self):
        san = _load_script("sanitize_tracks")
        tags = {"artist": ["MYTK"], "title": ["Various Artists"], "album": ["Good Company"],
                "musicbrainz_trackid": ["ad51598b-b1bc-4366-99ca-f83ed216b4f2"], "acoustid_fingerprint": ["AQAD"]}
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "P", "MYTK", "Good Company", "MYTK - Various Artists.flac")
            os.makedirs(os.path.dirname(path))
            open(path, "wb").close()
            with patch("builtins.print"), patch.object(san, "fingerprint_metadata", side_effect=AssertionError("not looked at")):
                stats, written, moved, _ = self._process(san, path, root, tags, None)
        self.assertEqual((written, moved, stats["flagged"]), ([], [], 1))
        self.assertIn("placeholder", stats["review"][0][1])

    def test_write_tags_keeps_what_the_file_was(self):
        import json
        san = _load_script("sanitize_tracks")

        class Audio(dict):
            def save(self):
                self.saved = True
        audio = Audio(artist=["The Dead South"], title=["Banjo Odyssey"], album=["Good Company"], musicbrainz_trackid=["rec-banjo"])
        with patch.object(san.mutagen, "File", return_value=audio):
            self.assertTrue(san.write_tags("/m/P/The Dead South/Good Company/The Dead South - Banjo Odyssey.flac",
                                           "MYTK", "Wrong", "Good Company", {"musicbrainz_trackid": "rec-wrong"}))
        previous = json.loads(audio[san.PREVIOUS_TAG][-1])
        self.assertEqual((previous["artist"], previous["title"], previous["mbid"], previous["file"]),
                         ("The Dead South", "Banjo Odyssey", "rec-banjo", "The Dead South/Good Company/The Dead South - Banjo Odyssey.flac"))
        unchanged = Audio(artist=["A"], title=["T"], musicbrainz_trackid=["rec"])
        with patch.object(san.mutagen, "File", return_value=unchanged):
            san.write_tags("/m/x.flac", "A", "T", "", {"acoustid_fingerprint": "AQAD"})
        self.assertNotIn(san.PREVIOUS_TAG, unchanged)

    def test_set_track_id_refuses_a_placeholder(self):
        tool = _load_script("set_track_id")
        with tempfile.TemporaryDirectory() as root:
            src = os.path.join(root, "P", "x.flac")
            os.makedirs(os.path.dirname(src))
            open(src, "wb").close()
            with patch.object(tool.san, "read_tags", return_value={}), \
                 patch.object(tool.san, "canonical_from_recording", return_value={"placeholder": True, "mbid": "m", "name": "MYTK - Various Artists"}), \
                 patch.object(tool.san, "write_tags", side_effect=AssertionError("must not write")), patch("builtins.print"):
                self.assertEqual(tool.main([src, "ad51598b-b1bc-4366-99ca-f83ed216b4f2", "--root", root, "--apply"]), 1)

    def test_app_writes_no_id_the_sound_does_not_confirm(self):
        import plex_utils
        match = {"mbid": "rec-frost", "title": "Albatross", "artist": "Per Frost", "artists": ["Per Frost"], "artist_id": "f",
                 "score": 0.95, "acoustid_id": "aid", "sources": 1}
        with patch.object(plex_utils.acoustid, "identify", return_value={"fingerprint": "AQAD", "duration": 1, "match": match, "error": ""}), \
             patch.object(plex_utils.mutagen, "File", side_effect=AssertionError("must not write")):
            self.assertEqual(plex_utils.identify_file_by_sound("/m/coc.flac", "Corrosion Of Conformity", "Albatross"), "")
            self.assertEqual(plex_utils.identify_file_by_sound("/m/coc.flac", "Corrosion Of Conformity", "Albatross"), "")

    def test_app_never_downloads_a_placeholder(self):
        import plex_utils
        with patch("plex_utils.download_track") as dl, patch("plex_utils.createFolder"), \
             patch("plex_utils.load_known_artists"), patch("plex_utils.load_mbid_index"):
            plex_utils.ensure_local_files([{"title": "Various Artists", "artist": "MYTK", "album": "ULTRA BADASS"},
                                           {"title": "Various artists", "artist": "[unknown]"}], "Party.Freak", "/tmp/music")
        dl.assert_not_called()


class TestPlaylistSyncPushesEachSongOnce(unittest.TestCase):
    """2026-05-03: 24 Dead South songs went to ListenBrainz as the one recording 'The Dead South'; compilation
    tracks were looked up by their album artist 'Various Artists'."""

    def test_compilation_tracks_are_looked_up_by_their_own_artist(self):
        import listenbrainz_utils as lb
        track = MagicMock(type="track", title="Dead Horse", grandparentTitle="Various Artists", originalTitle="Iron Horse")
        track.media = [MagicMock(parts=[MagicMock(file="/music/Blue/Various Artists/Take Me Home/Iron Horse - Dead Horse.flac")])]
        pl = MagicMock(title="Blue"); pl.items.return_value = [track]
        plex = MagicMock(); plex.playlists.return_value = [pl]
        with patch("listenbrainz_utils._read_mbid_via_plex", return_value=("", True)):
            out = lb._load_plex_playlists(plex, "", "/music")
        self.assertEqual(out[0]["items"][0]["artist"], "Iron Horse")
        with patch("listenbrainz_utils._mb_search", side_effect=AssertionError("no lookup for a placeholder")):
            self.assertEqual(lb._lookup_mbid("Various Artists", "Dead Horse"), "")
            self.assertEqual(lb._lookup_mbid("Unknown Artist", "Dead Horse"), "")

    def test_search_drops_placeholder_recordings(self):
        import listenbrainz_utils as lb
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"recordings": [
            {"id": "rec-va", "title": "Various Artists", "artist-credit": [{"name": "MYTK", "artist": {"name": "MYTK"}}]},
            {"id": "rec-ok", "title": "Dead Horse", "artist-credit": [{"name": "Iron Horse", "artist": {"name": "Iron Horse"}}]}]}
        with patch.object(lb._session, "get", return_value=resp), patch.object(lb.time, "sleep"):
            self.assertEqual([r["id"] for r in lb._mb_search("q")], ["rec-ok"])

    def test_one_push_per_recording_and_none_for_a_wrong_match(self):
        import listenbrainz_utils as lb
        plex = [{"title": "Blue", "items": [
            {"title": "The Dead South - Achilles", "artist": "DevilDuck Records", "mbid": "rec-tds"},
            {"title": "The Dead South - Honey You - [Official Music Video]", "artist": "DevilDuck Records", "mbid": "rec-tds"},
            {"title": "Orion", "artist": "Metallica", "mbid": "rec-orion"},
            {"title": "Metallica - Orion", "artist": "Metallica", "mbid": "rec-orion"},
            {"title": "Various Artists", "artist": "MYTK", "mbid": "ad51598b-b1bc-4366-99ca-f83ed216b4f2"},
            {"title": "Various artists", "artist": "[unknown]", "mbid": "rec-unknown"}]}]
        lb._mb_cache.clear()
        with patch("listenbrainz_utils._load_plex_playlists", return_value=plex), \
             patch("listenbrainz_utils._load_json_playlists", return_value=[]), \
             patch("listenbrainz_utils.get_lb_playlists", return_value=[{"title": "Blue", "mbid": "pl-1"}]), \
             patch("listenbrainz_utils.get_lb_playlist_tracks", return_value=[]), \
             patch("listenbrainz_utils.add_tracks_to_lb_playlist", return_value=(1, 0)) as add, \
             patch("listenbrainz_utils.time.sleep"):
            lb.sync_playlists_to_lb(MagicMock(), "", "tok", "user")
        self.assertEqual([t["title"] for t in add.call_args.args[2]], ["Orion"])

    @patch("listenbrainz_utils._lb_post")
    def test_add_posts_each_recording_once(self, post):
        import listenbrainz_utils as lb
        matched, skipped = lb.add_tracks_to_lb_playlist("pl", "tok", [{"title": "Orion", "artist": "Metallica", "mbid": "rec-orion"},
                                                                       {"title": "Orion", "artist": "Metallica", "mbid": "rec-orion"}])
        self.assertEqual((matched, skipped), (2, 0))
        self.assertEqual(len(post.call_args.args[2]["playlist"]["track"]), 1)


class TestDedupeListenBrainzPlaylists(unittest.TestCase):

    def test_duplicates_and_placeholders(self):
        tool = _load_script("dedupe_lb_playlists")
        rec = lambda m, creator="A", title="T": {"identifier": [f"https://musicbrainz.org/recording/{m}"], "creator": creator, "title": title}  # noqa: E731
        tracks = [rec("a"), rec("b"), rec("a"), rec("va", "MYTK", "Various Artists"), rec("b"), rec("va", "MYTK", "Various Artists"),
                  {"identifier": "https://musicbrainz.org/recording/u", "creator": "X", "title": "Y",
                   "extension": {tool.TRACK_EXT: {"artist_identifiers": ["https://musicbrainz.org/artist/125ec42a-7229-4250-afc5-e057484327fe"]}}}]
        self.assertEqual(tool.find_duplicates(tracks), [(2, 0), (4, 1), (5, 3)])
        self.assertEqual(tool.find_placeholders(tracks), [3, 5, 6])


class TestFingerprintAndNameAgreeOnAnotherId(unittest.TestCase):
    """A file named 'Led Zeppelin - Dancing Days' whose id is a cover an old name lookup found: name and sound agree on
    the Led Zeppelin recording, so the id is replaced; a remaster id of the same song is kept."""

    def _run(self, old_rec):
        san = _load_script("sanitize_tracks")
        lz = {"artist": "Led Zeppelin", "title": "Dancing Days", "mbid": "rec-lz", "artist_id": "lz", "options": []}
        fp = {"fingerprint": "AQADdd", "acoustid_id": "aid-lz", "score": 0.97, "canon": lz, "artists": ["Led Zeppelin"], "sources": 30}
        tags = {"artist": ["Led Zeppelin"], "title": ["Dancing Days"], "musicbrainz_trackid": ["rec-old"]}
        stats = dict(TestFingerprintNeverRenamesAnotherSong.STATS)
        written = []
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "P", "Led Zeppelin", "Single", "Led Zeppelin - Dancing Days.flac")
            os.makedirs(os.path.dirname(path))
            open(path, "wb").close()
            with patch.object(san, "fingerprinting", return_value=True), patch.object(san, "read_tags", return_value=tags), \
                 patch.object(san, "fingerprint_metadata", return_value=fp), \
                 patch.object(san, "canonical_from_recording", return_value=old_rec), \
                 patch.object(san, "write_tags", side_effect=lambda p, a, t, al, ids=None: written.append(ids) or True), \
                 patch.object(san, "move_file", side_effect=lambda src, dst, base=None: dst), patch("builtins.print"):
                san.process_track(path, root, "artist_album", True, True, stats)
        return written[0]["musicbrainz_trackid"] if written else None

    def test_a_cover_id_is_replaced(self):
        self.assertEqual(self._run({"artist": "Temple of Deimos", "title": "Dancing Days (Led Zeppelin)", "mbid": "rec-old", "options": []}), "rec-lz")

    def test_the_same_song_keeps_its_id(self):
        self.assertEqual(self._run({"artist": "Led Zeppelin", "title": "Dancing Days (remaster)", "mbid": "rec-old",
                                    "artist_id": "lz", "options": []}), "rec-old")

    def test_the_same_title_by_another_act_is_replaced(self):
        self.assertEqual(self._run({"artist": "Led Zeppelin", "title": "Dancing Days", "mbid": "rec-old",
                                    "artist_id": "tribute-band", "options": []}), "rec-lz")

    def test_musicbrainz_down_changes_nothing(self):
        self.assertIsNone(self._run({"error": "HTTP 503"}), "the file is skipped and retried on the next run")


class TestReviewedIdentityRules(unittest.TestCase):
    """Cases from the independent review of the identity fixes (2026-12-19)."""

    STATS = TestFingerprintNeverRenamesAnotherSong.STATS

    def _process(self, path, root, tags, fp, canon_by_name=None, old_rec=None, write_ok=True):
        san = _load_script("sanitize_tracks")
        stats = dict(self.STATS)
        written, moved, printed = [], [], []
        with patch.object(san, "fingerprinting", return_value=True), patch.object(san, "read_tags", return_value=tags), \
             patch.object(san, "fingerprint_metadata", return_value=fp), \
             patch.object(san, "canonical_metadata", return_value=canon_by_name) as by_name, \
             patch.object(san, "canonical_from_recording", return_value=old_rec), \
             patch.object(san, "write_tags", side_effect=lambda p, a, t, al, ids=None: written.append((a, t, al, ids)) or write_ok), \
             patch.object(san, "move_file", side_effect=lambda src, dst, base=None: moved.append(dst) or dst), \
             patch("builtins.print", side_effect=lambda *a, **k: printed.append(" ".join(str(x) for x in a))):
            san.process_track(path, root, "artist_album", True, True, stats)
        return stats, written, moved, by_name, "\n".join(printed)

    def _file(self, root, *parts):
        path = os.path.join(root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "wb").close()
        return path

    def test_a_wrong_id_does_not_confirm_itself(self):
        frost = {"artist": "Per Frost", "title": "Albatross", "mbid": "rec-frost", "artist_id": "f", "options": []}
        coc = {"artist": "Corrosion of Conformity", "title": "Albatross", "mbid": "rec-coc", "artist_id": "c", "options": []}
        fp = {"fingerprint": "AQAD", "acoustid_id": "aid-frost", "score": 0.93, "canon": frost, "artists": ["Per Frost"], "sources": 1}
        tags = {"artist": ["Corrosion Of Conformity"], "title": ["Albatross (Official Video)"], "musicbrainz_trackid": ["rec-frost"]}
        with tempfile.TemporaryDirectory() as root:
            path = self._file(root, "Metal", "Corrosion Of Conformity", "Deliverance", "Corrosion Of Conformity - Albatross (Official Video).flac")
            stats, written, moved, by_name, out = self._process(path, root, tags, fp, canon_by_name=coc)
        self.assertTrue(by_name.called)
        self.assertEqual((written[0][0], written[0][3]["musicbrainz_trackid"]), ("Corrosion of Conformity", "rec-coc"))
        self.assertNotIn("acoustid_id", written[0][3])
        self.assertNotIn("Per Frost", moved[0])
        self.assertIn("may have come from AcoustID itself", out)
        self.assertIn("--root", out)

    def test_a_pair_without_a_title_confirms_nothing(self):
        achilles = {"artist": "The Dead South", "title": "Achilles", "mbid": "rec-achilles", "artist_id": "tds", "options": []}
        fp = {"fingerprint": "AQAD", "acoustid_id": "aid", "score": 0.97, "canon": achilles, "artists": ["The Dead South"], "sources": 9}
        tags = {"artist": ["The Dead South"], "musicbrainz_trackid": ["rec-banjo"]}
        with tempfile.TemporaryDirectory() as root:
            path = self._file(root, "Blue", "The Dead South", "Good Company", "Banjo Odyssey.flac")
            stats, written, moved, _, _ = self._process(path, root, tags, fp)
        self.assertEqual(written, [("The Dead South", "", "", {"acoustid_fingerprint": "AQAD"})])
        self.assertEqual((moved, stats["disagreed"]), ([], 1))

    def test_a_live_file_is_not_given_the_studio_id(self):
        studio = {"artist": "The Dead South", "title": "Banjo Odyssey", "mbid": "rec-banjo", "artist_id": "tds", "options": []}
        fp = {"fingerprint": "AQAD", "acoustid_id": "aid", "score": 0.95, "canon": studio, "artists": ["The Dead South"], "sources": 9}
        tags = {"artist": ["The Dead South"], "title": ["Banjo Odyssey"]}
        with tempfile.TemporaryDirectory() as root:
            path = self._file(root, "Blue", "The Dead South - Banjo Odyssey (Live at Rockpalast, Bonn - 2019).flac")
            stats, written, moved, _, out = self._process(path, root, tags, fp)
        self.assertTrue(all("musicbrainz_trackid" not in ids for _, _, _, ids in written), "never the studio id")
        self.assertTrue(all("Live" in m for m in moved), "it keeps its concert title")
        self.assertEqual(stats["disagreed"], 1)
        self.assertIn("rec-banjo --root", out)

    def test_placeholder_tags_with_a_real_file_name_are_fixed_by_name(self):
        iron = {"artist": "Iron Horse", "title": "Dead Horse", "mbid": "rec-ih", "artist_id": "ih", "options": []}
        tags = {"artist": ["Various Artists"], "title": ["Dead Horse"]}
        with tempfile.TemporaryDirectory() as root:
            path = self._file(root, "Blue", "Various Artists", "Take Me Home", "Iron Horse - Dead Horse.flac")
            stats, written, _, by_name, _ = self._process(path, root, tags, None, canon_by_name=iron)
        self.assertEqual(by_name.call_args.args[:2], ("Iron Horse", "Dead Horse"))
        self.assertEqual(written[0][:2], ("Iron Horse", "Dead Horse"))
        self.assertEqual(stats["flagged"], 0)

    def test_a_file_whose_tags_cannot_be_written_is_not_moved(self):
        canon = {"artist": "The Rolling Stones", "title": "Out of Time", "mbid": "rec", "artist_id": "rs", "options": []}
        tags = {"artist": ["Rolling Stones"], "title": ["Out Of Time (official video)"]}
        with tempfile.TemporaryDirectory() as root:
            path = self._file(root, "P", "Rolling Stones - Out Of Time (official video).mp3")
            stats, _, moved, _, _ = self._process(path, root, tags, None, canon_by_name=canon, write_ok=False)
        self.assertEqual((moved, stats["errors"], stats["applied"]), ([], 1, 0))

    def test_repair_does_not_take_another_artists_link(self):
        repair = _load_script("repair_numbered_tracks")
        san = repair.san
        frost = {"artist": "Per Frost", "title": "Albatross", "mbid": "rec-frost", "artist_id": "f", "options": []}
        coc = {"artist": "Corrosion of Conformity", "title": "Albatross", "mbid": "rec-coc", "artist_id": "c",
               "options": [{"album": "Deliverance", "type": "Album", "date": "1994", "secondary": [], "rg_id": "rg-del"}]}
        fp = {"fingerprint": "AQAD", "acoustid_id": "aid-frost", "score": 0.93, "canon": frost, "artists": ["Per Frost"], "sources": 1}
        written = []
        with tempfile.TemporaryDirectory() as root:
            self._file(root, "Metal", "05", "Deliverance", "05 - Albatross.flac")
            tags = {"artist": ["05"], "albumartist": ["Corrosion Of Conformity"], "title": ["Albatross"], "album": ["Deliverance"]}
            with patch.object(san, "read_tags", return_value=tags), patch.object(san, "fingerprint_metadata", return_value=fp), \
                 patch.object(san, "canonical_metadata", return_value=coc), \
                 patch.object(san, "write_tags", side_effect=lambda p, a, t, al, ids=None: written.append((a, t, al, ids)) or True), \
                 patch.object(san, "move_file", side_effect=lambda src, dst, base=None: dst), \
                 patch.dict(os.environ, {"PLEX_URL": "", "PLEX_TOKEN": ""}), patch("builtins.print"):
                repair.main(["--root", root, "--apply"])
        self.assertEqual((written[0][0], written[0][3]["musicbrainz_trackid"]), ("Corrosion of Conformity", "rec-coc"))
        self.assertNotIn("acoustid_id", written[0][3])

    def test_a_conflicting_id_protects_the_songs_real_entries(self):
        import listenbrainz_utils as lb
        plex = [{"title": "Blue", "items": [
            {"title": "The Dead South - Achilles", "artist": "DevilDuck Records", "mbid": "rec-tds"},
            {"title": "The Dead South - Honey You", "artist": "DevilDuck Records", "mbid": "rec-tds"}]}]
        lb_tracks = [{"title": "Achilles", "creator": "The Dead South", "mbid": "rec-achilles", "index": 0, "album": "", "duration": None},
                     {"title": "Honey You", "creator": "The Dead South", "mbid": "rec-honey", "index": 1, "album": "", "duration": None},
                     {"title": "The Dead South", "creator": "The Dead South", "mbid": "rec-tds", "index": 2, "album": "", "duration": None}]
        lb._mb_cache.clear()
        with patch("listenbrainz_utils._load_plex_playlists", return_value=plex), \
             patch("listenbrainz_utils._load_json_playlists", return_value=[]), \
             patch("listenbrainz_utils.get_lb_playlists", return_value=[{"title": "Blue", "mbid": "pl-1"}]), \
             patch("listenbrainz_utils.get_lb_playlist_tracks", return_value=lb_tracks), \
             patch("listenbrainz_utils.add_tracks_to_lb_playlist", return_value=(0, 0)) as add, \
             patch("listenbrainz_utils.remove_track_from_lb_playlist") as remove, \
             patch("listenbrainz_utils.time.sleep"):
            lb.sync_playlists_to_lb(MagicMock(), "", "tok", "user", remove_extra=True)
        remove.assert_not_called()
        add.assert_not_called()

    def test_copies_of_one_song_are_not_a_conflict(self):
        import listenbrainz_utils as lb
        for a, b in (("Hey Jude (Remastered 2015)", "Hey Jude (2009 Remaster)"), ("The Dead South - Achilles", "Achilles (Official Video)"),
                     ("Achilles", "The Dead South - Achilles")):
            self.assertEqual(lb._conflicting_ids([({"title": a}, "rec"), ({"title": b}, "rec")]), {}, (a, b))
        for a, b in (('"Goddamn" - 20 Watt Tombstone', "Goddamn"), ("Devil's Daughter (holy War)", "Devil\u2019s Daughter"),
                     ("Gunshots by Computer (Saul Williams)", "Gunshots by Computer"), ("Smooth (feat. Rob Thomas)", "Smooth ft. Rob Thomas"),
                     ("Marching the Hate Machines (Into the Sun) (feat. The Flaming Lips)",
                      "Thievery Corporation - Marching the Hate Machines (Into the Sun) ft. The Flaming Lips [Official]")):
            self.assertEqual(lb._conflicting_ids([({"title": a}, "rec"), ({"title": b}, "rec")]), {}, (a, b))
        for a, b in (("The Dead South - Achilles", "The Dead South - Honey You - [Official Music Video]"),
                     ('"Goddamn" - 20 Watt Tombstone', '"Now She\'s Gone" - 20 Watt Tombstone')):
            self.assertIn("rec", lb._conflicting_ids([({"title": a}, "rec"), ({"title": b}, "rec")]), (a, b))

    def test_track_artist_is_read_without_reloading_plex_items(self):
        import listenbrainz_utils as lb

        class Partial:
            def __init__(self):
                self.originalTitle, self.grandparentTitle = None, "Metallica"

            def __getattribute__(self, name):
                if name in ("originalTitle", "grandparentTitle") and object.__getattribute__(self, "__dict__").get(name) is None:
                    raise AssertionError("plexapi would reload the item here")
                return object.__getattribute__(self, name)
        self.assertEqual(lb._plex_track_artist(Partial()), "Metallica")

    def test_posts_are_never_resent(self):
        import listenbrainz_utils as lb
        retry = lb._session.get_adapter("https://api.listenbrainz.org").max_retries
        self.assertEqual(set(retry.allowed_methods), {"GET"})
        self.assertEqual(retry.other, 0, "errors urllib3 cannot classify are not retried either")

    def test_bracketed_real_names_are_not_placeholders(self):
        import listenbrainz_utils as lb
        dedupe = _load_script("dedupe_lb_playlists")
        self.assertFalse(lb._junk_identity({"artist": "[dunkelbunt]", "title": "Cinnamon Girl"}))
        self.assertFalse(lb._junk_identity({"artist": "Nine Inch Nails", "title": "[silence]"}))
        self.assertTrue(lb._junk_identity({"artist": "[unknown]", "title": "Sommer"}))
        self.assertTrue(lb._junk_identity({"artist": "MYTK", "title": "Various Artists"}))
        self.assertFalse(lb._junk_identity({"artist": "Various Artists", "title": "Dead Horse"}), "a compilation's album artist")
        self.assertEqual(dedupe.find_placeholders([{"creator": "[dunkelbunt]", "title": "Cinnamon Girl"},
                                                   {"creator": "Nine Inch Nails", "title": "[silence]"},
                                                   {"creator": "MYTK", "title": "Various Artists"}]), [2])


class TestPlaylistFolderLayout(unittest.TestCase):
    """`--root` on one playlist folder: a file lying loose in it, or in a folder that is not its
    artist, stays in that playlist instead of its folder being read as a playlist."""

    def test_layout_is_read_once_from_the_file_names(self):
        san = _load_script("sanitize_tracks")
        pl = "/m/Acid.Techno.Selected"
        self.assertTrue(san.root_is_playlist(pl, [
            pl + "/Overrider/It's Not Intelligent/Overrider - Timebomb.mp3",
            pl + "/Choci/Wots Appening/Choci - Wots Appening.flac",
            pl + "/Unknown Artist/Single/Unknown Artist - Tronic Rides Again.mp3",
            pl + "/Baseline/Hazchem - Overrider.mp3",
            pl + "/Nicolai Ruskin - Planet Caravan Black Sabbath Banjo.mp3"]))
        nin = "/m/Nine Inch Nails"  # a playlist of one artist, album folders straight below it
        self.assertTrue(san.root_is_playlist(nin, [nin + "/Bad Witch/Nine Inch Nails - Shit Mirror.flac",
                                                   nin + "/The Fragile/Nine Inch Nails - The Wretched.flac",
                                                   nin + "/Broken (1992)/Nine Inch Nails - Wish.flac"]))
        mash = "/m/MixMashUP"  # artist folders, a compilation, folders inside folders
        self.assertTrue(san.root_is_playlist(mash, [
            mash + "/A Plus D/Best of Bootie 2007/Party Ben - Galvanize the Empire.mp3",
            mash + "/A Plus D/Best of Bootie 2007/A Plus D - Close To Konichiwa Bitches.mp3",
            mash + "/A Plus D/Best of Bootie 2007/Go Home Productions - Rapture Riders.mp3",
            mash + "/Arular/M.I.A./Arular/M.I.A. - Sunshowers.mp3",
            mash + "/Beastie Boys/Licensed To Ill/Beastie Boys - No Sleep Till Brooklyn.mp3"]))
        music = "/m"  # every playlist folder holds several artists
        self.assertFalse(san.root_is_playlist(music, [
            f"{music}/{pl}/{artist}/Album/{artist} - Song.flac"
            for pl, artists in (("Metal", ("Limp Bizkit", "Ratt", "Kyuss")), ("Cringe.80", ("KIX", "A‐ha", "Ratt")),
                                ("Stoner.Blues.Rock", ("Kyuss", "SLIFT", "The Atomic Bitchwax")),
                                ("Nine Inch Nails", ("Nine Inch Nails",)))
            for artist in artists]))
        self.assertFalse(san.root_is_playlist(music, [music + "/Acid/B1/Filling/B1 - Gonch.mp3"]),
                         "a music folder with one playlist of one song: the depth tells")
        self.assertTrue(san.root_is_playlist(pl, [pl + "/Some Folder/Track 01.mp3"]))
        self.assertIsNone(san.root_is_playlist(pl, []))

    def test_the_folder_that_holds_quarantine_is_the_music_folder(self):
        san = _load_script("sanitize_tracks")
        dedupe = _load_script("dedupe_across_albums")
        with tempfile.TemporaryDirectory() as music:
            mash = os.path.join(music, "MixMashUP")  # compilations of mash-ups by many artists
            for comp in ("Best of Bootie 2007", "Best of Bootie 2008", "Various Artists"):
                for artist in ("Party Ben", "A Plus D", "Go Home Productions"):
                    os.makedirs(os.path.join(mash, comp, "CD1"), exist_ok=True)
                    open(os.path.join(mash, comp, "CD1", f"{artist} - Song.mp3"), "w").close()
            os.makedirs(os.path.join(music, "Nine Inch Nails", "Bad Witch"))  # an artist folder, Lidarr's layout
            open(os.path.join(music, "Nine Inch Nails", "Bad Witch", "Nine Inch Nails - Shit Mirror.flac"), "w").close()
            self.assertFalse(san.root_is_playlist(mash), "the files alone make it look like the music folder")
            os.makedirs(os.path.join(music, "_quarantine"))
            self.assertTrue(san.root_is_playlist(mash))
            self.assertFalse(san.root_is_playlist(music))
            import io
            with patch.object(sys, "argv", ["dedupe_across_albums.py", "--root", mash]), \
                    patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(dedupe.main(), 0)
            self.assertIn("Summary:", out.getvalue())

    def test_loose_file_and_foreign_folder_stay_in_the_playlist(self):
        san = _load_script("sanitize_tracks")
        pl = "/m/Acid.Techno.Selected"
        self.assertEqual(san.locate(pl, pl + "/Baseline/Hazchem - Overrider.mp3", ("Hazchem",), playlist_root=True),
                         (pl, ""))
        loose = pl + "/Nicolai Ruskin - Planet Caravan Black Sabbath Banjo.mp3"
        self.assertEqual(san.locate(pl, loose, ("Nicolai Ruskin",), playlist_root=True), (pl, ""))
        self.assertEqual(san.locate(pl, loose, ("Nicolai Ruskin",)), (pl, ""),
                         "even without a layout a loose file's base is the folder, never the file itself")
        self.assertEqual(san.build_new_path(pl, "artist_album", "Nicolai Ruskin", "Planet Caravan Black Sabbath Banjo",
                                            "", ".mp3"),
                         pl + "/Nicolai Ruskin/Single/Nicolai Ruskin - Planet Caravan Black Sabbath Banjo.mp3")

    def test_music_folder_keeps_each_file_in_its_playlist(self):
        san = _load_script("sanitize_tracks")
        nin = "/m/Nine Inch Nails/Nine Inch Nails/The Fragile/Nine Inch Nails - The Wretched.flac"
        self.assertEqual(san.locate("/m", nin, ("Nine Inch Nails",), playlist_root=False),
                         ("/m/Nine Inch Nails", "The Fragile"), "a playlist named after an artist stays a playlist")
        self.assertEqual(san.locate("/m", "/m/Metal/Ratt/Out Of The Cellar/Ratt - Wanted Man.flac", ("Ratt",),
                                    playlist_root=False), ("/m/Metal", "Out Of The Cellar"))

    def test_a_track_joins_the_folder_its_artist_already_has(self):
        san = _load_script("sanitize_tracks")
        with tempfile.TemporaryDirectory() as pl:
            for rel in ("LORN/Ask The Dust", "D‐operation Drop/Wrong Dosage", "Van Tastik/Church of the Fallen Reverend"):
                os.makedirs(os.path.join(pl, rel))
            self.assertEqual(san.build_new_path(pl, "artist_album", "Lorn", "Wrong Place", "Ask the Dust", ".mp3"),
                             os.path.join(pl, "LORN", "Ask The Dust", "Lorn - Wrong Place.mp3"))
            self.assertEqual(san.build_new_path(pl, "artist_album", "D-operation Drop", "Lowkey", "Wrong Dosage", ".mp3"),
                             os.path.join(pl, "D‐operation Drop", "Wrong Dosage", "D-operation Drop - Lowkey.mp3"))
            self.assertEqual(san.build_new_path(pl, "artist_album", "Van Tastik", "Fire", "Church of the Fallen Reverend",
                                                ".mp3"),
                             os.path.join(pl, "Van Tastik", "Church Of The Fallen Reverend", "Van Tastik - Fire.mp3"),
                             "a folder whose name breaks the naming rules is not joined")
        self.assertEqual(san.build_new_path("/no/such/folder", "artist_album", "Lorn", "Wrong Place", "B-sides", ".mp3"),
                         "/no/such/folder/Lorn/B-sides/Lorn - Wrong Place.mp3")


class TestMergeKeepsTheSpellingTheAppWrites(unittest.TestCase):
    def _folder(self, root, rel, *files):
        path = os.path.join(root, rel)
        os.makedirs(path, exist_ok=True)
        for name in files:
            open(os.path.join(path, name), "w").close()
        return path

    def _kept(self, merge, a, b, keep=()):
        firsts = {sorted(pair, key=lambda d: merge.keep_rank(d, keep))[0] for pair in ((a, b), (b, a))}
        self.assertEqual(len(firsts), 1, "the result must not depend on the order the disk lists folders in")
        return os.path.basename(firsts.pop())

    def test_kept_spelling(self):
        merge = _load_script("merge_duplicate_folders")
        with tempfile.TemporaryDirectory() as pl:
            squashed = self._folder(pl, "Lildeucedeuce/Youtube Famous", "Lil Deuce Deuce - Other.flac",
                                    "Lil Deuce Deuce - Third.flac")
            spaced = self._folder(pl, "Lil Deuce Deuce/Youtube Famous", "Lil Deuce Deuce - Asdfmovie Song.flac")
            self.assertEqual(self._kept(merge, os.path.dirname(squashed), os.path.dirname(spaced)), "Lil Deuce Deuce")
            rule = self._folder(pl, "Van Tastik/Church Of The Fallen Reverend", "Van Tastik - Fire.mp3")
            old = self._folder(pl, "Van Tastik/Church of the Fallen Reverend", "Van Tastik - A.mp3", "Van Tastik - B.mp3")
            self.assertEqual(self._kept(merge, rule, old), "Church Of The Fallen Reverend")
            caps = self._folder(pl, "LORN", "LORN - Acid Rain.flac", "LORN - Anvil.flac", "LORN - Sega.flac")
            low = self._folder(pl, "Lorn", "Lorn - Wrong Place.mp3", "Lorn - XFM Mix.mp3")
            self.assertEqual(self._kept(merge, caps, low), "LORN")
            self.assertEqual(self._kept(merge, caps, low, keep={"Lorn"}), "Lorn")


class TestDedupeAcrossAlbums(unittest.TestCase):
    ROOT = "/m/Cringe.80"

    def _t(self, rel, artist="Ratt", title="Round And Round", length=264.0, mbid="", md5="", albumartist=""):
        return {"path": f"{self.ROOT}/{rel}", "artist": artist, "title": title, "albumartist": albumartist,
                "mbid": mbid, "length": length, "md5": md5}

    def _kept(self, mod, members):
        return sorted(members, key=lambda t: mod.keep_rank(t, self.ROOT))[0]["path"].rsplit("/", 2)[-2]

    def test_same_song_on_two_albums_keeps_the_flac(self):
        mod = _load_script("dedupe_across_albums")
        groups, versions, shared = mod.find_copies([
            self._t("Ratt/Out Of The Cellar/Ratt - Round And Round.flac"),
            self._t("Ratt/Ratt Era/Ratt - Round And Round.mp3", length=265.5, mbid="x")])
        self.assertEqual([(proof, len(m)) for proof, m in groups], [("name", 2)])
        self.assertEqual(self._kept(mod, groups[0][1]), "Out Of The Cellar")
        self.assertEqual((versions, shared), ([], []))

    def test_identical_sound_whatever_the_names_and_album_beats_single(self):
        mod = _load_script("dedupe_across_albums")
        groups, _, _ = mod.find_copies([
            self._t("MFATGG/Have A Ball/MFATGG - Rocket Man.flac", "MFATGG", "Rocket Man", 195, md5="3ec1"),
            self._t("MFATGG/Single/MFATGG - Rocket Man.flac", "MFATGG", "Rocket Man", 195, md5="3ec1"),
            self._t("MFATGG/Have A Ball/02 Track.flac", "", "Track 02", 195, md5="3ec1")])
        self.assertEqual([(proof, len(m)) for proof, m in groups], [("md5", 3)])
        self.assertEqual(self._kept(mod, groups[0][1]), "Have A Ball")

    def test_an_md5_counts_only_with_the_same_known_length(self):
        mod = _load_script("dedupe_across_albums")
        # FSOL's ISDN and Lifeforms: headers without a length carry one made-up MD5 on different songs.
        headerless = [self._t(f"FSOL/ISDN/FSOL - {t}.flac", "FSOL", t, 0, md5="9f3c") for t in ("Slider", "Appendage", "Tired")]
        repaired = [self._t("FSOL/Lifeforms/FSOL - Flak.flac", "FSOL", "Flak", 371, md5="51ab"),
                    self._t("FSOL/Lifeforms/FSOL - Domain.flac", "FSOL", "Domain", 49, md5="51ab")]
        unknown = [self._t("FSOL/Lifeforms/FSOL - Cascade.flac", "FSOL", "Cascade", 0),
                   self._t("FSOL/Best Of/FSOL - Cascade.flac", "FSOL", "Cascade", 342)]
        self.assertEqual(mod.find_copies(headerless + repaired + unknown), ([], [], []),
                         "no copies, and a file without a length is no other version")

    def test_different_length_is_never_a_copy(self):
        mod = _load_script("dedupe_across_albums")
        mandinka = [self._t("Sinéad O’connor/The Lion And The Cobra/Sinéad O’connor - Mandinka.flac",
                            "Sinéad O’Connor", "Mandinka", 205),
                    self._t("Sinéad O’connor/Make More Noise/Sinéad O’connor - Mandinka.flac",
                            "Sinéad O’Connor", "Mandinka", 226, albumartist="Various Artists")]
        fsol = [self._t("FSOL/Lifeforms/FSOL - Lifeforms.flac", "FSOL", "Lifeforms", 300, mbid="1a3ad95a"),
                self._t("FSOL/Lifeforms/FSOL - Life Form Ends.flac", "FSOL", "Life Form Ends", 420, mbid="1a3ad95a")]
        groups, versions, shared = mod.find_copies(mandinka + fsol)
        self.assertEqual(groups, [])
        self.assertEqual([[t["title"] for t in v] for v in versions], [["Mandinka", "Mandinka"]])
        self.assertEqual([sorted(t["title"] for t in s) for s in shared], [["Life Form Ends", "Lifeforms"]],
                         "one id on two songs is a wrong id, not two versions")

    def test_review_keeps_one_version_and_never_a_copy_that_leaves(self):
        mod = _load_script("dedupe_across_albums")
        album_a = self._t("S/The Lion And The Cobra/S - Mandinka.flac", "S", "Mandinka", 205, md5="aa")
        album_b = self._t("S/The Lion And The Cobra (2009)/S - Mandinka.flac", "S", "Mandinka", 205, md5="aa")
        comp = self._t("S/Make More Noise/S - Mandinka.flac", "S", "Mandinka", 226, albumartist="Various Artists")
        copies, others = mod.plan(*mod.find_copies([album_a, album_b, comp])[:2], self.ROOT)
        self.assertEqual([(k["path"], [t["path"] for t, _ in leaving]) for k, leaving in copies],
                         [(album_a["path"], [album_b["path"]])])
        self.assertEqual([(k["path"], [t["path"] for t, _ in leaving]) for k, leaving in others],
                         [(album_a["path"], [comp["path"]])], "the album version stays, the compilation goes to review")

    def test_copy_suffix_and_filler_do_not_make_another_song(self):
        mod = _load_script("dedupe_across_albums")
        groups, _, _ = mod.find_copies([self._t("A/X/A - Song.flac", "A", "Song", 100),
                                     self._t("A/Y/A - Song (1).flac", "A", "Song (1)", 100.5),
                                     self._t("A/Z/A - Song (Official Video).mp3", "A", "Song (Official Video)", 101)])
        self.assertEqual([len(m) for _, m in groups], [3])

    def test_keeper_order(self):
        mod = _load_script("dedupe_across_albums")
        rank = lambda t: mod.keep_rank(t, self.ROOT)  # noqa: E731
        flac, mp3 = self._t("R/A/R - S.flac"), self._t("R/B/R - S.mp3", mbid="x")
        self.assertLess(rank(flac), rank(mp3), "a .flac stays even when only the .mp3 has an id")
        album, single = self._t("R/A/R - S.flac", mbid="x"), self._t("R/Single/R - S.flac", mbid="x")
        self.assertLess(rank(album), rank(single))
        own, comp = self._t("R/A/R - S.flac", mbid="x"), self._t("R/Now 11/R - S.flac", mbid="x", albumartist="Various Artists")
        self.assertLess(rank(own), rank(comp))

    def test_refuses_the_music_folder(self):
        mod = _load_script("dedupe_across_albums")
        with tempfile.TemporaryDirectory() as music:
            for pl in ("Metal", "Cringe.80", "Punk.Pool.Party"):
                for artist in ("Ratt", "KIX", "Rancid"):
                    os.makedirs(os.path.join(music, pl, artist, "Album"))
                    open(os.path.join(music, pl, artist, "Album", f"{artist} - Song.flac"), "w").close()
            import io
            with patch.object(sys, "argv", ["dedupe_across_albums.py", "--root", music]), \
                    patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as stop:
                    mod.main()
            self.assertEqual(stop.exception.code, 2)


class TestRectifierNoLookups(unittest.TestCase):
    """sync_playlists_to_lb.py --no-lookups: only the ids in the files count, MusicBrainz is never asked."""

    def setUp(self):
        import listenbrainz_utils
        listenbrainz_utils._mb_down_until = 0.0

    tearDown = setUp

    def _run(self, *flags):
        import io
        import listenbrainz_utils
        script = _load_script("sync_playlists_to_lb")
        summary = {"created": 0, "updated": 0, "skipped": 0, "added": 0, "removed": 0, "errors": 0}
        env = {"PLEX_URL": "http://plex.test", "PLEX_TOKEN": "t", "LISTENBRAINZ_TOKEN": "t",
               "LISTENBRAINZ_USERNAME": "u", "MUSIC_PATH": ""}
        with patch.dict(os.environ, env), \
                patch.object(sys, "argv", ["sync_playlists_to_lb.py", "--dry-run", *flags]), \
                patch.object(script, "PlexServer"), \
                patch.object(script, "sync_playlists_to_lb", return_value=summary) as sync, \
                patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(script.main(), 0)
        self.assertTrue(sync.call_args.kwargs["dry_run"])
        return listenbrainz_utils

    def test_no_lookups_never_asks_musicbrainz(self):
        lbu = self._run("--no-lookups")
        with patch.object(lbu._session, "get", side_effect=AssertionError("MusicBrainz was asked")):
            self.assertIsNone(lbu._lookup_mbid("Benji303 Test Artist", "No Stopping Test Title"),
                              "unknown, as when MusicBrainz is down: not cached as a miss")

    def test_without_the_option_lookups_stay_on(self):
        self.assertEqual(self._run()._mb_down_until, 0.0)


class TestSetAsideCopiesAreNotDownloadedAgain(unittest.TestCase):
    """A copy dedupe_across_albums.py moved to _quarantine/<playlist> or _review/<playlist> is not
    downloaded again for that playlist, even when ListenBrainz still lists it."""

    def test_a_copy_set_aside_in_the_playlist_blocks_the_download(self):
        import plex_utils
        with tempfile.TemporaryDirectory() as music:
            for rel in ("_quarantine/Ians.coole.vibes/DJ Paul Elstak/Happy Hardcore Top 100/"
                        "DJ Paul Elstak - Rainbow In The Sky.flac",
                        "_review/Ians.coole.vibes/André Van Duin/Tijdloos/André Van Duin - Ta‐ta‐ta (2).mp3"):
                path = os.path.join(music, rel)
                os.makedirs(os.path.dirname(path))
                open(path, "w").close()
            self.assertTrue(plex_utils._is_set_aside(music, "Ians.coole.vibes", "DJ Paul Elstak", "Rainbow In The Sky"))
            self.assertTrue(plex_utils._is_set_aside(music, "Ians.coole.vibes", "André Van Duin", "Ta‐ta‐ta"))
            self.assertFalse(plex_utils._is_set_aside(music, "Party.Freak", "DJ Paul Elstak", "Rainbow In The Sky"),
                             "set aside in one playlist only")
            self.assertFalse(plex_utils._is_set_aside(music, "Ians.coole.vibes", "DJ Paul Elstak", "Rainbow"))
            with patch("plex_utils.load_known_artists"), patch("plex_utils.load_mbid_index"), \
                    patch("plex_utils.createFolder"), patch("plex_utils.download_track") as download:
                plex_utils.ensure_local_files([{"title": "Rainbow In The Sky", "artist": "DJ Paul Elstak", "album": ""}],
                                              "Ians.coole.vibes", music)
                download.assert_not_called()
                plex_utils.ensure_local_files([{"title": "Rainbow In The Sky", "artist": "DJ Paul Elstak", "album": ""}],
                                              "Party.Freak", music)
                download.assert_called_once()


def _ffmpeg_encodes(*names):
    """True when ffmpeg is installed and has these encoders."""
    if not shutil.which("ffmpeg"):
        return False
    import subprocess
    listed = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return all(f" {name} " in listed for name in names)


class TestConvertAudio(unittest.TestCase):
    """convert_audio.py: a .wav or lossless .m4a becomes a .flac with the same audio, a lossy .m4a an .mp3;
    the tags the app reads come along and the source is set aside."""

    MBID = "6c608e96-9a43-4cd3-83a9-476172caaf63"

    def _wav(self, path, seed=1, tagged=False):
        """A fifth of a second of 16-bit stereo noise; returns its samples."""
        import random
        import wave
        frames = random.Random(seed).randbytes(44100 // 5 * 4)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with wave.open(path, "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(44100)
            out.writeframes(frames)
        if tagged:
            from mutagen.id3 import APIC, TALB, TIT2, TPE1, TRCK, TXXX, UFID
            from mutagen.wave import WAVE
            audio = WAVE(path)
            audio.add_tags()
            for frame in (TIT2(encoding=3, text=["Say Aha"]), TPE1(encoding=3, text=["Santogold"]),
                          TALB(encoding=3, text=["Santogold"]), TRCK(encoding=3, text=["4/12"]),
                          UFID(owner="http://musicbrainz.org", data=self.MBID.encode()),
                          TXXX(encoding=3, desc="MusicBrainz Artist Id", text=["artist-id"]),
                          APIC(encoding=3, mime="image/png", type=3, desc="", data=b"\x89PNG cover")):
                audio.tags.add(frame)
            audio.save()
        return frames

    def _m4a(self, path, codec, seed=1):
        """The same noise as an .m4a in this codec (alac, aac), tagged; returns the samples it was made from."""
        import subprocess
        from mutagen.mp4 import MP4, MP4Cover
        wav = path + ".wav"
        frames = self._wav(wav, seed=seed)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", wav, "-c:a", codec, path], check=True)
        os.remove(wav)
        audio = MP4(path)
        audio["\xa9nam"], audio["\xa9ART"], audio["\xa9alb"] = ["Karma"], ["Lorn"], ["Weigh Me Down"]
        audio["trkn"] = [(1, 6)]
        audio["----:com.apple.iTunes:MusicBrainz Track Id"] = [self.MBID.encode()]
        audio["covr"] = [MP4Cover(b"\x89PNG cover", imageformat=MP4Cover.FORMAT_PNG)]
        audio.save()
        return frames

    def _run(self, mod, music, *flags, root=None):
        import io
        with patch.dict(os.environ, {"MUSIC_PATH": music}), \
                patch.object(sys, "argv", ["convert_audio.py", "--root", root or music, *flags]), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            code = mod.main()
        return code, out.getvalue()

    def _files(self, folder):
        return sorted(os.path.relpath(os.path.join(d, f), folder) for d, _, names in os.walk(folder) for f in names)

    def _decoded(self, path):
        import subprocess
        return subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "s16le", "-"], capture_output=True).stdout

    def test_dry_run_changes_nothing_and_never_enters_set_aside_folders(self):
        mod = _load_script("convert_audio")
        with tempfile.TemporaryDirectory() as music:
            self._wav(os.path.join(music, "Cringe.80", "Santogold", "04 Say Aha.wav"), tagged=True)
            self._wav(os.path.join(music, "_quarantine", "Cringe.80", "Copy.wav"))
            self._wav(os.path.join(music, "_wav_originals", "Breaks", "Done.wav"))
            self._wav(os.path.join(music, "Breaks", ".stversions", "Old.wav"))
            before = self._files(music)
            code, out = self._run(mod, music)
            self.assertEqual(code, 0)
            self.assertIn("Found 1 file(s), 0 MB: 1 .wav, 0 .m4a", out)
            self.assertIn(f"The sources would go to {music}/_wav_originals", out)
            self.assertIn("would convert 1 (1 to .flac, 0 to .mp3), have their target next to them 0, other codec 0, "
                          "carry tags 1 (a MusicBrainz id 1)", out)
            self.assertEqual(self._files(music), before)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_same_audio_same_tags_and_the_wav_goes_to_the_music_folder(self):
        import stat
        import plex_utils
        from mutagen.flac import FLAC
        mod = _load_script("convert_audio")
        with tempfile.TemporaryDirectory() as music:
            tagged = os.path.join(music, "Cringe.80", "Santogold", "Santogold", "04 Say Aha.wav")
            plain = os.path.join(music, "Breaks", "Hustle Athletics - San Francisco.wav")
            frames = self._wav(tagged, tagged=True)
            self._wav(plain, seed=2)
            os.chmod(tagged, 0o640)

            # One playlist folder: the WAV still leaves it, for the music folder, where no Plex library looks.
            code, out = self._run(mod, music, "--apply", root=os.path.join(music, "Breaks"))
            self.assertEqual(code, 0, out)
            self.assertIn("converted 1, already converted 0, name taken 0, not the same 0, other codec 0, failed 0", out)
            self.assertEqual(self._files(os.path.join(music, "Breaks")), ["Hustle Athletics - San Francisco.flac"])
            self.assertNotIn("title", FLAC(plain[:-4] + ".flac"), "a WAV without tags gets none")

            code, out = self._run(mod, music, "--apply")
            self.assertEqual(code, 0, out)
            self.assertIn("converted 1, already converted 0", out)
            flac = tagged[:-4] + ".flac"
            self.assertEqual(self._decoded(flac), frames, "the FLAC decodes to the WAV's samples, bit for bit")
            self.assertEqual(stat.S_IMODE(os.stat(flac).st_mode), 0o640)
            audio = FLAC(flac)
            self.assertEqual(audio.tags.as_dict(), {
                "title": ["Say Aha"], "artist": ["Santogold"], "album": ["Santogold"],
                "tracknumber": ["4"], "tracktotal": ["12"],
                "musicbrainz_trackid": [self.MBID], "musicbrainz_artistid": ["artist-id"]})
            self.assertEqual([p.data for p in audio.pictures], [b"\x89PNG cover"])
            self.assertEqual(plex_utils._read_file_mbid(flac), self.MBID, "the app reads the id the WAV carried")

            self.assertEqual(self._files(music), [
                "Breaks/Hustle Athletics - San Francisco.flac",
                "Cringe.80/Santogold/Santogold/04 Say Aha.flac",
                "_wav_originals/Breaks/Hustle Athletics - San Francisco.wav",
                "_wav_originals/Cringe.80/Santogold/Santogold/04 Say Aha.wav",
                "_wav_originals/moves.tsv"])
            with open(os.path.join(music, "_wav_originals", "moves.tsv")) as fh:
                log = fh.read().splitlines()
            self.assertEqual(log[0], "date\tfrom\tto\treplaced by")
            self.assertEqual(log[2].split("\t")[1:], [
                tagged, os.path.join(music, "_wav_originals", os.path.relpath(tagged, music)), flac])

            code, out = self._run(mod, music, "--apply")
            self.assertIn("Found 0 file(s)", out, "a second run has nothing left to do")

    @unittest.skipUnless(_ffmpeg_encodes("alac", "aac", "libmp3lame"), "needs ffmpeg with ALAC, AAC and MP3 encoders")
    def test_a_lossless_m4a_becomes_a_flac_and_a_lossy_one_an_mp3(self):
        import mutagen
        import plex_utils
        from mutagen.flac import FLAC
        from mutagen.id3 import ID3
        mod = _load_script("convert_audio")
        with tempfile.TemporaryDirectory() as music:
            lossless = os.path.join(music, "Nine Inch Nails", "Y34RZ3R0R3M1X3D", "01 - Gunshots by Computer.m4a")
            lossy = os.path.join(music, "Stranger.Synths", "LORN", "Weigh Me Down", "1-1 - Karma.m4a")
            frames = self._m4a(lossless, "alac")
            self._m4a(lossy, "aac", seed=2)
            code, out = self._run(mod, music)
            self.assertIn("Found 2 file(s), 0 MB: 0 .wav, 2 .m4a", out)
            self.assertIn("would convert 2 (1 to .flac, 1 to .mp3)", out)

            code, out = self._run(mod, music, "--apply")
            self.assertEqual(code, 0, out)
            self.assertIn("converted 2, already converted 0, name taken 0, not the same 0, other codec 0, failed 0", out)
            flac, mp3 = lossless[:-4] + ".flac", lossy[:-4] + ".mp3"
            self.assertEqual(self._decoded(flac), frames, "an ALAC file loses nothing on its way to FLAC")
            tags = {"title": ["Karma"], "artist": ["Lorn"], "album": ["Weigh Me Down"], "musicbrainz_trackid": [self.MBID]}
            self.assertEqual(FLAC(flac).tags.as_dict(), dict(tags, tracknumber=["1"], tracktotal=["6"]))
            self.assertEqual([p.data for p in FLAC(flac).pictures], [b"\x89PNG cover"])
            audio = mutagen.File(mp3, easy=True)
            self.assertEqual(type(audio).__name__, "EasyMP3")
            self.assertEqual({key: audio[key] for key in audio.keys()}, dict(tags, tracknumber=["1/6"]))
            self.assertAlmostEqual(audio.info.length, 0.2, delta=0.15)
            self.assertEqual([frame.data for frame in ID3(mp3).getall("APIC")], [b"\x89PNG cover"])
            self.assertEqual((plex_utils._read_file_mbid(flac), plex_utils._read_file_mbid(mp3)), (self.MBID, self.MBID),
                             "the app reads the id from both")
            self.assertEqual(self._files(music), [
                "Nine Inch Nails/Y34RZ3R0R3M1X3D/01 - Gunshots by Computer.flac",
                "Stranger.Synths/LORN/Weigh Me Down/1-1 - Karma.mp3",
                "_m4a_originals/Nine Inch Nails/Y34RZ3R0R3M1X3D/01 - Gunshots by Computer.m4a",
                "_m4a_originals/Stranger.Synths/LORN/Weigh Me Down/1-1 - Karma.m4a",
                "_m4a_originals/moves.tsv"])

    def test_an_m4a_that_is_neither_alac_nor_aac_is_left_alone(self):
        mod = _load_script("convert_audio")
        with tempfile.TemporaryDirectory() as music:
            path = os.path.join(music, "Dark", "Odd.m4a")
            os.makedirs(os.path.dirname(path))
            with open(path, "wb") as fh:
                fh.write(b"not an MP4 file")
            code, out = self._run(mod, music)
            self.assertIn("would convert 0 (0 to .flac, 0 to .mp3), have their target next to them 0, other codec 1", out)
            with patch.object(mod, "FFMPEG", "ffmpeg"), patch.object(mod, "encode") as encode:
                code, out = self._run(mod, music, "--apply")
            encode.assert_not_called()
            self.assertEqual(code, 0)
            self.assertIn("[other codec] Dark/Odd.m4a", out)
            self.assertEqual(self._files(music), ["Dark/Odd.m4a"])

    def _fake_encode(self, src, dst, ext):
        open(dst, "wb").close()
        return ""

    def test_audio_flac_cannot_hold_exactly_is_left_alone(self):
        mod = _load_script("convert_audio")
        with tempfile.TemporaryDirectory() as music:
            self._wav(os.path.join(music, "Dark", "Float.wav"))
            with patch.object(mod, "FFMPEG", "ffmpeg"), patch.object(mod, "encode", side_effect=self._fake_encode), \
                    patch.object(mod, "audio_md5", side_effect=lambda p: "a" if p.endswith(".wav") else "b"):
                code, out = self._run(mod, music, "--apply")
            self.assertEqual(code, 0)
            self.assertIn("[not the same] Dark/Float.wav", out)
            self.assertEqual(self._files(music), ["Dark/Float.wav"], "no .flac, no leftover, the WAV in place")

    def test_ffmpeg_failure_changes_nothing_and_says_why(self):
        mod = _load_script("convert_audio")
        with tempfile.TemporaryDirectory() as music:
            self._wav(os.path.join(music, "Dark", "Broken.wav"))
            with patch.object(mod, "FFMPEG", "ffmpeg"), \
                    patch.object(mod, "encode", return_value="Invalid data found when processing input"):
                code, out = self._run(mod, music, "--apply")
            self.assertEqual(code, 1)
            self.assertIn("[failed] Dark/Broken.wav: Invalid data found when processing input", out)
            self.assertEqual(self._files(music), ["Dark/Broken.wav"])

    def test_a_file_with_the_targets_name_is_never_overwritten(self):
        mod = _load_script("convert_audio")
        with tempfile.TemporaryDirectory() as music:
            for name in ("Interrupted.wav", "Other.wav"):
                self._wav(os.path.join(music, "Dark", name))
            for name in ("Interrupted.flac", "Other.flac"):
                open(os.path.join(music, "Dark", name), "wb").close()
            md5 = {"Interrupted.wav": "1", "Interrupted.flac": "1", "Other.wav": "2", "Other.flac": "3"}
            with patch.object(mod, "FFMPEG", "ffmpeg"), patch.object(mod, "encode") as encode, \
                    patch.object(mod, "audio_md5", side_effect=lambda p: md5[os.path.basename(p)]):
                code, out = self._run(mod, music, "--apply")
            encode.assert_not_called()
            self.assertEqual(code, 0)
            self.assertIn("converted 0, already converted 1, name taken 1", out)
            self.assertIn("[name taken] Dark/Other.wav", out)
            self.assertEqual(self._files(music), [
                "Dark/Interrupted.flac", "Dark/Other.flac", "Dark/Other.wav",
                "_wav_originals/Dark/Interrupted.wav", "_wav_originals/moves.tsv"])

    def test_apply_without_ffmpeg_stops_before_touching_anything(self):
        import io
        mod = _load_script("convert_audio")
        with tempfile.TemporaryDirectory() as music:
            self._wav(os.path.join(music, "Dark", "Song.wav"))
            with patch.object(mod, "FFMPEG", ""), patch("sys.stderr", new_callable=io.StringIO) as err:
                with self.assertRaises(SystemExit) as stop:
                    self._run(mod, music, "--apply")
            self.assertEqual(stop.exception.code, 2)
            self.assertIn("ffmpeg not found", err.getvalue())
            self.assertEqual(self._files(music), ["Dark/Song.wav"])


class TestListenBrainzAnswersThatAreNotJson(unittest.TestCase):
    """On 20/12/2026 ListenBrainz answered the playlist list with a page that was not JSON, twice in 25 seconds:
    both playlist steps were skipped and the recap still said "all playlists up to date"."""

    def _resp(self, status=200, payload=None):
        resp = MagicMock(status_code=status, ok=status < 400)
        if payload is None:
            resp.json.side_effect = ValueError("Expecting value: line 1 column 1 (char 0)")
        else:
            resp.json.return_value = payload
        return resp

    @patch("listenbrainz_utils.time.sleep")
    def test_a_get_is_asked_again_until_the_answer_is_json(self, sleep):
        import listenbrainz_utils as lb
        answers = [self._resp(), self._resp(), self._resp(payload={"playlists": []})]
        with patch.object(lb._session, "request", side_effect=answers) as request:
            self.assertEqual(lb.get_lb_playlists("user", "tok"), [])
        self.assertEqual(request.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [10, 20])

    @patch("listenbrainz_utils.time.sleep")
    def test_it_gives_up_in_plain_words(self, _sleep):
        import requests
        import listenbrainz_utils as lb
        with patch.object(lb._session, "request", return_value=self._resp()) as request:
            with self.assertRaises(requests.RequestException) as failure:
                lb.get_lb_playlists("user", "tok")
        self.assertEqual(request.call_count, 4)
        self.assertIn("with something that is not JSON (HTTP 200), 4 times in a row", str(failure.exception))

    @patch("listenbrainz_utils.time.sleep")
    def test_a_post_is_never_sent_twice_and_an_error_status_is_the_callers(self, sleep):
        import listenbrainz_utils as lb
        with patch.object(lb._session, "request", return_value=self._resp()) as request:
            lb._lb_post("/1/playlist/pl-1/item/delete", "tok", {"index": 0, "count": 1})
        self.assertEqual(request.call_count, 1, "a delete sent twice removes the next song")
        with patch.object(lb._session, "request", return_value=self._resp(status=503)) as request:
            self.assertEqual(lb._lb_request("GET", "/1/user/u/playlists", "tok").status_code, 503)
        self.assertEqual(request.call_count, 1)
        sleep.assert_not_called()


class TestRecapNamesFailedSteps(unittest.TestCase):
    """A step that failed has checked nothing: the recap names it and never says "up to date"."""

    STEP_4 = "Plex playlists \u2192 ListenBrainz"
    STEP_5 = "ListenBrainz playlists \u2192 Plex downloads"

    def setUp(self):
        import plex_utils
        plex_utils.reset_stats()

    tearDown = setUp

    def _recap(self):
        import plex_utils
        with self.assertLogs(level="INFO") as logs:
            plex_utils.print_sync_recap()
        return "\n".join(logs.output)

    def test_a_failed_step_is_never_up_to_date(self):
        import plex_utils
        from common_utils import record_step_failure
        self.assertIn("Nothing to do - all playlists up to date.", self._recap())
        record_step_failure(self.STEP_4, "could not read your ListenBrainz playlists: not JSON")
        text = self._recap()
        self.assertIn("Not finished this cycle, tried again in the next one (1):", text)
        self.assertIn(f"- {self.STEP_4}: could not read your ListenBrainz playlists: not JSON", text)
        self.assertNotIn("up to date", text)
        plex_utils.reset_stats()
        self.assertIn("Nothing to do", self._recap(), "the next cycle starts clean")

    def test_both_playlist_steps_report_that_listenbrainz_did_not_answer(self):
        import requests
        import listenbrainz_utils as lb
        import main
        from common_utils import step_failures
        boom = requests.RequestException("ListenBrainz answered with something that is not JSON")
        plex = [{"title": "Metal", "items": [{"title": "Orion", "artist": "Metallica", "mbid": "rec-orion"}]}]
        with patch("listenbrainz_utils._load_plex_playlists", return_value=plex), \
                patch("listenbrainz_utils._load_json_playlists", return_value=[]), \
                patch("listenbrainz_utils.get_lb_playlists", side_effect=boom):
            summary = lb.sync_playlists_to_lb(MagicMock(), "", "tok", "user")
        with patch("main.get_lb_playlists", side_effect=boom), patch("main.ensure_local_files") as ensure:
            main.check_lb_missing_tracks(set(), set(), "tok", "user", "/music")
        ensure.assert_not_called()
        self.assertEqual(summary["errors"], 1)
        self.assertEqual([step for step, _ in step_failures], [self.STEP_4, self.STEP_5])
        self.assertNotIn("up to date", self._recap())

    @patch("main.time.sleep")
    def test_a_playlist_listenbrainz_did_not_return_is_not_called_complete(self, _sleep):
        import main
        from common_utils import step_failures
        bare = [{"title": "", "creator": "", "album": "", "index": 0, "mbid": "rec-1", "duration": None}]
        with patch("main.get_lb_playlists", return_value=[{"title": "Metal", "mbid": "pl-1"}]), \
                patch("main.get_lb_playlist_tracks", side_effect=[bare, ValueError("no names")]), \
                patch("main.ensure_local_files") as ensure, self.assertLogs(level="INFO") as logs:
            main.check_lb_missing_tracks(set(), set(), "tok", "user", "/music")
        ensure.assert_not_called()
        self.assertNotIn("in Plex", "\n".join(logs.output))
        self.assertEqual(step_failures, [
            (self.STEP_5, "1 playlist(s) not checked, ListenBrainz did not return their tracks: Metal")])


class TestIdsAreOnlyWrittenWhereTheyCanBe(unittest.TestCase):
    """On 20/12/2026 one cycle logged 87 "Could not write the fingerprint id" warnings: 82 WAV files
    ("not a Frame instance") and 5 M4A files ("not a valid key"), fingerprinted again every cycle."""

    IDENT = {"fingerprint": "AQADtEm", "duration": 215, "error": "", "match": {
        "mbid": "rec-plain", "title": "Out of Time", "artist": "The Rolling Stones", "artist_id": "rs",
        "score": 0.97, "acoustid_id": "aid-1", "sources": 40}}

    def setUp(self):
        import plex_utils
        plex_utils._sound_refused.clear()

    tearDown = setUp

    def test_a_wav_or_m4a_is_not_fingerprinted_and_said_once(self):
        import plex_utils
        with patch.object(plex_utils.acoustid, "identify") as identify, self.assertLogs(level="INFO") as logs:
            for _ in range(2):
                for path in ("/music/Breaks/Hustle Athletics - San Francisco.wav", "/music/Stranger.Synths/Karma.M4A"):
                    self.assertEqual(plex_utils.identify_file_by_sound(path, "Lorn", "Karma"), "")
        identify.assert_not_called()
        self.assertEqual(sum("convert_audio.py converts such files" in line for line in logs.output), 2)

    def test_a_dry_run_uses_the_fingerprints_id_and_leaves_the_file_alone(self):
        import plex_utils
        with patch.object(plex_utils.acoustid, "identify", return_value=self.IDENT), \
                patch.object(plex_utils.mutagen, "File") as open_file, \
                patch.object(plex_utils, "register_file_mbid") as register:
            found = plex_utils.identify_file_by_sound("/m/x.flac", "Rolling Stones", "Out Of Time", write=False)
        self.assertEqual(found, "rec-plain")
        open_file.assert_not_called()
        register.assert_not_called()

    def test_the_rectifiers_dry_run_asks_for_no_tag_writes(self):
        import listenbrainz_utils as lb
        with patch("listenbrainz_utils._load_plex_playlists", return_value=[]) as load, \
                patch("listenbrainz_utils._load_json_playlists", return_value=[]):
            lb.sync_playlists_to_lb(MagicMock(), "", "tok", "user", dry_run=True)
            self.assertIs(load.call_args.kwargs["write_ids"], False)
            lb.sync_playlists_to_lb(MagicMock(), "", "tok", "user")
            self.assertIs(load.call_args.kwargs["write_ids"], True)

    def test_a_playlist_plex_cannot_list_is_named_in_the_log(self):
        import listenbrainz_utils as lb
        broken, fine = MagicMock(title="Cinematic.Orchestra"), MagicMock(title="Metal")
        broken.items.side_effect = Exception("(500) internal_server_error; http://plex/playlists/27513/items")
        fine.items.return_value = []
        plex = MagicMock()
        plex.playlists.return_value = [broken, fine]
        with self.assertLogs(level="WARNING") as logs:
            lb._load_plex_playlists(plex, "/music", "")
        self.assertIn("Plex could not list the playlist 'Cinematic.Orchestra', so it is not synced", "\n".join(logs.output))
        fine.items.assert_called_once()


class TestUndoDownloads(unittest.TestCase):
    """undo_downloads.py: the files the last cycle's recap names as downloaded are deleted, and nothing else."""

    RECAP_AT = "2026-12-21 22:17:43"  # this recap's cycle ran 125 minutes: it started at 20:12:43

    def setUp(self):
        import plex_utils
        self.music = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.music, ignore_errors=True)
        self.addCleanup(plex_utils.reset_stats)

    def _log(self, downloaded, failed=()):
        """The app's log of a finished cycle, with the recap as the app itself prints it."""
        import plex_utils
        plex_utils.reset_stats()
        for playlist, artist, track in downloaded:
            plex_utils.track_download_success(playlist, artist, track)
        for playlist, artist, track in failed:
            plex_utils.track_download_failure(playlist, artist, track, "no YouTube video matched the title")
        with self.assertLogs(level="INFO") as logs:
            plex_utils.print_sync_recap(125 * 60)
        return ("2026-12-21 20:12:43,982 INFO: [CYCLE 1] Starting sync cycle\n"
                f"{self.RECAP_AT},960 INFO: {logs.records[-1].getMessage()}\n"
                "2026-12-21 22:17:44,001 INFO: [SLEEP] Waiting 604800s before next sync cycle...\n")

    def _file(self, playlist, artist, album, track, ext=".flac", hours=1):
        """A file where the app files a download, written this many hours after the cycle started."""
        import datetime
        import plex_utils
        safe_artist = plex_utils.sanitizeFilename(artist)
        folder = os.path.join(self.music, playlist, safe_artist, album)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{safe_artist} - {plex_utils.sanitizeFilename(track)}{ext}")
        open(path, "w").close()
        written = datetime.datetime(2026, 12, 21, 20, 12, 43).timestamp() + hours * 3600
        os.utime(path, (written, written))
        return path

    def _run(self, log, *flags):
        import io
        mod = _load_script("undo_downloads")
        stdin = io.TextIOWrapper(io.BytesIO(log.encode("utf-8")), encoding="utf-8")
        with patch.object(sys, "argv", ["undo_downloads.py", "--root", self.music, *flags]), \
                patch("sys.stdin", stdin), patch("sys.stdout", new_callable=io.StringIO) as out:
            code = mod.main()
        return code, out.getvalue()

    def test_dry_run_lists_and_apply_deletes_only_the_downloads(self):
        mine = self._file("Metal", "Monster Magnet", "Powertrip", "Space Lord")
        kept = self._file("Metal", "Monster Magnet", "Powertrip", "Tractor", hours=-24)
        alone = self._file("Funk.Stuff", "The Vane", "Single", "Beck", ext=".mp3")
        log = self._log([("Metal", "Monster Magnet", "Space Lord"), ("Funk.Stuff", "The Vane", "Beck")],
                        failed=[("Metal", "Monster Magnet", "Tractor")])

        code, out = self._run(log)
        self.assertEqual(code, 0)
        self.assertIn("Cycle started 21/12/2026 20:12, its recap lists 2 download(s).", out)
        self.assertIn("would delete  " + os.path.relpath(mine, self.music), out)
        self.assertIn("would delete 2, left alone 0", out)
        self.assertTrue(os.path.exists(mine) and os.path.exists(alone))

        code, out = self._run(log, "--apply")
        self.assertIn("deleted 2, left alone 0", out)
        self.assertFalse(os.path.exists(mine) or os.path.exists(alone))
        self.assertTrue(os.path.exists(kept))  # named in the recap as failed only, and older than the cycle
        self.assertFalse(os.path.exists(os.path.join(self.music, "Funk.Stuff", "The Vane")))  # emptied folders go
        self.assertTrue(os.path.isdir(os.path.join(self.music, "Funk.Stuff")))  # the playlist's folder stays

    def test_names_follow_the_apps_file_naming(self):
        """AC/DC is filed as ACDC and "&" as "And"; an artist or a title can hold " - " itself."""
        acdc = self._file("Metal", "AC/DC", "Back In Black", "Rock & Roll Ain't Noise Pollution")
        dash = self._file("HipHop", "Urban Dance Squad", "Single", "Inside - Outsider")
        self.assertTrue(acdc.endswith(os.path.join("ACDC", "Back In Black", "ACDC - Rock And Roll Ain't Noise Pollution.flac")))
        log = self._log([("Metal", "AC/DC", "Rock & Roll Ain't Noise Pollution"),
                         ("HipHop", "Urban Dance Squad", "Inside - Outsider")])
        code, out = self._run(log, "--apply")
        self.assertIn("deleted 2, left alone 0", out)
        self.assertFalse(os.path.exists(acdc) or os.path.exists(dash))

    def test_an_older_file_and_a_name_two_files_have_are_left_alone(self):
        old = self._file("Metal", "Pantera", "Vulgar Display Of Power", "Walk", hours=-24)
        flac = self._file("Metal", "Down", "Nola", "Bury Me In Smoke")
        mp3 = self._file("Metal", "Down", "Single", "Bury Me In Smoke", ext=".mp3")
        log = self._log([("Metal", "Pantera", "Walk"), ("Metal", "Down", "Bury Me In Smoke"),
                         ("Metal", "Kyuss", "Green Machine")])
        code, out = self._run(log, "--apply")
        self.assertIn("deleted 0, left alone 3", out)
        self.assertIn("[Metal] Pantera - Walk: its file is older than the cycle", out)
        self.assertIn("[Metal] Down - Bury Me In Smoke: 2 files have that name", out)
        self.assertIn("[Metal] Kyuss - Green Machine: no file found", out)
        self.assertTrue(os.path.exists(old) and os.path.exists(flac) and os.path.exists(mp3))

    def test_only_the_last_recap_counts_and_a_log_without_one_deletes_nothing(self):
        first = self._file("Metal", "Kyuss", "Blues For The Red Sun", "Green Machine")
        last = self._file("Metal", "Monster Magnet", "Powertrip", "Space Lord")
        log = self._log([("Metal", "Kyuss", "Green Machine")]) + self._log([("Metal", "Monster Magnet", "Space Lord")])
        code, out = self._run(log, "--apply")
        self.assertIn("deleted 1, left alone 0", out)
        self.assertTrue(os.path.exists(first))
        self.assertFalse(os.path.exists(last))

        code, out = self._run("2026-12-21 20:12:43,982 INFO: [CYCLE 1] Starting sync cycle\n", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("No cycle recap in the log", out)
        self.assertTrue(os.path.exists(first))
