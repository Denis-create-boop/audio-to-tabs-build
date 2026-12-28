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
import time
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


def exercise_instrument_dropdown(root, app) -> dict:
    """Open actual ttk popup, select the bass item using Tk activation binding.

    The test follows Tk's real Combobox Post/LBSelected path rather than invoking
    Application._instrument_changed directly. Windows native smoke uses bundled
    Tk; source-only tests on other platforms exercise the same Tcl widget API.
    """
    from audio_to_tabs.gui import INSTRUMENTS, PRESETS, CUSTOM
    from audio_to_tabs.tablature import parse_tuning
    start=time.perf_counter()
    combo=app.instrument_combo
    if str(combo.cget('state')) != 'readonly' or not combo.winfo_ismapped():
        raise RuntimeError('Instrument dropdown is not visible/read-only')
    labels=tuple(INSTRUMENTS)
    bass_label=next(label for label,value in INSTRUMENTS.items() if value=='bass')
    if tuple(combo.cget('values')) != labels or combo.get()!=next(label for label,value in INSTRUMENTS.items() if value=='guitar'):
        raise RuntimeError('Initial instrument dropdown options are incorrect')
    tk=combo.tk;cb=str(combo)
    tk.call('ttk::combobox::Post',cb)
    root.update()
    popup=str(tk.call('ttk::combobox::PopdownWindow',cb))
    if not int(tk.call('winfo','ismapped',popup)):
        raise RuntimeError('Instrument list did not actually open')
    # Find actual popup listbox rather than relying on a version-specific path.
    def children(path):
        for child in tk.splitlist(tk.call('winfo','children',path)):
            yield child
            yield from children(child)
    listbox=next((str(w) for w in children(popup) if tk.call('winfo','class',w)=='Listbox'),None)
    if listbox is None:
        raise RuntimeError('Native Tk combobox popup listbox not found')
    values=tuple(tk.splitlist(tk.call(listbox,'get',0,'end')))
    if values!=labels:
        raise RuntimeError('Native popup choices differ from instrument labels')
    index=values.index(bass_label)
    try:
        tk.call(listbox,'selection','clear',0,'end')
        tk.call(listbox,'selection','set',index)
        tk.call(listbox,'activate',index)
        # LBSelected is the Tk procedure bound to ButtonRelease-1 / Return.
        # It transfers the selected listbox item and generates <<ComboboxSelected>>.
        tk.call('event','generate',listbox,'<ButtonRelease-1>')
        root.update()
        if int(tk.call('winfo','ismapped',popup)):
            raise RuntimeError('Instrument popup remained open after selection')
        expected=PRESETS['bass']['Стандартный']
        tuning=tuple(parse_tuning(expected,'bass'))
        if combo.get()!=bass_label or app.instrument.get()!=bass_label or app.tuning.get()!=expected:
            raise RuntimeError('Bass selection failed to update actual instrument/tuning')
        if tuple(app.preset_combo.cget('values'))!=tuple(PRESETS['bass'])+(CUSTOM,):
            raise RuntimeError('Bass preset dropdown was not updated')
        if len(tuning)!=4 or tuning!=(28,33,38,43) or app.fretboard.preview is None or tuple(app.fretboard.preview[0])!=tuning:
            raise RuntimeError('Bass preview is not a standard four-string fretboard')
    finally:
        # Do not let a failed popup verification leave a grab or window behind.
        try: tk.call('ttk::combobox::Unpost',cb)
        except Exception: pass
    return {'opened':True,'bass_selected':True,'popup_closed':True,
            'tuning':expected,'string_count':len(tuning),'preset_count':len(PRESETS['bass']),
            'elapsed_seconds':time.perf_counter()-start}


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
                root = tk.Tk(); root.withdraw()
                try:
                    app=Application(root); root.update_idletasks(); root.deiconify(); root.update()
                    status['instrument_dropdown']=exercise_instrument_dropdown(root,app)
                finally:
                    root.destroy()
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


# PyInstaller embeds pyi_splash only for native splash-enabled builds. Its IPC
# is local to the bootloader; never use private _PYI_* environment variables.
def native_splash():
    try:
        import pyi_splash
        return pyi_splash
    except ImportError:
        return None


def splash_update(message: str) -> None:
    module=native_splash()
    try:
        if module is not None and module.is_alive():
            module.update_text(message)
    except (RuntimeError, ConnectionError):
        # A splash is optional: GUI startup must still function if IPC failed.
        pass


def splash_close(_root=None) -> None:
    module=native_splash()
    try:
        if module is not None and module.is_alive():
            module.close()
    except (RuntimeError, ConnectionError):
        pass


def native_splash_smoke(result: Path, *, expect_suppressed: bool = False) -> int:
    """Exercise actual native splash IPC and GUI readiness, without AI models."""
    result.parent.mkdir(parents=True,exist_ok=True)
    # Startup diagnostics must never wait for the first-run welcome; the later
    # recognition smoke uses prepared tools/models and tests its own path.
    os.environ['AUDIO_TO_TABS_SKIP_SETUP_PROMPT']='1'
    start=time.perf_counter();status={'success':False,'frozen':bool(getattr(sys,'frozen',False)),'expect_suppressed':expect_suppressed}
    try:
        if not status['frozen']:
            raise RuntimeError('Native splash smoke requires frozen EXE')
        module=native_splash()
        if module is None:
            raise RuntimeError('Frozen pyi_splash module is missing')
        status['initial_alive']=bool(module.is_alive())
        if status['initial_alive']==expect_suppressed:
            raise RuntimeError('Native splash initial state differs from expected')
        splash_update('Подготовка интерфейса…')
        from audio_to_tabs.gui import main as gui_main
        def ready(root=None):
            if root is None:
                # Backward-compatible fallback for a no-argument GUI callback.
                import tkinter
                root=tkinter._default_root
            if root is None or not root.winfo_ismapped():
                raise RuntimeError('Main UI is not mapped at ready callback')
            status['main_window_mapped']=True
            status['python_entry_to_ready_seconds']=time.perf_counter()-start
            splash_close(root)
            status['closed']=not module.is_alive()
            # Exit via the same GUI mainloop after the real ready callback.
            root.after(100,root.destroy)
        gui_main(on_ready=ready)
        if not status.get('main_window_mapped') or not status.get('closed'):
            raise RuntimeError('GUI-ready splash close callback did not complete')
        status['success']=True
    except BaseException as exc:
        status['error']=str(exc)
        status['traceback']=traceback.format_exc()
    finally:
        splash_close()
        status['python_total_seconds']=time.perf_counter()-start
        result.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf-8')
    return 0 if status['success'] else 1


def entry() -> int:
    multiprocessing.freeze_support()
    args=sys.argv[1:]
    # Windowless builds have no Python console streams; worker owns separate log.
    if sys.stdout is None: sys.stdout=open(os.devnull,'w',encoding='utf8')
    if sys.stderr is None: sys.stderr=open(os.devnull,'w',encoding='utf8')
    if not args:
        try:
            splash_update('Подготовка интерфейса…')
            from audio_to_tabs.gui import main as gui_main
            gui_main(on_ready=splash_close)
            return 0
        finally:
            splash_close()
    if args[0]=='--splash-smoke':
        import argparse
        parser=argparse.ArgumentParser();parser.add_argument('--result',type=Path,required=True);parser.add_argument('--expect-suppressed',action='store_true')
        options=parser.parse_args(args[1:]);return native_splash_smoke(options.result,expect_suppressed=options.expect_suppressed)
    # Direct CLI invocations cannot suppress a splash before the native
    # bootloader starts; callers should set PYINSTALLER_SUPPRESS_SPLASH_SCREEN=1
    # beforehand. Close any already-visible splash immediately on entry.
    splash_close()
    if args[0]=='--frozen-smoke':
        import argparse
        parser=argparse.ArgumentParser();parser.add_argument('--result',type=Path,required=True);parser.add_argument('--mixed',action='store_true')
        options=parser.parse_args(args[1:]);return frozen_smoke(options.result,mixed=options.mixed)
    from audio_to_tabs.__main__ import main
    return main(args)


if __name__=='__main__':
    raise SystemExit(entry())
