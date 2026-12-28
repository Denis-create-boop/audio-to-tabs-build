"""Functional UI logic and optional real-Tk smoke, no copyrighted music inputs."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import os
import struct
import unittest
import wave

from audio_to_tabs.gui import validate_inputs, assign_note, playable_choices, review_flag, remove_note
from audio_to_tabs.tab_view import layout_systems, rhythm_label, note_name
from audio_to_tabs.tablature import build_tab
from audio_to_tabs.waveform import load_waveform


def event(start,end,midi,confidence=.9):
    return SimpleNamespace(start=start,end=end,midi=midi,confidence=confidence)


class GuiLogicTests(unittest.TestCase):
    def test_validate_custom_tuning_and_options(self):
        with TemporaryDirectory() as d:
            path=Path(d)/'own.wav'; path.write_bytes(b'local audio fixture')
            args=validate_inputs(path,'guitar','D2 A2 D3 G3 B3 E4',True,'Авто','24')
            self.assertEqual(args.tuning,(38,45,50,55,59,64))
            self.assertIsNone(args.tempo); self.assertTrue(args.isolated)
            self.assertEqual(validate_inputs(path,'bass','E1 A1 D2 G2',False,'95,5','20').tempo,95.5)
            for bpm in ('nan','321','broken'):
                with self.assertRaises(ValueError):
                    validate_inputs(path,'guitar','D2 A2 D3 G3 B3 E4',True,bpm,'24')
            with self.assertRaises(ValueError):
                validate_inputs(path,'guitar','D2 A2 D3 G3 B3 E4',True,'120','0')
            with self.assertRaises(ValueError):
                validate_inputs(Path(d)/'missing.wav','guitar','',True,'120','24')

    def test_sensitivity_passes_to_model(self):
        from dataclasses import replace
        from unittest.mock import patch
        from audio_to_tabs.recognition import RecognitionSettings
        from audio_to_tabs.gui import process
        with TemporaryDirectory() as d:
            path=Path(d)/'own.wav'; path.write_bytes(b'local audio fixture')
            options=validate_inputs(path,'guitar','E2 A2 D3 G3 B3 E4',True,'120','24')
            self.assertEqual(options.settings,RecognitionSettings())
            settings=RecognitionSettings(.65,.45,130,False)
            options=replace(options,settings=settings)
            with patch('audio_to_tabs.recognition.recognize',return_value=[event(0,.5,52)]) as model:
                result=process(options,lambda _:None,lambda:False)
                self.assertIsNotNone(result)
                self.assertEqual(model.call_args.kwargs['settings'],settings)

    def test_reassign_keeps_pitch_duration_and_rejects_occupied_string(self):
        score=build_tab([event(0,.5,60),event(0,.5,64)],'E2 A2 D3 G3 B3 E4')
        self.assertEqual(len(score.chords),1)
        idx=next(i for i,n in enumerate(score.chords[0].notes) if n.midi==60)
        note=score.chords[0].notes[idx]
        other=next(n for n in score.chords[0].notes if n.midi!=60)
        choices=playable_choices(score,0,idx)
        self.assertTrue(choices)
        self.assertNotIn(other.string,[s for s,_ in choices])
        string,fret=choices[-1]
        modified=assign_note(score,0,idx,string,fret).chords[0].notes[idx]
        self.assertEqual((modified.start,modified.end,modified.midi),(note.start,note.end,note.midi))
        self.assertFalse(modified.ambiguous)
        self.assertEqual(score.tuning[-modified.string]+modified.fret,modified.midi)
        with self.assertRaises(ValueError): assign_note(score,0,idx,string,fret+1)
        self.assertEqual(review_flag(SimpleNamespace(string=None,fret=None)),'Не размещена')

    def test_remove_note_without_moving_other_notes(self):
        score=build_tab([event(0,.5,60),event(0,.5,64),event(1,1.5,55)],'E2 A2 D3 G3 B3 E4')
        first=score.chords[0].notes[1]
        later=score.chords[1]
        changed=remove_note(score,0,0)
        self.assertEqual(changed.chords[0].notes,(first,))
        self.assertEqual(changed.chords[1],later)
        self.assertEqual(changed.duration,score.duration)
        final=remove_note(changed,0,0)
        self.assertEqual(final.chords,(later,))

    def test_time_layout_wraps_and_displays_rhythm(self):
        systems=layout_systems(5,120,6,800)
        self.assertEqual(len(systems),2) # 4 quarter bars, 2 seconds per bar
        self.assertEqual(systems[0].start,0)
        self.assertEqual(systems[-1].end,6)
        self.assertAlmostEqual(systems[0].x_at(1),systems[0].x+165)
        self.assertEqual(rhythm_label(.5,120),'1/4')
        self.assertEqual(note_name(41),'F2')

    def test_real_waveform_and_missing_file(self):
        try: import soundfile  # optional decoder used by recognition environment
        except ImportError: self.skipTest('soundfile unavailable')
        with TemporaryDirectory() as d:
            path=Path(d)/'exercise.wav'
            with wave.open(str(path),'wb') as wav:
                wav.setparams((1,2,8000,0,'NONE','not compressed'))
                # Explicit test signal, not a reconstruction of music.
                wav.writeframes(struct.pack('<'+'h'*8000,*([0]*4000+[12000,-12000]*2000)))
            result=load_waveform(path,bins=16)
            self.assertIsNotNone(result)
            self.assertEqual(result.duration,1)
            self.assertEqual(len(result.peaks),16)
            self.assertTrue(all(lo==hi==0 for lo,hi in result.peaks[:8]))
            self.assertTrue(any(hi>.3 and lo<-.3 for lo,hi in result.peaks[8:]))
            self.assertIsNone(load_waveform(path,lambda:True))
            self.assertIsNone(load_waveform(Path(d)/'does-not-exist.wav'))

    def test_graphical_renderer_uses_real_frets_and_rest_labels(self):
        from audio_to_tabs.tab_view import TabView
        class CanvasFixture:
            def __init__(self): self.items=[]
            def winfo_width(self): return 800
            def winfo_height(self): return 360
            def delete(self,*args): self.items.clear()
            def configure(self,**kwargs): self.region=kwargs.get('scrollregion')
            def create_text(self,*args,**kwargs): self.items.append(('text',args,kwargs))
            def create_line(self,*args,**kwargs): self.items.append(('line',args,kwargs))
            def create_rectangle(self,*args,**kwargs): self.items.append(('rectangle',args,kwargs))
        score=build_tab([event(.5,1,52),event(1.5,2,55)],'E2 A2 D3 G3 B3 E4')
        view=object.__new__(TabView); view.canvas=CanvasFixture(); view.score=score;view.selected=None
        view._draw()
        labels=[opts['text'] for k,_,opts in view.canvas.items if k=='text']
        self.assertIn('1/4',labels)
        self.assertTrue(any(x.startswith('Пауза 1/4') for x in labels))
        self.assertTrue(any(str(n.fret) in labels for ch in score.chords for n in ch.notes))
        self.assertTrue(any('note:0:0' in opts.get('tags',()) for _,_,opts in view.canvas.items))

    def test_theme_preferences_round_trip(self):
        from audio_to_tabs.themes import THEMES, DEFAULT_THEME, load_theme, save_theme
        with TemporaryDirectory() as d:
            config=Path(d)/'settings.json'
            self.assertEqual(len(THEMES),5)
            self.assertEqual(load_theme(config),DEFAULT_THEME)
            for key, palette in THEMES.items():
                self.assertEqual(len(palette),15)
                save_theme(key,config)
                self.assertEqual(load_theme(config),key)
                self.assertEqual(__import__('json').loads(config.read_text()),{'theme':key})
            config.write_text('broken')
            self.assertEqual(load_theme(config),DEFAULT_THEME)
            config.write_text('{"theme":"unknown"}')
            self.assertEqual(load_theme(config),DEFAULT_THEME)
            with self.assertRaises(ValueError): save_theme('unknown',config)

    def test_metronome_accents_first_beat_and_live_bpm(self):
        from audio_to_tabs.metronome import Metronome,effective_bpm
        class Scheduler:
            def __init__(self):self.jobs={};self.serial=0;self.now=0
            def after(self,delay,callback):
                self.serial+=1;self.jobs[self.serial]=(delay,callback);return self.serial
            def after_cancel(self,job):self.jobs.pop(job)
            def advance(self):
                job=next(iter(self.jobs));delay,callback=self.jobs.pop(job)
                self.now+=delay/1000;callback();return delay
        timing=Scheduler();bpm=[120];beats=[];clicks=[]
        metro=Metronome(timing,lambda beat,tempo:beats.append((beat,tempo)),lambda:bpm[0],clicks.append,lambda:timing.now)
        metro.start(); self.assertEqual(clicks,[True])
        self.assertEqual(timing.advance(),500);timing.advance();timing.advance()
        bpm[0]=60;timing.advance()
        self.assertEqual([x[0] for x in beats],[1,2,3,4,1])
        self.assertEqual(clicks,[True,False,False,False,True])
        self.assertEqual(next(iter(timing.jobs.values()))[0],1000)
        metro.stop();self.assertFalse(timing.jobs);self.assertEqual(beats[-1][0],0)
        self.assertEqual(effective_bpm('Авто',92),92)
        self.assertEqual(effective_bpm('Авто'),120)
        self.assertEqual(effective_bpm('90,5'),90.5)
        for text in ('nan','invalid','400'):
            with self.assertRaises(ValueError):effective_bpm(text)

    @unittest.skipUnless(os.environ.get('DISPLAY') or os.name=='nt','no GUI display')
    def test_real_tk_window_renderer_and_fretboard(self):
        import tkinter as tk
        from audio_to_tabs.gui import Application
        root=tk.Tk()
        try:
            app=Application(root)
            app.score=build_tab([event(0,.5,52),event(.75,1,55)],'E2 A2 D3 G3 B3 E4')
            app.tab.set_score(app.score); app.fretboard.set_score(app.score); app._fill_review()
            root.update_idletasks();root.update()
            self.assertEqual(len(app.tree.get_children()),2)
            app._canvas_select(0,0);root.update_idletasks()
            self.assertIn('Распознано:',app.fretboard.description.get())
            self.assertTrue(app.fretboard.canvas.find_withtag('selected_fret'))
            before=app.fretboard.expanded; app.fretboard._toggle();self.assertNotEqual(before,app.fretboard.expanded)
            self.assertTrue(app.tab.canvas.find_withtag('note:0:0'))
            from audio_to_tabs.themes import THEMES
            original=app.score; selected=app.tab.selected
            for key,palette in THEMES.items():
                app.theme_key=key;app._apply_theme();root.update_idletasks()
                self.assertEqual(app.tab.canvas.cget('bg'),palette['score'])
                self.assertEqual(app.waveform.canvas.cget('bg'),palette['well'])
                self.assertEqual(app.fretboard.canvas.cget('bg'),palette['well'])
                self.assertIs(app.score,original)
                self.assertEqual(app.tab.selected,selected)
            # Open actual optional dialog, enter threshold and apply.
            from tkinter import ttk
            app.advanced_button.invoke();root.update_idletasks();root.update()
            popups=[w for w in root.winfo_children() if isinstance(w,tk.Toplevel)]
            self.assertEqual(len(popups),1)
            popup=popups[0]
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)
            widgets=list(descendants(popup))
            entries=[w for w in widgets if isinstance(w,ttk.Entry)]
            self.assertEqual(len(entries),3)
            profile=next(w for w in widgets if isinstance(w,ttk.Button) and w.cget('text')=='Проба для микса (эксперимент)')
            profile.invoke(); self.assertEqual(float(entries[2].get()),65)
            reset=next(w for w in widgets if isinstance(w,ttk.Button) and w.cget('text')=='По умолчанию')
            reset.invoke(); self.assertEqual(entries[2].get(),'')
            entries[0].insert(0,'0.62')
            apply=next(w for w in widgets if isinstance(w,ttk.Button) and w.cget('text')=='Применить')
            apply.invoke();root.update_idletasks()
            self.assertEqual(app.recognition_settings.onset_threshold,.62)
            self.assertFalse(popup.winfo_exists())
            # The preparation command asks first; no path is ever sent to the model downloader.
            from unittest.mock import patch
            from time import monotonic,sleep
            app.advanced_button.invoke();root.update()
            popup=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
            prepare=next(w for w in descendants(popup) if isinstance(w,ttk.Button) and w.cget('text')=='Подготовить модели…')
            with patch('audio_to_tabs.gui.messagebox.askyesno',return_value=False), patch('audio_to_tabs.recognition.prepare_models') as download:
                prepare.invoke()
                download.assert_not_called();self.assertFalse(app.busy);self.assertTrue(popup.winfo_exists())
            def fake_prepare(*,progress,cancel):
                progress('Тестовая подготовка');self.assertFalse(cancel())
            with patch('audio_to_tabs.gui.messagebox.askyesno',return_value=True), patch('audio_to_tabs.recognition.prepare_models',side_effect=fake_prepare) as download:
                prepare.invoke()
                self.assertEqual(app.operation,'models')
                deadline=monotonic()+3
                while app.busy and monotonic()<deadline:
                    root.update();sleep(.03)
                download.assert_called_once()
                self.assertFalse(app.busy);self.assertIn('Локальные модели готовы',app.status.get())
                self.assertIs(app.score,original)
                self.assertEqual(app.recognition_settings.onset_threshold,.62)
            # Tools-only path downloads no model and still receives no audio path.
            with patch('audio_to_tabs.gui.messagebox.askyesno',return_value=True), patch('audio_to_tabs.recognition.prepare_tools',side_effect=fake_prepare,create=True) as tools,patch('audio_to_tabs.recognition.prepare_models') as model:
                app._prepare_models(tools_only=True)
                deadline=monotonic()+3
                while app.busy and monotonic()<deadline:root.update();sleep(.03)
                tools.assert_called_once();model.assert_not_called()
                self.assertIn('FFmpeg готов',app.status.get())
                self.assertIs(app.score,original)
            # Cancellation waits for worker and leaves prior score untouched.
            def fake_cancelled(*,progress,cancel):
                deadline=monotonic()+2
                while not cancel() and monotonic()<deadline: sleep(.01)
            with patch('audio_to_tabs.gui.messagebox.askyesno',return_value=True), patch('audio_to_tabs.recognition.prepare_models',side_effect=fake_cancelled):
                app._prepare_models()
                app._cancel()
                deadline=monotonic()+3
                while app.busy and monotonic()<deadline:root.update();sleep(.03)
                self.assertFalse(app.busy);self.assertIn('отменена',app.status.get())
                self.assertIs(app.score,original)
            self.assertFalse(app.review_open)
            app._toggle_review(); self.assertTrue(app.review_open)
            app._toggle_review(); self.assertFalse(app.review_open)
        finally:root.destroy()

if __name__=='__main__': unittest.main()
