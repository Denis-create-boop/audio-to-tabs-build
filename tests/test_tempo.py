import unittest
from dataclasses import dataclass
from audio_to_tabs.tempo import estimate_tempo


@dataclass
class Event:
    start: float


class TempoTests(unittest.TestCase):
    def test_quarter_note_pulse(self):
        result = estimate_tempo(Event(i * 0.5 + 0.12) for i in range(8))
        self.assertAlmostEqual(result.bpm, 120, delta=2)
        self.assertGreater(result.confidence, 0.5)

    def test_group_simultaneous_notes(self):
        notes = [Event(i * 0.75 + delay) for i in range(8) for delay in (0, 0.009, 0.014)]
        result = estimate_tempo(notes)
        self.assertAlmostEqual(result.bpm, 80, delta=2)

    def test_sparse_default_is_explicit(self):
        result = estimate_tempo([Event(0), Event(0.2)])
        self.assertEqual(result.bpm, 120)
        self.assertEqual(result.confidence, 0)
        self.assertIn("Мало", result.reason)


if __name__ == "__main__":
    unittest.main()
