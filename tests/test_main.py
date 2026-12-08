from unittest.mock import patch, MagicMock, PropertyMock
import unittest
import os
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

    @patch("plex_utils.track_exists_in_directory", return_value=True)
    @patch("plex_utils.createFolder")
    def test_skips_existing_track(self, mock_folder, mock_exists):
        from plex_utils import ensure_local_files

        tracks = [{"title": "Track A", "artist": "Artist A", "album": "Album A"}]
        ensure_local_files(tracks, "Discover Weekly", "/tmp/music")

        mock_folder.assert_called_once()
        mock_exists.assert_called_once()

    @patch("plex_utils.download_track")
    @patch("plex_utils.find_and_rename_track_by_tag", return_value=False)
    @patch("plex_utils.track_exists_in_directory", return_value=False)
    @patch("plex_utils.createFolder")
    def test_queues_download_for_missing(self, mock_folder, mock_exists, mock_rename, mock_dl):
        from plex_utils import ensure_local_files

        tracks = [{"title": "Track B", "artist": "Artist B", "album": "Album B"}]
        ensure_local_files(tracks, "Release Radar", "/tmp/music")

        mock_dl.assert_called_once()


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

    def test_sanitize_functions_match(self):
        import plex_utils

        san = self._sanitizer()
        for name in ("AC/DC", "rain_dead", "Tom & Jerry", "50 Cent", "ABBA gold", 'a#b %c @d! "e":f'):
            self.assertEqual(plex_utils.sanitizeFilename(name), san.sanitize_name(name), name)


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
        mock_tracks.return_value = [{"title": "T", "creator": "A", "album": "Al", "duration": 10.0}]

        result = generate_lb_discover_weekly("user", "token")

        mock_tracks.assert_called_once_with("new", "token", fetch_metadata=True)
        self.assertEqual(result, [{"title": "T", "artist": "A", "album": "Al", "duration": 10.0}])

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


if __name__ == "__main__":
    unittest.main()