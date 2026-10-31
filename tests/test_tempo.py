"""Tempo-map maths — the clock the lyrics, MIDI and video sync all depend on."""
import unittest

from megaoke.karaoke.tempo_utils import (
    DEFAULT_MPQN,
    bpm_to_mpqn,
    build_tempo_map,
    get_active_tempo_entry,
    get_current_bpm,
    mpqn_to_bpm,
    ms_to_tick,
    tick_to_ms,
)

PPQN = 480


class TestMpqnConversions(unittest.TestCase):
    def test_default_is_120_bpm(self):
        self.assertAlmostEqual(mpqn_to_bpm(500_000), 120.0)

    def test_roundtrip(self):
        for bpm in (60, 90, 120, 200):
            self.assertAlmostEqual(mpqn_to_bpm(bpm_to_mpqn(bpm)), bpm)


class TestTempoMap(unittest.TestCase):
    def test_constant_tempo(self):
        tempo_map = build_tempo_map([(0, 500_000)], PPQN)
        self.assertEqual(len(tempo_map), 1)
        self.assertAlmostEqual(tick_to_ms(tempo_map, 0, PPQN), 0.0)
        self.assertAlmostEqual(tick_to_ms(tempo_map, PPQN, PPQN), 500.0)
        self.assertAlmostEqual(tick_to_ms(tempo_map, PPQN * 4, PPQN), 2000.0)

    def test_tempo_change_is_applied_from_its_own_tick(self):
        # 120 bpm for one beat, then 240 bpm for the next beat.
        tempo_map = build_tempo_map([(0, 500_000), (PPQN, 250_000)], PPQN)
        self.assertAlmostEqual(tick_to_ms(tempo_map, PPQN, PPQN), 500.0)
        self.assertAlmostEqual(tick_to_ms(tempo_map, PPQN * 2, PPQN), 750.0)

    def test_unsorted_events_are_sorted(self):
        tempo_map = build_tempo_map([(PPQN, 250_000), (0, 500_000)], PPQN)
        self.assertEqual([e["tick"] for e in tempo_map], [0, PPQN])

    def test_missing_tick_zero_gets_default_tempo(self):
        tempo_map = build_tempo_map([(PPQN, 250_000)], PPQN)
        self.assertEqual(tempo_map[0]["tick"], 0)
        self.assertEqual(tempo_map[0]["mpqn"], DEFAULT_MPQN)

    def test_empty_map_is_safe(self):
        self.assertEqual(tick_to_ms([], 1234, PPQN), 0.0)
        self.assertIsNone(get_active_tempo_entry([], 1234))

    def test_bpm_at_tick(self):
        tempo_map = build_tempo_map([(0, 500_000), (PPQN, 250_000)], PPQN)
        self.assertAlmostEqual(get_current_bpm(tempo_map, 0), 120.0)
        self.assertAlmostEqual(get_current_bpm(tempo_map, PPQN), 240.0)

    def test_tick_ms_roundtrip(self):
        tempo_map = build_tempo_map([(0, 500_000), (PPQN * 2, 300_000)], PPQN)
        for tick in (0, 100, PPQN, PPQN * 2, PPQN * 3, PPQN * 7):
            ms = tick_to_ms(tempo_map, tick, PPQN)
            self.assertAlmostEqual(ms_to_tick(tempo_map, ms, PPQN), tick, places=6)


if __name__ == "__main__":
    unittest.main()
