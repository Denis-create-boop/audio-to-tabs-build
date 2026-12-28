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

    def test_dense_graphic_spacing_and_unassigned_not_drawn(self):
        from audio_to_tabs.tab_view import TabView
        from audio_to_tabs.themes import THEMES, DEFAULT_THEME
        from dataclasses import replace
        score=build_tab([event(i*.055,i*.055+.04,40) for i in range(24)] +
                        [event(.01,.08,18,.3)],'E2 A2 D3 G3 B3 E4')
        class CanvasFixture:
            def __init__(self): self.items=[]
            def winfo_width(self): return 800
            def winfo_height(self): return 360
            def delete(self,*a): self.items.clear()
            def configure(self,**kw): self.region=kw.get('scrollregion')
            def create_text(self,*a,**kw): self.items.append(('text',a,kw))
            def create_line(self,*a,**kw): self.items.append(('line',a,kw))
            def create_rectangle(self,*a,**kw): self.items.append(('rectangle',a,kw))
        view=object.__new__(TabView); view.canvas=CanvasFixture(); view.score=score;view.selected=None
        view._draw()
        labels=[(a,kw) for kind,a,kw in view.canvas.items if kind=='text' and any(t.startswith('note:') for t in kw.get('tags',()))]
        self.assertEqual(len(labels),24)
        self.assertTrue(all(kw['text']=='0' and kw['fill']==THEMES[DEFAULT_THEME]['ink'] for _,kw in labels))
        positions=[a[0] for a,_ in labels]
        self.assertTrue(all(b-a>=40 for a,b in zip(positions,positions[1:])))
        self.assertGreater(view.canvas.region[2],800)
        unassigned=[n for c in score.chords for n in c.notes if n.string is None]
        self.assertEqual(len(unassigned),1)
        self.assertIn('вне диапазона',review_flag(unassigned[0]))
        self.assertFalse(any(str(kw.get('text','')).startswith('!') for _,_,kw in view.canvas.items))
        view.score=build_tab([event(i*.125,i*.125+.1,40+i%5) for i in range(2048)], 'E2 A2 D3 G3 B3 E4')
        view._draw()
        labels=[kw for kind,a,kw in view.canvas.items if kind=='text' and any(t.startswith('note:') for t in kw.get('tags',()))]
        self.assertEqual(len(labels),2048)
        self.assertGreater(view.canvas.region[3],5000)


    @unittest.skipUnless(os.environ.get('DISPLAY') or os.name=='nt','no GUI display')
    def test_real_tk_selection_preserves_items_and_review_of_unplaced(self):
        import tkinter as tk
        from audio_to_tabs.gui import Application
        root=tk.Tk()
        try:
            app=Application(root)
            app.score=build_tab([event(0,.2,18),event(.3,.4,40),event(.5,.6,52)],'E2 A2 D3 G3 B3 E4')
            app.tab.set_score(app.score); app.fretboard.set_score(app.score); app._fill_review();app._show_summary()
            root.update_idletasks();root.update()
            self.assertTrue(app.tree.exists('0:0'))
            self.assertFalse(app.tab.canvas.find_withtag('note:0:0'))
            self.assertIn('вне диапазона',app.tree.item('0:0')['values'][-1])
            self.assertNotEqual(app.review_toggle.cget('text'),'Проверить ноты')
            before=app.tab.canvas.find_all()
            app.tab.select_note(1,0);app.tab.select_note(2,0)
            self.assertEqual(before,app.tab.canvas.find_all())
            self.assertEqual(app.tab.canvas.itemcget('note-bg:2:0','fill'),app.palette['accent'])
            before=set(app.fretboard.canvas.find_all())
            app.fretboard.show_note(app.score.chords[1].notes[0])
            first=set(app.fretboard.canvas.find_all())
            self.assertTrue(before < first)
            app.fretboard.show_note(app.score.chords[2].notes[0])
            self.assertTrue(before < set(app.fretboard.canvas.find_all()))
        finally:
            root.destroy()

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

    def test_gui_module_does_not_eagerly_import_recognition(self):
        import subprocess,sys
        command=[sys.executable,'-c','import sys; import audio_to_tabs.gui; assert "audio_to_tabs.recognition" not in sys.modules; assert "torch" not in sys.modules; assert "numpy" not in sys.modules']
        subprocess.run(command,check=True)

    def test_all_tuning_presets_valid(self):
        from audio_to_tabs.gui import PRESETS
        from audio_to_tabs.tablature import parse_tuning
        for instrument,presets in PRESETS.items():
            for name,text in presets.items():
                with self.subTest(instrument=instrument,preset=name):
                    self.assertTrue(4<=len(parse_tuning(text,instrument))<=7)
        self.assertEqual(parse_tuning(PRESETS['guitar']['Drop C'],'guitar'),(36,43,48,53,57,62))
        self.assertEqual(parse_tuning(PRESETS['bass']['6 струн — B'],'bass'),(23,28,33,38,43,48))

    @unittest.skipUnless(os.environ.get('DISPLAY') or os.name=='nt','no GUI display')
    def test_first_run_setup_prompt_is_local_and_explicit(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from time import monotonic,sleep
        from audio_to_tabs.gui import Application
        from audio_to_tabs.recognition import LocalToolsStatus
        root=tk.Tk()
        try:
            app=Application(root);root.update()
            # Heartbeat and measured separation percent are stage-local.
            app._set_busy(True)
            app._show_progress('Декодирование локального аудиофайла…')
            self.assertIn('Декодирование',app.progress_label.get())
            self.assertEqual(str(app.progress.cget('mode')),'indeterminate')
            with patch('audio_to_tabs.gui.monotonic',return_value=app._progress_start+125):
                app._show_progress('Разделение микса: 42%')
                self.assertEqual(float(app.progress.cget('value')),42)
                self.assertIn('02:05 · Разделение: 42% этапа',app.progress_label.get())
            app._show_progress('Распознавание высоты нот и времени (Basic Pitch ONNX)…')
            self.assertEqual(str(app.progress.cget('mode')),'indeterminate')
            app._set_busy(False);self.assertEqual(float(app.progress.cget('value')),0)
            app._set_busy(True);app._set_busy(False,completed=True)
            self.assertEqual(float(app.progress.cget('value')),100)
            def wait_for(pred):
                deadline=monotonic()+3
                while not pred() and monotonic()<deadline:root.update();sleep(.03)
                return pred()
            def live_prompt():
                return app.setup_window is not None and app.setup_window.winfo_exists()
            def children(w):
                for child in w.winfo_children():
                    yield child;yield from children(child)
            with patch.dict(os.environ,{'AUDIO_TO_TABS_SKIP_SETUP_PROMPT':'1'}),patch('audio_to_tabs.recognition.local_tools_status') as check:
                app._startup_setup_check();check.assert_not_called();self.assertFalse(live_prompt())
            with patch('audio_to_tabs.recognition.local_tools_status',return_value=LocalToolsStatus(False,False)),patch('audio_to_tabs.recognition.prepare_models') as download:
                app._startup_setup_check(force=True)
                self.assertTrue(wait_for(live_prompt));download.assert_not_called()
                popup=app.setup_window
                skip=next(w for w in children(popup) if isinstance(w,ttk.Button) and w.cget('text')=='Пропустить')
                skip.invoke();self.assertFalse(live_prompt());download.assert_not_called()
            with patch('audio_to_tabs.recognition.local_tools_status',return_value=LocalToolsStatus(False,False)),patch('audio_to_tabs.recognition.prepare_models') as download,patch('audio_to_tabs.gui.messagebox.askyesno',return_value=False):
                app._startup_setup_check(force=True);self.assertTrue(wait_for(live_prompt))
                popup=app.setup_window
                prepare=next(w for w in children(popup) if isinstance(w,ttk.Button) and w.cget('text')=='Подготовить')
                prepare.invoke();download.assert_not_called();self.assertTrue(live_prompt())
                popup.destroy()
            with patch('audio_to_tabs.recognition.local_tools_status',return_value=LocalToolsStatus(True,True)),patch('audio_to_tabs.recognition.prepare_models') as download:
                app._startup_setup_check(force=True)
                until=monotonic()+.25
                while monotonic()<until:root.update();sleep(.02)
                self.assertFalse(live_prompt());download.assert_not_called()
            # Mixed-file recognition checks real local status before calling a model.
            with TemporaryDirectory() as d:
                path=Path(d)/'own.wav';path.write_bytes(b'local audio fixture')
                app.path.set(str(path))
                with patch('audio_to_tabs.recognition.local_tools_status',return_value=LocalToolsStatus(False,False)),patch('audio_to_tabs.recognition.recognize') as model:
                    app._start();self.assertTrue(wait_for(live_prompt));model.assert_not_called()
                    self.assertFalse(app.busy);app.setup_window.destroy()
        finally:root.destroy()

    @unittest.skipUnless(os.environ.get('DISPLAY') or os.name=='nt','no GUI display')
    def test_dropdown_custom_tuning_and_preview(self):
        import tkinter as tk
        from tkinter import ttk
        from audio_to_tabs.gui import Application,PRESETS,CUSTOM
        from audio_to_tabs.tablature import parse_tuning
        root=tk.Tk()
        try:
            app=Application(root); root.update_idletasks();root.update()
            self.assertEqual(app.fretboard.preview[0],(40,45,50,55,59,64))
            combo=app.instrument_combo
            if root.tk.call('tk','windowingsystem')!='aqua':
                root.tk.call('ttk::combobox::Post',str(combo));root.update()
                popup=root.tk.call('ttk::combobox::PopdownWindow',str(combo))
                lb=f'{popup}.f.l'
                self.assertEqual(int(root.tk.call(lb,'size')),2)
                root.tk.call(lb,'selection','clear',0,'end')
                root.tk.call(lb,'selection','set',1)
                root.tk.call('event','generate',lb,'<ButtonRelease-1>');root.update()
            else:
                combo.current(1);combo.event_generate('<<ComboboxSelected>>');root.update()
            self.assertEqual(app.instrument.get(),'Бас-гитара')
            self.assertEqual(app.tuning.get(),PRESETS['bass']['Стандартный'])
            self.assertEqual(app.fretboard.preview[0],(28,33,38,43))
            self.assertIn('6 струн — B',app.preset_combo.cget('values'))
            app.preset_combo.set('6 струн — B');app.preset_combo.event_generate('<<ComboboxSelected>>');root.update()
            self.assertEqual(app.fretboard.preview[0],(23,28,33,38,43,48))
            app.custom_button.invoke();root.update()
            window=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
            def children(w):
                for child in w.winfo_children():
                    yield child;yield from children(child)
            widgets=list(children(window))
            fields=[w for w in widgets if isinstance(w,ttk.Combobox)]
            self.assertEqual(len(fields),13)
            fields[0].set('5');fields[0].event_generate('<<ComboboxSelected>>');root.update()
            fields=[w for w in children(window) if isinstance(w,ttk.Combobox)]
            self.assertEqual(len(fields),11)
            fields[1].set('C');fields[2].set('1')
            apply=next(w for w in children(window) if isinstance(w,ttk.Button) and w.cget('text')=='Применить')
            apply.invoke();root.update()
            self.assertEqual(app.preset.get(),CUSTOM)
            self.assertEqual(parse_tuning(app.tuning.get(),'bass')[0],24)
            self.assertEqual(app.fretboard.preview[0],parse_tuning(app.tuning.get(),'bass'))
            self.assertEqual(len(app.fretboard.preview[0]),5)
        finally:root.destroy()

    @unittest.skipUnless(os.environ.get('DISPLAY') or os.name=='nt','no GUI display')
    def test_gui_main_ready_callback_maps_actual_window(self):
        from audio_to_tabs.gui import main
        ready=[]
        def on_ready(root):
            ready.append(bool(root.winfo_ismapped()))
            root.after(30,root.destroy)
        main(on_ready=on_ready)
        self.assertEqual(ready,[True])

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
                self.assertEqual(app.controls_canvas.cget('bg'),palette['bg'])
                self.assertFalse(hasattr(app,'waveform'))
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
