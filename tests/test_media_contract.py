"""Media seam, path resolution and MIDI-device failover.

These are the pieces that let the VLC backend be swapped and let a machine keep
playing after the loopMIDI/88emu chain disappears - all verifiable without
audio hardware.
"""
import os
import unittest

from megaoke.core import paths
from megaoke.media import midi_devices
from megaoke.media.midi_devices import BASS_PORT_0, BASS_PORT_1, DEFAULT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestPaths(unittest.TestCase):
    def test_app_root_is_repo_root_in_source_runs(self):
        self.assertEqual(paths.app_root(), ROOT)

    def test_app_root_contains_package(self):
        self.assertTrue(os.path.isdir(os.path.join(paths.app_root(), "megaoke")))

    def test_asset_path_points_inside_assets(self):
        expected = os.path.join(ROOT, "assets", "icons")
        self.assertEqual(paths.asset_path("icons"), expected)

    def test_resource_path_uses_app_root_when_not_frozen(self):
        self.assertEqual(
            paths.resource_path("Changelogs.md"),
            os.path.join(ROOT, "Changelogs.md"),
        )

    def test_config_and_paths_agree(self):
        from megaoke.core import config

        self.assertEqual(config.APP_ROOT, paths.app_root())


class TestVlcRuntime(unittest.TestCase):
    def test_prepare_is_idempotent_and_returns_a_directory(self):
        from megaoke.media import vlc_runtime

        first = vlc_runtime.prepare(force=True)
        second = vlc_runtime.prepare()
        self.assertEqual(first, second)
        self.assertTrue(os.path.isdir(first))

    def test_never_points_the_plugin_path_at_a_missing_folder(self):
        """A bogus VLC_PLUGIN_PATH makes libvlc_new() return NULL (no video/MP3)."""
        from megaoke.core.paths import app_root
        from megaoke.media import vlc_runtime

        bundled = os.path.isfile(os.path.join(app_root(), "vlc", vlc_runtime._LIB_NAME))
        os.environ.pop("VLC_PLUGIN_PATH", None)
        base = vlc_runtime.prepare(force=True)

        if bundled:
            self.assertEqual(os.environ.get("VLC_PLUGIN_PATH"),
                             os.path.join(base, "plugins"))
        else:
            self.assertIsNone(
                os.environ.get("VLC_PLUGIN_PATH"),
                "a system VLC install must not be given a non-existent plugin path")

    def test_is_usable_is_boolean_and_cached(self):
        from megaoke.media import vlc_runtime

        first = vlc_runtime.is_usable()
        self.assertIsInstance(first, bool)
        self.assertEqual(first, vlc_runtime.is_usable())


class TestAudioContract(unittest.TestCase):
    def test_mp3_player_implements_every_audio_source_member(self):
        from megaoke.media.audio import MP3Player
        from megaoke.media.ports import AudioSource

        members = [name for name in dir(AudioSource) if not name.startswith("_")]
        self.assertTrue(members, "AudioSource protocol exposes no members")
        missing = [name for name in members if not hasattr(MP3Player, name)]
        self.assertEqual(missing, [], f"MP3Player is missing: {missing}")

    def test_both_video_backends_implement_the_contract(self):
        from megaoke.media.ports import VideoSource
        from megaoke.media.video import VideoWorker
        from megaoke.media.video_cv import CvVideoWorker

        members = [name for name in dir(VideoSource) if not name.startswith("_")]
        for backend in (VideoWorker, CvVideoWorker):
            missing = [name for name in members if not hasattr(backend, name)]
            self.assertEqual(missing, [], f"{backend.__name__} is missing: {missing}")


class TestMidiDeviceFailover(unittest.TestCase):
    def test_exact_name_is_kept(self):
        self.assertEqual(
            midi_devices.resolve_output_name("loopMIDI Port", ["loopMIDI Port", BASS_PORT_0]),
            ("loopMIDI Port", False),
        )

    def test_case_insensitive_match(self):
        self.assertEqual(
            midi_devices.resolve_output_name("loopmidi port", ["loopMIDI Port"]),
            ("loopMIDI Port", True),
        )

    def test_substring_match_for_emulator_inputs(self):
        self.assertEqual(
            midi_devices.resolve_output_name("88emu MIDI IN", ["88emu MIDI IN B"]),
            ("88emu MIDI IN B", True),
        )

    def test_missing_port_falls_back_to_bassmidi(self):
        self.assertEqual(
            midi_devices.resolve_output_name("loopMIDI Port", [BASS_PORT_0, BASS_PORT_1]),
            (BASS_PORT_0, True),
        )

    def test_secondary_slot_prefers_port_1(self):
        self.assertEqual(
            midi_devices.resolve_output_name("88emu MIDI IN B", [BASS_PORT_0, BASS_PORT_1], port_index=1),
            (BASS_PORT_1, True),
        )

    def test_other_slot_is_used_when_preferred_one_missing(self):
        self.assertEqual(
            midi_devices.resolve_output_name("loopMIDI Port", [BASS_PORT_1]),
            (BASS_PORT_1, True),
        )

    def test_no_devices_at_all_uses_default(self):
        self.assertEqual(
            midi_devices.resolve_output_name("loopMIDI Port", []),
            (DEFAULT, True),
        )

    def test_default_stays_default_without_devices(self):
        self.assertEqual(
            midi_devices.resolve_output_name("Default", []),
            (DEFAULT, False),
        )

    def test_empty_configuration_picks_a_bass_port(self):
        self.assertEqual(
            midi_devices.resolve_output_name("", [BASS_PORT_0]),
            (BASS_PORT_0, True),
        )

    def test_none_entries_in_device_list_are_ignored(self):
        self.assertEqual(
            midi_devices.resolve_output_name("loopMIDI Port", [None, "", BASS_PORT_0]),
            (BASS_PORT_0, True),
        )


if __name__ == "__main__":
    unittest.main()
