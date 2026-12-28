"""Reproducible tests with synthetic isolated exercise notes only."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
import wave

from audio_to_tabs.recognition import NoteEvent, RecognitionError, RecognitionCancelled, RecognitionSettings, recognize


def make_fixture(path: Path, pitches: list[int], duration=.65, gap=.2):
    """Synthesize plucked harmonic tones, not a song or protected music."""
    import numpy as np
    sample_rate = 22050
    chunks = []
    for pitch in pitches:
        frequency = 440 * 2 ** ((pitch - 69) / 12)
        t = np.arange(int(duration * sample_rate)) / sample_rate
        y = sum(np.sin(2 * np.pi * frequency * k * t) * (1 / k) ** 1.4 for k in range(1, 7))
        y *= np.minimum(t / .008, 1) * np.exp(-3 * t) * np.minimum((duration - t) / .03, 1)
        chunks.extend([y, np.zeros(int(gap * sample_rate))])
    data = np.concatenate(chunks)
    samples = (data * .55 / np.max(np.abs(data)) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(sample_rate)
        stream.writeframes(samples.tobytes())


def make_mixed_fixture(path: Path):
    """Combine two synthetic harmonic exercises; no real songs are used."""
    import numpy as np
    guitar = path.parent / "guitar-fixture.wav"
    bass = path.parent / "bass-fixture.wav"
    make_fixture(guitar, [52, 57, 64, 67])
    make_fixture(bass, [28, 33, 38, 43])

    def read(source):
        with wave.open(str(source), "rb") as stream:
            return np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2").astype(np.float32) / 32768
    audio = .55 * read(guitar) + .65 * read(bass)
    audio /= max(1, np.max(np.abs(audio)))
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(22050)
        stream.writeframes((audio * 32767).astype("<i2").tobytes())


def make_chord_fixture(path: Path):
    """A synthetic isolated simultaneous three-note guitar exercise."""
    import numpy as np
    rate = 22050
    t = np.arange(int(.7 * rate)) / rate
    audio = np.zeros_like(t)
    for pitch in [57, 60, 64]:
        f = 440 * 2 ** ((pitch - 69) / 12)
        audio += sum(np.sin(2 * np.pi * f * k * t) * (1 / k) ** 1.4 for k in range(1, 7))
    audio *= np.minimum(t / .008, 1) * np.exp(-3 * t) * np.minimum((.7 - t) / .03, 1)
    audio = np.concatenate([np.zeros(int(.2 * rate)), audio, np.zeros(int(.3 * rate))])
    audio *= .55 / np.max(np.abs(audio))
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes((audio * 32767).astype("<i2").tobytes())


class DemucsProgressTests(unittest.TestCase):
    def test_parser_split_tokens_and_monotonic_measured_percent(self):
        from audio_to_tabs.recognition import _DemucsProgressMonitor
        messages = []
        monitor = _DemucsProgressMonitor(Path("unused"), messages.append)
        monitor.feed(b"unrelated log 42%|ignored\r  0%| abc\r  4")
        monitor.feed(b"2%| abc\r  42%| repeat\r 17%| backwards")
        monitor.feed(b"\r 150%| impossible\n 99%| last")
        self.assertEqual(messages, ["Разделение микса: 0%", "Разделение микса: 42%",
                                    "Разделение микса: 99%"])
        monitor.feed(b"\r100%| actual completed")
        self.assertEqual(messages[-1], "Разделение микса: 100%")

    def test_poll_missing_and_incremental_log_no_fake_completion(self):
        from audio_to_tabs.recognition import _DemucsProgressMonitor
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "worker.log"
            messages = []
            monitor = _DemucsProgressMonitor(path, messages.append)
            monitor.poll()
            self.assertEqual(messages, [])
            path.write_bytes(b"\r  7%| elapsed")
            monitor.poll()
            monitor.poll()
            with path.open("ab") as stream:
                stream.write(b"\r 32%| elapsed")
            monitor.poll()
            self.assertEqual(messages, ["Разделение микса: 7%", "Разделение микса: 32%"])

    def test_real_process_log_reports_only_observed_progress(self):
        import sys
        from audio_to_tabs.recognition import _run_process
        with tempfile.TemporaryDirectory() as temp:
            messages = []
            log = Path(temp) / "demucs.log"
            script = "import sys,time;sys.stderr.write('\\r 2%| started');sys.stderr.flush();time.sleep(.2);sys.stderr.write('\\r 54%| later');sys.stderr.flush()"
            _run_process([sys.executable, "-c", script], log, None,
                         progress=messages.append)
            self.assertEqual(messages, ["Разделение микса: 2%", "Разделение микса: 54%"])


class LocalToolsStatusTests(unittest.TestCase):
    def test_prepared_missing_corrupt_status_and_cached_prepare_no_network(self):
        import hashlib
        from audio_to_tabs import recognition as r
        binary_data = b"synthetic decoder"
        checkpoint_data = b"synthetic checkpoint"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tools = root / "tools"
            models = root / "models"
            repo = models / "demucs"
            with patch.dict("os.environ", {"AUDIO_TO_TABS_TOOLS": str(tools),
                                     "AUDIO_TO_TABS_MODELS": str(models)}), patch(
                "sys.frozen", True, create=True
            ), patch("sys.platform", "win32"), patch.object(
                r, "_FFMPEG_BINARY_SHA256", hashlib.sha256(binary_data).hexdigest()
            ), patch.object(
                r, "_SHA256", hashlib.sha256(checkpoint_data).hexdigest()
            ), patch.object(r, "urlopen") as download:
                self.assertEqual(r.local_tools_status(), r.LocalToolsStatus(False, False))
                self.assertFalse(tools.exists())
                self.assertFalse(repo.exists())
                tools.mkdir()
                (tools / "ffmpeg.exe").write_bytes(binary_data)
                self.assertEqual(r.local_tools_status(), r.LocalToolsStatus(True, False))
                repo.mkdir(parents=True)
                (repo / r._CHECKPOINT).write_bytes(checkpoint_data)
                descriptor = repo / (r._MODEL_NAME + ".yaml")
                self.assertFalse(r.local_tools_status().demucs)
                descriptor.write_text(r._MODEL_YAML, encoding="utf-8")
                self.assertTrue(r.local_tools_status().ready)
                # Windows TEMP can use an 8.3 alias while resolve() returns the long path.
                self.assertTrue(r.prepare_models().samefile(repo))
                self.assertTrue(r.local_tools_status().ready)
                descriptor.write_bytes(b"\xff")
                self.assertEqual(r.local_tools_status(), r.LocalToolsStatus(True, False))
                descriptor.write_text(r._MODEL_YAML, encoding="utf-8")
                (tools / "ffmpeg.exe").write_bytes(b"corrupt")
                self.assertEqual(r.local_tools_status(), r.LocalToolsStatus(False, True))
                download.assert_not_called()


class FrozenToolsTests(unittest.TestCase):
    def test_analysis_never_downloads_missing_frozen_decoder(self):
        from audio_to_tabs.recognition import ffmpeg_executable
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.mp3"
            path.write_bytes(b"fixture")
            with patch.dict("os.environ", {"AUDIO_TO_TABS_TOOLS": temp}), patch(
                "sys.frozen", True, create=True
            ), patch("audio_to_tabs.recognition.urlopen") as download:
                self.assertIsNone(ffmpeg_executable())
                with self.assertRaisesRegex(RecognitionError, "prepare-tools"):
                    recognize(path, isolated=True)
                download.assert_not_called()

    def test_extract_exact_member_without_path_traversal(self):
        import hashlib
        import zipfile
        from audio_to_tabs import recognition as r
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel = root / "test.whl"
            binary = root / "ffmpeg.exe"
            sample = b"synthetic executable bytes"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr(r._FFMPEG_MEMBER, sample)
                archive.writestr("../outside.exe", b"do not extract")
            with patch.object(r, "_FFMPEG_WHEEL_SHA256", hashlib.sha256(wheel.read_bytes()).hexdigest()), patch.object(
                r, "_FFMPEG_BINARY_SHA256", hashlib.sha256(sample).hexdigest()
            ):
                r._extract_ffmpeg_wheel(wheel, binary, None)
                self.assertEqual(binary.read_bytes(), sample)
                self.assertFalse((root.parent / "outside.exe").exists())
            with self.assertRaisesRegex(RecognitionError, "Контрольная сумма пакета"):
                r._extract_ffmpeg_wheel(wheel, binary, None)
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("wrong.exe", sample)
            with patch.object(r, "_FFMPEG_WHEEL_SHA256", hashlib.sha256(wheel.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(RecognitionError, "Не найден ожидаемый"):
                    r._extract_ffmpeg_wheel(wheel, binary, None)

    def test_explicit_prepare_validated_cache_and_source_fallback(self):
        import hashlib, io, zipfile
        from audio_to_tabs import recognition as r
        sample = b"synthetic executable"
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr(r._FFMPEG_MEMBER, sample)
        wheel = payload.getvalue()
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            "os.environ", {"AUDIO_TO_TABS_TOOLS": temp}
        ), patch("sys.frozen", True, create=True), patch("sys.platform", "win32"), patch.object(
            r, "_FFMPEG_WHEEL_SHA256", hashlib.sha256(wheel).hexdigest()
        ), patch.object(r, "_FFMPEG_BINARY_SHA256", hashlib.sha256(sample).hexdigest()), patch.object(
            r, "urlopen"
        ) as download:
            response = download.return_value.__enter__.return_value
            response.geturl.return_value = r._FFMPEG_WHEEL_URL
            response.read.side_effect = [wheel, b""]
            path = r.prepare_tools()
            self.assertEqual(path.read_bytes(), sample)
            self.assertEqual(r.ffmpeg_executable(), str(path))
            self.assertEqual(r.prepare_tools(), path)
            download.assert_called_once_with(r._FFMPEG_WHEEL_URL, timeout=30)
            path.write_bytes(b"corrupt")
            self.assertIsNone(r.ffmpeg_executable())


class FrozenWorkerTests(unittest.TestCase):
    def test_command_source_and_frozen(self):
        from audio_to_tabs.recognition import _demucs_command
        from sys import executable
        source, output, repo, log = map(Path, ("input.wav", "stems", "models", "worker.log"))
        with patch("sys.frozen", False, create=True):
            cmd = _demucs_command(source, "guitar", output, repo, log)
            self.assertEqual(cmd, [executable, "-m", "demucs", "-n", "htdemucs_6s",
                "--repo", str(repo), "-d", "cpu", "--shifts", "0", "-j", "1",
                "--two-stems", "guitar", "--out", str(output), str(source)])
        with patch("sys.frozen", True, create=True):
            cmd = _demucs_command(source, "bass", output, repo, log)
            self.assertEqual(cmd, [executable, "--demucs-worker", "--source", str(source),
                "--instrument", "bass", "--out", str(output), "--log", str(log)])

    def test_frozen_separator_suppresses_child_splash(self):
        from audio_to_tabs.recognition import _separate
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "input.wav"
            decoder = root / "ffmpeg.exe"
            decoder.write_bytes(b"fixture")
            stem = root / "stems" / "htdemucs_6s" / "input" / "bass.wav"
            stem.parent.mkdir(parents=True)
            stem.touch()
            with patch("sys.frozen", True, create=True), patch.dict(
                "os.environ", {"PYINSTALLER_SUPPRESS_SPLASH_SCREEN": "0"}
            ), patch("audio_to_tabs.recognition._offline_repo", return_value=root), patch(
                "audio_to_tabs.recognition.ffmpeg_executable", return_value=str(decoder)
            ), patch("importlib.util.find_spec", return_value=object()), patch(
                "audio_to_tabs.recognition._run_process"
            ) as run:
                self.assertEqual(_separate(source, "bass", root, None, None), stem)
                self.assertEqual(run.call_args.kwargs["env"]["PYINSTALLER_SUPPRESS_SPLASH_SCREEN"], "1")
                self.assertEqual(run.call_args.kwargs["progress_log"], root / "demucs-worker.log")
                self.assertEqual(os.environ["PYINSTALLER_SUPPRESS_SPLASH_SCREEN"], "0")

    def test_worker_dispatch_without_gui(self):
        from audio_to_tabs.__main__ import main
        with patch("multiprocessing.freeze_support") as freeze, patch(
            "audio_to_tabs.recognition.demucs_worker", return_value=7
        ) as worker:
            self.assertEqual(main(["--demucs-worker", "--instrument", "guitar"]), 7)
            freeze.assert_called_once()
            worker.assert_called_once_with(["--instrument", "guitar"])

    def test_windowed_worker_missing_checkpoint_no_download(self):
        from audio_to_tabs.recognition import demucs_worker
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.wav"
            path.write_bytes(b"fixture")
            log = Path(temp) / "worker.log"
            with patch.dict("os.environ", {"AUDIO_TO_TABS_MODELS": temp}), patch(
                "audio_to_tabs.recognition.urlopen"
            ) as download, patch("sys.stdout", None), patch("sys.stderr", None):
                status = demucs_worker(["--source", str(path), "--instrument", "bass",
                    "--out", str(Path(temp) / "stems"), "--log", str(log)])
            self.assertEqual(status, 2)
            self.assertIn("Локальные веса Demucs", log.read_text(encoding="utf-8"))
            download.assert_not_called()


@unittest.skipUnless(os.environ.get("AUDIO_TO_TABS_RUN_DEMUCS_TESTS") == "1",
                     "Optional CPU model test; prepare the official weights first.")
class FrozenWorkerModelTest(unittest.TestCase):
    def test_source_internal_worker_actual_cached_model(self):
        import subprocess
        import sys
        from audio_to_tabs.recognition import ffmpeg_executable
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "synthetic.wav"
            make_fixture(source, [33, 38], duration=.4, gap=.1)
            log = root / "worker.log"
            out = root / "stems"
            env = os.environ.copy()
            # Demucs can read WAV directly via torchaudio. Supply bundled
            # ffmpeg on PATH too, exactly as the production launcher does.
            import shutil
            ffmpeg = ffmpeg_executable()
            if ffmpeg is not None and not shutil.which("ffmpeg"):
                tool_dir = root / "tools"
                tool_dir.mkdir()
                shutil.copy2(ffmpeg, tool_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"))
                env["PATH"] = str(tool_dir) + os.pathsep + env.get("PATH", "")
            proc = subprocess.run([sys.executable, "-m", "audio_to_tabs",
                "--demucs-worker", "--source", str(source), "--instrument", "bass",
                "--out", str(out), "--log", str(log)],
                env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
            self.assertEqual(proc.returncode, 0, log.read_text(encoding="utf-8") if log.exists() else proc.stderr)
            stem = out / "htdemucs_6s" / "synthetic" / "bass.wav"
            self.assertGreater(stem.stat().st_size, 44)


class RecognitionValidationTests(unittest.TestCase):
    def test_sensitivity_defaults_and_validation(self):
        defaults = RecognitionSettings()
        self.assertEqual(defaults.prediction_kwargs("guitar"), {
            "onset_threshold": .5, "frame_threshold": .3,
            "minimum_note_length": 85.0, "melodia_trick": True})
        self.assertEqual(defaults.prediction_kwargs("bass"), {
            "onset_threshold": .6, "frame_threshold": .48,
            "minimum_note_length": 110.0, "melodia_trick": True})
        for kwargs in (
            {"onset_threshold": 0}, {"onset_threshold": float("nan")},
            {"onset_threshold": True}, {"frame_threshold": 1.01},
            {"frame_threshold": "0.5"}, {"minimum_note_ms": 9},
            {"minimum_note_ms": float("inf")}, {"minimum_note_ms": 2001},
            {"melodia_trick": 1},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                RecognitionSettings(**kwargs)
        custom = RecognitionSettings(.7, .42, 125, False)
        self.assertEqual(custom.prediction_kwargs("bass"), {
            "onset_threshold": .7, "frame_threshold": .42,
            "minimum_note_length": 125, "melodia_trick": False})

    def test_custom_settings_reach_model_without_filtering_notes(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.wav"
            path.write_bytes(b"fixture")
            events = [(0.01, .09, 28, .2, None), (.02, .10, 40, .1, None)]
            with patch("audio_to_tabs.recognition._decode", return_value=path), patch(
                "audio_to_tabs.recognition._load_basic_pitch"
            ) as load:
                from unittest.mock import Mock
                model = object()
                predict = Mock(return_value=({}, None, events))
                load.return_value = (predict, model)
                got = recognize(path, "bass", True, settings=RecognitionSettings(.7, .4, 60, False))
                predict.assert_called_once_with(str(path), model, onset_threshold=.7,
                    frame_threshold=.4, minimum_note_length=60, melodia_trick=False)
                # The result preserves model candidates, including a weak/octave note;
                # no guess-based suppression hides potentially real chord tones.
                self.assertEqual([(n.midi, n.confidence) for n in got], [(28, .2), (40, .1)])

    def test_calibrated_mix_opt_in_keeps_defaults(self):
        from audio_to_tabs.recognition import calibrated_mix_settings, RecognitionSettings
        self.assertEqual(calibrated_mix_settings("guitar").prediction_kwargs("guitar")["minimum_note_length"],65)
        bass=calibrated_mix_settings("bass")
        self.assertEqual((bass.onset_threshold,bass.frame_threshold,bass.minimum_note_ms),(.5,.4,85))
        self.assertEqual(RecognitionSettings().prediction_kwargs("bass")["minimum_note_length"],110)
        with self.assertRaises(ValueError):
            calibrated_mix_settings("drums")

    def test_bad_path(self):
        with self.assertRaises(RecognitionError):
            recognize("no-such-recording.wav", "guitar", True)

    def test_wrong_instrument(self):
        with self.assertRaises(ValueError):
            recognize("no-such-recording.wav", "drums", True)

    def test_cancel(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.wav"
            path.write_bytes(b"fixture")
            with self.assertRaises(RecognitionCancelled):
                recognize(path, isolated=True, cancel=lambda: True)

    def test_offline_missing_model_never_downloads(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "x.wav"
            path.write_bytes(b"fixture")
            with patch.dict("os.environ", {"AUDIO_TO_TABS_MODELS": temp}), patch(
                "audio_to_tabs.recognition.urlopen"
            ) as download:
                with self.assertRaisesRegex(RecognitionError, "Локальные веса Demucs"):
                    recognize(path, isolated=False)
                download.assert_not_called()


@unittest.skipUnless(os.environ.get("AUDIO_TO_TABS_RUN_MODEL_TESTS") == "1",
                     "Optional Basic Pitch ONNX inference tests; install model dependencies first.")
class ActualModelTests(unittest.TestCase):
    def check_instrument(self, instrument, expected):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / f"{instrument}-synthetic.wav"
            make_fixture(path, expected)
            with patch("audio_to_tabs.recognition.urlopen") as download, patch(
                "audio_to_tabs.recognition._separate"
            ) as separate:
                result = recognize(path, instrument, isolated=True)
                download.assert_not_called()
                separate.assert_not_called()
        for i, midi in enumerate(expected):
            self.assertTrue(any(note.midi == midi and abs(note.start - i * .85) < .15 for note in result),
                            f"Missing p={midi}, onset={i*.85}: {result}")
        self.assertTrue(all(isinstance(n, NoteEvent) and 0 <= n.confidence <= 1 and n.end > n.start for n in result))
        return result

    def test_actual_guitar_onnx(self):
        self.assertEqual(len(self.check_instrument("guitar", [52, 57, 64, 67])), 4)

    def test_actual_bass_onnx(self):
        # Assert recall of every known onset, not perfect precision. Basic
        # Pitch can report octaves/harmonic fragments on a bass-like signal.
        self.check_instrument("bass", [28, 33, 38, 43])

    def test_actual_polyphonic_guitar_onnx(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "chord.wav"
            make_chord_fixture(path)
            notes = recognize(path, "guitar", isolated=True)
        for midi in [57, 60, 64]:
            self.assertTrue(any(note.midi == midi and abs(note.start - .2) < .15 for note in notes), notes)


@unittest.skipUnless(os.environ.get("AUDIO_TO_TABS_RUN_DEMUCS_TESTS") == "1",
                     "Optional CPU model test; prepare the official weights first.")
class ActualDemucsTests(unittest.TestCase):
    def test_both_cached_six_stem_branches(self):
        # No model preparation or download is performed by tests. The
        # cached model is checked by recognize before starting separation.
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "mix.wav"
            make_mixed_fixture(path)
            for instrument, expected in [("guitar", [52, 57, 64, 67]), ("bass", [28, 33, 38, 43])]:
                with self.subTest(instrument=instrument), patch("audio_to_tabs.recognition.urlopen") as download:
                    notes = recognize(path, instrument, isolated=False)
                    download.assert_not_called()
                    print("Demucs+Basic Pitch", instrument,
                          [(n.midi, round(n.start, 2), round(n.confidence, 2)) for n in notes])
                    # This is a pipeline/recall smoke check, not a precision
                    # guarantee. Some bleed/harmonic fragments are expected.
                    self.assertTrue(notes)
                    self.assertGreaterEqual(sum(any(n.midi == midi for n in notes) for midi in expected), 3)


if __name__ == "__main__":
    unittest.main()
