"""MIDI compatibility shims and the audio-backend contract.

These are cheap static checks, but they lock in two real regressions:
  * mido's data-byte check must actually be relaxed (old 8-bit .kar files);
  * every audio backend must expose `is_playing()` (MP3Player was missing it,
    which raised AttributeError while an MP3 was playing).
"""
import unittest


class TestMidoDataBytePatch(unittest.TestCase):
    def test_patch_is_applied(self):
        from mido.messages import checks

        # 200 is an invalid 7-bit data byte; unpatched mido raises ValueError.
        checks.check_data_byte(200)

    def test_have_mido_flag_matches_reality(self):
        import mido  # noqa: F401

        from megaoke.core.config import HAVE_MIDO

        self.assertTrue(HAVE_MIDO)


class TestAudioBackendContract(unittest.TestCase):
    def test_mp3_player_exposes_is_playing(self):
        from megaoke.media.audio import MP3Player

        self.assertTrue(hasattr(MP3Player, "is_playing"),
                        "MP3Player.is_playing() is called by KaraokeApp")

    def test_midi_players_expose_is_playing(self):
        from megaoke.media.audio import MidiSFXPlayer, MidiPlayerThread

        self.assertTrue(hasattr(MidiPlayerThread, "is_alive"))
        self.assertTrue(hasattr(MidiSFXPlayer, "is_playing"))


if __name__ == "__main__":
    unittest.main()
