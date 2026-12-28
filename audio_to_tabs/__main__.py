"""Entry point for the desktop application and reproducible local diagnostics."""
from __future__ import annotations

import argparse
import math
import multiprocessing
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    # PyInstaller's Windows multiprocessing hook must run before GUI/model
    # imports and argument parsing. Harmless for ordinary source invocation.
    multiprocessing.freeze_support()
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "--demucs-worker":
        from .recognition import demucs_worker
        return demucs_worker(arguments[1:])
    if not arguments:
        from .gui import main as gui_main

        gui_main()
        return 0

    parser = argparse.ArgumentParser(
        prog="audio-to-tabs", description="Offline guitar/bass tablature; no music playback."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    transcribe = commands.add_parser("transcribe", help="Transcribe a local authorized audio file")
    transcribe.add_argument("input", type=Path)
    transcribe.add_argument("--instrument", choices=("guitar", "bass"), default="guitar")
    transcribe.add_argument("--tuning", help="Open strings, lowest to highest, e.g. E2 A2 D3 G3 B3 E4")
    transcribe.add_argument("--isolated", action="store_true", help="Skip source separation")
    transcribe.add_argument("--bpm", type=float, default=None, help="Override the estimated tempo")
    transcribe.add_argument("--max-fret", type=int, default=24)
    transcribe.add_argument("--output", type=Path, required=True, help="Guitar Pro 5 (*.gp5)")
    transcribe.add_argument("--title", default="Audio to Tabs")
    transcribe.add_argument("--onset-threshold", type=float, help="Override onset sensitivity (0 < value <= 1)")
    transcribe.add_argument("--frame-threshold", type=float, help="Override note-frame sensitivity (0 < value <= 1)")
    transcribe.add_argument("--minimum-note-ms", type=float, help="Override minimum note length (10–2000 ms)")
    transcribe.add_argument("--calibrated-mix", action="store_true", help="Optional experimental mixed-recording profile; defaults unchanged")
    transcribe.add_argument("--no-melodia", action="store_true", help="Disable Basic Pitch supplementary note recovery")
    commands.add_parser("prepare-models", help="Explicitly prepare offline separator weights (may download)")
    commands.add_parser("prepare-tools", help="Explicitly prepare the local audio decoder (may download)")
    options = parser.parse_args(arguments)

    try:
        if options.command == "prepare-tools":
            from .recognition import prepare_tools
            prepare_tools(progress=lambda message: print(message, flush=True))
            print("Tool preparation completed.")
            return 0
        if options.command == "prepare-models":
            from .recognition import prepare_models

            prepare_models(progress=lambda message: print(message, flush=True))
            print("Model preparation completed.")
            return 0

        from .recognition import RecognitionSettings, calibrated_mix_settings, recognize
        from .tablature import DEFAULT_TUNINGS, build_tab, export_gp5, parse_tuning

        tuning = (
            parse_tuning(options.tuning, options.instrument)
            if options.tuning
            else DEFAULT_TUNINGS[options.instrument]
        )
        if options.output.suffix.lower() != ".gp5":
            raise ValueError("Output must have the .gp5 extension")
        if not options.output.expanduser().parent.is_dir():
            raise ValueError("Output parent directory does not exist")
        if options.bpm is not None and (not math.isfinite(options.bpm) or not 20 <= options.bpm <= 320):
            raise ValueError("BPM must be between 20 and 320")
        if not 1 <= options.max_fret <= 36:
            raise ValueError("Maximum fret must be between 1 and 36")
        profile = calibrated_mix_settings(options.instrument) if options.calibrated_mix else RecognitionSettings()
        settings = RecognitionSettings(
            options.onset_threshold if options.onset_threshold is not None else profile.onset_threshold,
            options.frame_threshold if options.frame_threshold is not None else profile.frame_threshold,
            options.minimum_note_ms if options.minimum_note_ms is not None else profile.minimum_note_ms,
            not options.no_melodia and profile.melodia_trick,
        )
        events = recognize(
            options.input,
            instrument=options.instrument,
            isolated=options.isolated,
            settings=settings,
            progress=lambda message: print(message, file=sys.stderr),
        )
        if not events:
            raise ValueError("No instrument notes detected; no tablature was fabricated.")
        from .tempo import estimate_tempo

        tempo = options.bpm
        if tempo is None:
            estimated = estimate_tempo(events)
            tempo = estimated.bpm
            print(f"Estimated tempo: {tempo:g} BPM ({estimated.confidence:.0%} heuristic confidence). {estimated.reason}", file=sys.stderr)
        score = build_tab(
            events,
            tuning,
            tempo=tempo,
            max_fret=options.max_fret,
            instrument=options.instrument,
        )
        for warning in score.warnings:
            print("Warning:", warning, file=sys.stderr)
        if not any(note.fret is not None for chord in score.chords for note in chord.notes):
            raise ValueError("No notes fit the selected tuning and fretboard.")
        export_gp5(score, options.output, title=options.title)
        print(f"Saved: {options.output} ({len(events)} detected notes)")
        return 0
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
