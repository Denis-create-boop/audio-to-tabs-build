"""Actual offline audio-to-GP5 tests using procedurally generated note exercises.

Set AUDIO_TO_TABS_RUN_MODEL_TESTS=1 to run bundled Basic Pitch ONNX inference.
No copyrighted recording, web request, or model download is involved.
"""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
import wave

from audio_to_tabs.__main__ import main


def write_exercise(path: Path, pitches: tuple[int, ...], instrument: str) -> None:
    import numpy as np
    sample_rate = 22050
    length, gap = 0.65, 0.2
    silence = np.zeros(int(sample_rate * gap))
    parts = [silence]
    for midi in pitches:
        frequency = 440.0 * (2 ** ((midi - 69) / 12))
        t = np.arange(int(sample_rate * length)) / sample_rate
        # A finite, isolated pluck made only from its fundamental, harmonics,
        # and a decaying envelope. These are isolated practice notes, not music.
        partials = 5 if instrument == "bass" else 7
        signal = sum(
            (1 / (harmonic ** 1.35)) * np.sin(2 * np.pi * harmonic * frequency * t)
            * np.exp(-t * (4 + 0.45 * harmonic))
            for harmonic in range(1, partials + 1)
        )
        attack = np.minimum(1, t / 0.012)
        release = np.minimum(1, np.maximum(0, length - t) / 0.06)
        signal *= attack * release
        signal *= 0.78 / max(1e-8, np.max(np.abs(signal)))
        parts.extend([signal, silence])
    data = np.concatenate(parts)
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(sample_rate)
        file.writeframes(np.rint(data * 32767).astype("<i2").tobytes())


class CliTests(unittest.TestCase):
    def test_invalid_file_is_not_fabricated(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "missing.wav"
            output = Path(folder) / "output.gp5"
            with contextlib.redirect_stderr(io.StringIO()):
                result = main(["transcribe", str(missing), "--isolated", "--output", str(output)])
            self.assertEqual(result, 2)
            self.assertFalse(output.exists())

    def test_wrong_output_extension(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "output.txt"
            with contextlib.redirect_stderr(io.StringIO()):
                result = main(["transcribe", "missing.wav", "--isolated", "--output", str(output)])
            self.assertEqual(result, 2)
            self.assertFalse(output.exists())

    def test_invalid_sensitivity_cannot_export(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "output.gp5"
            for flag, value in (("--onset-threshold", "0"), ("--frame-threshold", "nan"),
                                ("--minimum-note-ms", "5")):
                with self.subTest(flag=flag), contextlib.redirect_stderr(io.StringIO()) as err:
                    result = main(["transcribe", "missing.wav", "--isolated", "--output",
                                   str(output), flag, value])
                    self.assertEqual(result, 2)
                    self.assertFalse(output.exists())

    @unittest.skipUnless(os.environ.get("AUDIO_TO_TABS_RUN_MODEL_TESTS") == "1", "enable actual bundled model inference explicitly")
    def test_actual_isolated_guitar_and_bass_to_gp5(self):
        import guitarpro
        from guitarpro.models import NoteType
        from audio_to_tabs.tablature import DEFAULT_TUNINGS

        cases = {
            "guitar": (52, 57, 64, 67),
            "bass": (28, 33, 38, 43),
        }
        with tempfile.TemporaryDirectory() as folder:
            for instrument, expected in cases.items():
                with self.subTest(instrument=instrument):
                    source = Path(folder) / (instrument + ".wav")
                    output = Path(folder) / (instrument + ".gp5")
                    write_exercise(source, expected, instrument)
                    result = main(["transcribe", str(source), "--instrument", instrument,
                                   "--isolated", "--bpm", "120", "--output", str(output)])
                    self.assertEqual(result, 0)
                    self.assertTrue(output.exists())
                    song = guitarpro.parse(str(output))
                    self.assertEqual(song.versionTuple, (5, 1, 0))
                    self.assertEqual(song.tempo, 120)
                    self.assertEqual([s.value for s in song.tracks[0].strings],
                                     list(reversed(DEFAULT_TUNINGS[instrument])))
                    notes = [
                        n.realValue
                        for measure in song.tracks[0].measures
                        for beat in measure.voices[0].beats
                        for n in beat.notes
                        if n.type == NoteType.normal
                    ]
                    # We require that every intended pitch reaches the real GP5.
                    # Extra harmonics, if any, are reported; this is not a score
                    # of accuracy on songs or a claim of perfect transcription.
                    self.assertTrue(set(expected).issubset(notes), (expected, notes))
                    # Exercise the actual CLI with opt-in experimental profile.
                    alternate=Path(folder)/(instrument+"-calibrated.gp5")
                    result=main(["transcribe",str(source),"--instrument",instrument,
                                 "--isolated","--bpm","120","--calibrated-mix","--output",str(alternate)])
                    self.assertEqual(result,0)
                    alt=guitarpro.parse(str(alternate))
                    alt_pitches={n.realValue for m in alt.tracks[0].measures for beat in m.voices[0].beats
                                 for n in beat.notes if n.type==NoteType.normal}
                    self.assertTrue(set(expected).issubset(alt_pitches),(expected,alt_pitches))
                    print(f"{instrument}: expected {expected}; GP5 attack notes {notes}", flush=True)


if __name__ == "__main__":
    unittest.main()
