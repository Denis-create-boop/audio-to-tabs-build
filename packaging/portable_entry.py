"""Frozen GUI and diagnostic entry point. User does not need Python or pip."""
from __future__ import annotations

import contextlib
import json
import math
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import traceback
import wave


def write_exercise(path: Path, pitches: tuple[int, ...], instrument: str) -> None:
    # Synthetic isolated practice notes, never real music or user inputs.
    import numpy as np
    rate = 22050
    length, gap = .65, .2
    silence = np.zeros(int(rate * gap)); parts = [silence]
    for midi in pitches:
        f = 440 * 2 ** ((midi - 69) / 12)
        t = np.arange(int(rate * length)) / rate
        signal = sum(k ** -1.35 * np.sin(2 * np.pi * k * f * t)
                     * np.exp(-t * (4 + .45 * k)) for k in range(1, 6 if instrument == 'bass' else 8))
        signal *= np.minimum(1, t / .012) * np.minimum(1, np.maximum(0, length-t) / .06)
        signal *= .78 / max(1e-8, np.max(np.abs(signal)))
        parts.extend((signal, silence))
    with wave.open(str(path), 'wb') as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(rate)
        wav.writeframes(np.rint(np.concatenate(parts) * 32767).astype('<i2').tobytes())


def frozen_smoke(result: Path, *, mixed: bool = False) -> int:
    """Run real bundled GUI/ONNX/GP5; optional local Demucs worker integration.

    This is not a quality guarantee or network isolation. It denies Python-level
    networking in this process only; model preparation runs separately beforehand.
    """
    status = {'success': False, 'frozen': bool(getattr(sys, 'frozen', False)), 'mixed': mixed}
    result.parent.mkdir(parents=True, exist_ok=True)
    code = 1
    with result.with_suffix('.log').open('w', encoding='utf-8') as log:
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            try:
                if not status['frozen']:
                    raise RuntimeError('Smoke requires the frozen executable')
                import socket
                from unittest.mock import patch
                import tkinter as tk
                import guitarpro
                from guitarpro.models import NoteType
                from audio_to_tabs.__main__ import main
                from audio_to_tabs.recognition import ffmpeg_executable, recognize
                from audio_to_tabs.tablature import DEFAULT_TUNINGS
                from audio_to_tabs.gui import Application
                import torch, torchaudio, onnxruntime, numpy, numba
                status['runtime'] = {'python': sys.version, 'torch': torch.__version__,
                    'torchaudio': torchaudio.__version__, 'onnxruntime': onnxruntime.__version__}
                root = tk.Tk(); root.withdraw(); app=Application(root); root.update_idletasks(); app._close()
                if not ffmpeg_executable():
                    raise RuntimeError('FFmpeg not prepared; run prepare-tools before smoke')
                status['gui_tk'] = True
                def no_network(*args, **kwargs):
                    raise RuntimeError('Unexpected Python-level network request during analysis')
                with tempfile.TemporaryDirectory(prefix='audio-tabs-frozen-smoke-') as folder, \
                    patch.object(socket.socket, 'connect', no_network), \
                    patch.object(socket, 'create_connection', no_network):
                    work=Path(folder)
                    for instrument, expected in (('guitar',(52,57,64,67)), ('bass',(28,33,38,43))):
                        source=work/(instrument+'.wav'); output=work/(instrument+'.gp5')
                        write_exercise(source,expected,instrument)
                        rc=main(['transcribe',str(source),'--instrument',instrument,'--isolated','--bpm','120','--output',str(output)])
                        if rc != 0: raise RuntimeError(f'{instrument} transcription failed: {rc}')
                        score=guitarpro.parse(str(output))
                        notes={n.realValue for m in score.tracks[0].measures for b in m.voices[0].beats for n in b.notes if n.type == NoteType.normal}
                        if score.versionTuple != (5,1,0) or score.tempo != 120 or list(reversed(DEFAULT_TUNINGS[instrument])) != [s.value for s in score.tracks[0].strings] or not set(expected).issubset(notes):
                            raise RuntimeError(f'{instrument} GP5 readback invalid')
                        status[instrument]={'gp5_valid':True,'expected_detected':len(set(expected)&notes)}
                    if mixed:
                        # Actual separation route, including the frozen child, on an authorized
                        # synthetic exercise. Non-empty note output isn't mandatory for this
                        # artificial mixture: verify that the separator ran and returned events.
                        events=recognize(work/'bass.wav','bass',isolated=False,progress=print)
                        status['mixed_worker']={'completed':True,'detected_events':len(events)}
                status['success']=True; code=0
            except BaseException as e:
                status['error']=str(e); traceback.print_exc()
    result.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf-8')
    return code


def entry() -> int:
    multiprocessing.freeze_support()
    args=sys.argv[1:]
    if args and args[0]=='--frozen-smoke':
        import argparse
        parser=argparse.ArgumentParser();parser.add_argument('--result',type=Path,required=True);parser.add_argument('--mixed',action='store_true')
        options=parser.parse_args(args[1:]);return frozen_smoke(options.result,mixed=options.mixed)
    # Windowless builds have no Python console streams. Worker owns separate log.
    if sys.stdout is None: sys.stdout=open(os.devnull,'w',encoding='utf8')
    if sys.stderr is None: sys.stderr=open(os.devnull,'w',encoding='utf8')
    from audio_to_tabs.__main__ import main
    return main(args)


if __name__=='__main__':
    raise SystemExit(entry())
