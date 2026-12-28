"""Windows/Tkinter interface with five approved selectable palettes."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
import math
from queue import Queue, Empty
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from typing import Optional

from .tab_view import TabView, note_name, time_label, rhythm_label
from .waveform import WaveformView, load_waveform
from .fretboard import FretboardView
from .themes import ThemeManager, THEMES, THEME_LABELS, load_theme, save_theme
from .metronome import Metronome, effective_bpm
from .recognition import RecognitionSettings, calibrated_mix_settings

PRESETS = {
    'guitar': {'Стандартный': 'E2 A2 D3 G3 B3 E4', 'Drop D': 'D2 A2 D3 G3 B3 E4',
               'D стандартный': 'D2 G2 C3 F3 A3 D4', 'Открытый G': 'D2 G2 D3 G3 B3 D4'},
    'bass': {'Стандартный': 'E1 A1 D2 G2', 'Drop D': 'D1 A1 D2 G2',
             'D стандартный': 'D1 G1 C2 F2', '5 струн — B': 'B0 E1 A1 D2 G2'},
}
INSTRUMENTS = {'Гитара': 'guitar', 'Бас-гитара': 'bass'}
CUSTOM = 'Свой строй'


@dataclass(frozen=True)
class InputOptions:
    path: Path
    instrument: str
    tuning: tuple[int, ...]
    isolated: bool
    tempo: Optional[float]
    max_fret: int
    settings: RecognitionSettings = RecognitionSettings()


def validate_inputs(path, instrument, tuning_text, isolated, tempo_text, fret_text) -> InputOptions:
    from .tablature import parse_tuning
    if not path or not str(path).strip():
        raise ValueError('Выберите локальный аудиофайл.')
    source = Path(path).expanduser()
    if not source.is_file():
        raise ValueError('Аудиофайл не найден.')
    if source.stat().st_size == 0:
        raise ValueError('Аудиофайл пуст.')
    tempo_s = str(tempo_text).strip().lower()
    try:
        tempo = None if tempo_s in ('', 'auto', 'авто') else float(tempo_s.replace(',', '.'))
    except ValueError as error:
        raise ValueError('Укажите числовой BPM или Авто.') from error
    if tempo is not None and (not math.isfinite(tempo) or not 20 <= tempo <= 320):
        raise ValueError('Темп должен быть от 20 до 320 BPM (или Авто).')
    try:
        max_fret = int(fret_text)
    except (ValueError, TypeError) as error:
        raise ValueError('Введите целое число ладов.') from error
    if not 1 <= max_fret <= 36:
        raise ValueError('Число ладов должно быть от 1 до 36.')
    return InputOptions(source.resolve(), instrument, parse_tuning(tuning_text, instrument), bool(isolated), tempo, max_fret)


def playable_choices(score, chord_index: int, note_index: int) -> tuple[tuple[int,int], ...]:
    note = score.chords[chord_index].notes[note_index]
    unavailable = set()
    for i, chord in enumerate(score.chords):
        for j, other in enumerate(chord.notes):
            if (i,j) != (chord_index,note_index) and other.string is not None and \
                    other.start < note.end-1e-7 and other.end > note.start+1e-7:
                unavailable.add(other.string)
    return tuple((string, note.midi-open_midi)
                 for string, open_midi in enumerate(reversed(score.tuning), 1)
                 if string not in unavailable and 0 <= note.midi-open_midi <= score.max_fret)


def assign_note(score, chord_index: int, note_index: int, string: int, fret: int):
    """Change only fingering, never pitch or original timing; prevent collisions."""
    if (string, fret) not in playable_choices(score, chord_index, note_index):
        raise ValueError('Эта струна занята другой нотой или лад не соответствует высоте.')
    chords = list(score.chords)
    chord = chords[chord_index]
    notes = list(chord.notes)
    notes[note_index] = replace(notes[note_index], string=string, fret=fret, ambiguous=False, reason='')
    chords[chord_index] = replace(chord, notes=tuple(notes))
    return replace(score, chords=tuple(chords))


def remove_note(score, chord_index: int, note_index: int):
    """Explicitly discard one detection without changing other notes or recording length."""
    chords=list(score.chords)
    chord=chords[chord_index]
    notes=list(chord.notes)
    del notes[note_index]
    if notes:
        chords[chord_index]=replace(chord,start=min(n.start for n in notes),end=max(n.end for n in notes),notes=tuple(notes))
    else:
        del chords[chord_index]
    return replace(score,chords=tuple(chords))


def review_flag(note) -> str:
    if note.string is None or note.fret is None:
        return 'Не размещена'
    flags = []
    if note.confidence < .6:
        flags.append('Низкая уверенность')
    if note.ambiguous:
        flags.append('Варианты аппликатуры')
    return '; '.join(flags) if flags else '—'


def process(options: InputOptions, progress, cancelled):
    """Single pipeline used by GUI worker. Heavy imports stay outside the UI thread."""
    from .recognition import recognize
    from .tablature import build_tab
    progress('Подготавливаю локальное распознавание…')
    events = recognize(options.path, instrument=options.instrument,
                       isolated=options.isolated, progress=progress, cancel=cancelled, settings=options.settings)
    if cancelled():
        return None
    if not events:
        raise ValueError('Распознанных нот нет. Проверьте инструмент, файл и источник дорожки.')
    tempo_hint = 'Темп указан вручную.'
    tempo = options.tempo
    if tempo is None:
        from .tempo import estimate_tempo
        estimated = estimate_tempo(events)
        tempo = estimated.bpm
        tempo_hint = f'{estimated.reason} (уверенность оценки: {estimated.confidence:.0%})'
    progress('Подбираю струны, лады и ритм…')
    score = build_tab(events, options.tuning, tempo=tempo, max_fret=options.max_fret, instrument=options.instrument)
    if cancelled():
        return None
    return score, tempo_hint


class Application:
    def __init__(self, root):
        self.root = root
        root.title('Audio to Tabs')
        root.geometry('1150x800')
        root.minsize(820, 650)
        root.protocol('WM_DELETE_WINDOW', self._close)
        root.columnconfigure(0, weight=1); root.rowconfigure(2, weight=1)
        self.path = tk.StringVar()
        self.instrument = tk.StringVar(value='Гитара')
        self.preset = tk.StringVar(value='Стандартный')
        self.tuning = tk.StringVar(value=PRESETS['guitar']['Стандартный'])
        self.isolated = tk.BooleanVar(value=False)
        self.tempo = tk.StringVar(value='Авто')
        self.max_fret = tk.StringVar(value='24')
        self.recognition_settings = RecognitionSettings()
        self.status = tk.StringVar(value='Выберите инструмент, строй и собственный/разрешённый аудиофайл.')
        self.summary = tk.StringVar(value='Распознавание выполняется локально. Положение нот на грифе — оценка.')
        self.tab_heading = tk.StringVar(value='Табулатура · 4/4')
        self.metro_label = tk.StringVar(value='120 BPM')
        self.metro_beat = tk.StringVar(value='○ ○ ○ ○')
        self.flagged_only = tk.BooleanVar(value=False)
        self.assignment = tk.StringVar()
        self.assignment_info = tk.StringVar(value='Выберите ноту на табулатуре или в таблице.')
        self.queue = Queue()
        self.cancel_event = Event()
        self.busy = False
        self.operation = None
        self.closing = False
        self.score = None
        self.source = None
        self.tempo_hint = ''
        self.edit_options = {}
        self.inputs = []
        self._selection_guard = False
        self.theme_key = load_theme()
        self.theme_choice = tk.StringVar(value=THEME_LABELS[self.theme_key])
        self.theme_manager = ThemeManager(root)
        self.palette = self.theme_manager.apply(self.theme_key)
        self._build_ui()
        self.metronome=Metronome(root,self._metro_beat,self._metro_bpm)
        self.tempo.trace_add('write',lambda *_:self._refresh_metronome())
        self._apply_theme()
        self.root.after(70, self._poll)

    def _build_ui(self):
        header = ttk.Frame(self.root, padding=(16,8,16,8), style='Header.TFrame'); header.grid(row=0,column=0,sticky='ew')
        ttk.Label(header, text='Audio to Tabs', style='Header.TLabel', font=('Segoe UI', 19, 'bold')).pack(side='left')
        selector=ttk.Combobox(header,textvariable=self.theme_choice,values=tuple(THEME_LABELS.values()),state='readonly',width=27)
        selector.pack(side='right',padx=(8,0)); selector.bind('<<ComboboxSelected>>',self._theme_changed)
        ttk.Label(header,text='Тема',style='HeaderHint.TLabel').pack(side='right')
        self.advanced_button=ttk.Button(header,text='Настройки распознавания',command=self._advanced_settings)
        self.advanced_button.pack(side='right',padx=(0,12)); self.inputs.append(self.advanced_button)
        shell=ttk.Frame(self.root,style='Shell.TFrame'); shell.grid(row=2,column=0,sticky='nsew',padx=12,pady=(4,6))
        shell.columnconfigure(1,weight=1); shell.rowconfigure(0,weight=1)
        controls=ttk.Frame(shell,style='Card.TFrame',padding=12); controls.grid(row=0,column=0,sticky='nsw',padx=(0,12)); controls.columnconfigure(0,weight=1)
        def caption(text,row):
            ttk.Label(controls,text=text).grid(row=row,column=0,sticky='w',pady=(7,2))
        caption('Инструмент',0)
        inst=ttk.Combobox(controls,textvariable=self.instrument,values=tuple(INSTRUMENTS),state='readonly',width=23)
        inst.grid(row=1,column=0,sticky='ew'); inst.bind('<<ComboboxSelected>>',self._instrument_changed)
        caption('Строй',2)
        self.preset_combo=ttk.Combobox(controls,textvariable=self.preset,values=tuple(PRESETS['guitar'])+(CUSTOM,),state='readonly',width=23)
        self.preset_combo.grid(row=3,column=0,sticky='ew'); self.preset_combo.bind('<<ComboboxSelected>>',self._preset_changed)
        caption('Струны: от низкой к высокой',4)
        tune=ttk.Entry(controls,textvariable=self.tuning,width=25); tune.grid(row=5,column=0,sticky='ew'); tune.bind('<KeyRelease>',self._custom_tuned)
        caption('Темп (BPM или Авто)',6)
        bpm=ttk.Entry(controls,textvariable=self.tempo); bpm.grid(row=7,column=0,sticky='ew')
        caption('Максимальный лад',8)
        frets=ttk.Spinbox(controls,from_=1,to=36,textvariable=self.max_fret); frets.grid(row=9,column=0,sticky='ew')
        caption('Аудиофайл',10)
        path_entry=ttk.Entry(controls,textvariable=self.path,width=25); path_entry.grid(row=11,column=0,sticky='ew')
        browse=ttk.Button(controls,text='Выбрать файл…',command=self._browse); browse.grid(row=12,column=0,sticky='ew',pady=(4,2))
        iso=ttk.Checkbutton(controls,text='Только выбранный инструмент',variable=self.isolated); iso.grid(row=13,column=0,sticky='w',pady=(8,0))
        ttk.Label(controls,text='Пропустить разделение микса',style='Hint.TLabel',font=('Segoe UI',9)).grid(row=14,column=0,sticky='w')
        self.inputs += [inst,self.preset_combo,tune,bpm,frets,path_entry,browse,iso]
        self.start_button=ttk.Button(controls,text='Распознать табулатуру',style='Accent.TButton',command=self._start); self.start_button.grid(row=15,column=0,sticky='ew',pady=(15,5))
        self.cancel_button=ttk.Button(controls,text='Отмена',command=self._cancel,state='disabled'); self.cancel_button.grid(row=16,column=0,sticky='ew',pady=3)
        self.progress=ttk.Progressbar(controls,mode='indeterminate'); self.progress.grid(row=17,column=0,sticky='ew',pady=(8,12))
        self.export_button=ttk.Button(controls,text='Сохранить GP5…',command=self._export,state='disabled'); self.export_button.grid(row=18,column=0,sticky='ew')
        work=ttk.Frame(shell,style='Shell.TFrame'); work.grid(row=0,column=1,sticky='nsew'); work.columnconfigure(0,weight=1); work.rowconfigure(3,weight=1)
        wave_card=ttk.Frame(work,style='Card.TFrame',padding=(10,5)); wave_card.grid(row=0,column=0,rowspan=2,sticky='ew',pady=(0,8)); wave_card.columnconfigure(0,weight=1)
        ttk.Label(wave_card,text='Волновая форма исходного аудио',font=('Segoe UI',10,'bold')).grid(row=0,column=0,sticky='w',pady=(0,5))
        self.waveform=WaveformView(wave_card); self.waveform.grid(row=1,column=0,sticky='ew')
        fret_card=ttk.Frame(work,style='Card.TFrame',padding=(10,5)); fret_card.grid(row=2,column=0,sticky='ew',pady=(0,8)); fret_card.columnconfigure(0,weight=1)
        self.fretboard=FretboardView(fret_card); self.fretboard.grid(row=0,column=0,sticky='ew')
        paned=ttk.Panedwindow(work,orient='vertical'); paned.grid(row=3,column=0,sticky='nsew')
        tab_frame=ttk.Frame(paned,style='Card.TFrame',padding=10); tab_frame.columnconfigure(0,weight=1); tab_frame.rowconfigure(2,weight=1)
        tab_title=ttk.Frame(tab_frame); tab_title.grid(row=0,column=0,sticky='ew',pady=(0,5))
        ttk.Label(tab_title,textvariable=self.tab_heading,font=('Segoe UI',11,'bold')).pack(side='left')
        self.review_toggle=ttk.Button(tab_title,text='Проверить ноты',command=self._toggle_review); self.review_toggle.pack(side='right')
        metro=ttk.Frame(tab_frame); metro.grid(row=1,column=0,sticky='ew',pady=(0,5))
        ttk.Label(metro,textvariable=self.metro_label,font=('Segoe UI',11,'bold')).pack(side='left',padx=(0,8))
        ttk.Label(metro,textvariable=self.metro_beat,style='Hint.TLabel',font=('Segoe UI',11)).pack(side='left',padx=(0,8))
        self.metro_button=ttk.Button(metro,text='Метроном',command=self._toggle_metronome); self.metro_button.pack(side='left')
        self.tab=TabView(tab_frame,on_note=self._canvas_select,on_hover=self._hover_note); self.tab.grid(row=2,column=0,sticky='nsew')
        ttk.Label(tab_frame,text='Линии под цифрами показывают длительность; пустые участки — паузы. Коричневые ноты — на проверку; красные — не размещены.',wraplength=790).grid(row=3,column=0,sticky='ew',padx=6,pady=4)
        paned.add(tab_frame,weight=1)
        self.paned=paned
        self.review_open=False
        review=ttk.Frame(paned,style='Card.TFrame',padding=10); self.review=review; review.columnconfigure(0,weight=1); review.rowconfigure(2,weight=1)
        ttk.Label(review,text='Распознанные ноты и проверка аппликатуры',font=('Segoe UI',10,'bold')).grid(row=0,column=0,sticky='w')
        ttk.Checkbutton(review,text='Только сомнительные и неразмещённые',variable=self.flagged_only,command=self._fill_review).grid(row=1,column=0,sticky='w',pady=3)
        cols=('start','duration','pitch','string','fret','confidence','flag')
        self.tree=ttk.Treeview(review,columns=cols,show='headings',selectmode='browse',height=4)
        headings=('Начало','Длина','Нота','Струна','Лад','Уверенность','Проверка')
        widths=(85,70,55,54,46,90,175)
        for column, heading, w in zip(cols,headings,widths):
            self.tree.heading(column,text=heading); self.tree.column(column,width=w,minwidth=38,anchor='w',stretch=(column=='flag'))
        self.tree.grid(row=2,column=0,sticky='nsew'); self.tree.bind('<<TreeviewSelect>>',self._review_select)
        self.tree.tag_configure('warning',foreground='#9a6108'); self.tree.tag_configure('error',foreground='#ac2424')
        rscroll=ttk.Scrollbar(review,orient='vertical',command=self.tree.yview); rscroll.grid(row=2,column=1,sticky='ns'); self.tree.configure(yscrollcommand=rscroll.set)
        xscroll=ttk.Scrollbar(review,orient='horizontal',command=self.tree.xview); xscroll.grid(row=3,column=0,sticky='ew'); self.tree.configure(xscrollcommand=xscroll.set)
        assign=ttk.Frame(review); assign.grid(row=4,column=0,columnspan=2,sticky='ew',pady=(6,0)); assign.columnconfigure(2,weight=1)
        self.assignment_combo=ttk.Combobox(assign,textvariable=self.assignment,state='disabled',width=19); self.assignment_combo.grid(row=0,column=0,sticky='w')
        self.apply_button=ttk.Button(assign,text='Подтвердить',command=self._apply_assignment,state='disabled'); self.apply_button.grid(row=0,column=1,padx=6)
        self.delete_button=ttk.Button(assign,text='Удалить ноту',command=self._delete_note,state='disabled'); self.delete_button.grid(row=0,column=2,padx=4,sticky='w')
        ttk.Label(assign,textvariable=self.assignment_info,wraplength=540).grid(row=1,column=0,columnspan=3,sticky='ew',pady=(4,0)); 
        footer=ttk.Frame(self.root,style='Footer.TFrame',padding=(16,0,16,12)); footer.grid(row=3,column=0,sticky='ew'); footer.columnconfigure(0,weight=1)
        ttk.Label(footer,textvariable=self.status,style='Footer.TLabel',wraplength=1080,font=('Segoe UI',10,'bold')).grid(row=0,column=0,sticky='w')
        ttk.Label(footer,textvariable=self.summary,wraplength=1080,style='FooterHint.TLabel').grid(row=1,column=0,sticky='w',pady=(3,0))

    def _metro_bpm(self):
        return effective_bpm(self.tempo.get(),self.score.tempo if self.score is not None else None)

    def _refresh_metronome(self):
        try:
            bpm=self._metro_bpm()
        except ValueError:
            return
        self.metro_label.set(f'{bpm:g} BPM')

    def _metro_beat(self,beat,bpm):
        self.metro_label.set(f'{bpm:g} BPM')
        self.metro_beat.set(' '.join(('◆' if i==1 else '●') if i==beat else '○' for i in range(1,5)))

    def _toggle_metronome(self):
        if self.metronome.running:
            self._stop_metronome()
        else:
            try:
                self.metronome.start()
            except ValueError as exc:
                messagebox.showwarning('Метроном',str(exc),parent=self.root); return
            self.metro_button.configure(text='Стоп')

    def _stop_metronome(self):
        if self.metronome.running:
            self.metronome.stop()
            self.metro_button.configure(text='Метроном')
        self._refresh_metronome()

    def _toggle_review(self):
        self.review_open=not self.review_open
        if self.review_open:
            self.paned.add(self.review,weight=0)
            self.review_toggle.configure(text='Скрыть проверку')
            self._review_select(scroll=False)
        else:
            self.paned.forget(self.review)
            self.review_toggle.configure(text='Проверить ноты')

    def _theme_changed(self,_event=None):
        self._stop_metronome()
        self.theme_key=next((k for k,label in THEME_LABELS.items() if label==self.theme_choice.get()),self.theme_key)
        self._apply_theme()
        try:
            save_theme(self.theme_key)
        except OSError:
            self.status.set('Тема применена, но её не удалось сохранить в локальных настройках.')

    def _apply_theme(self):
        self.palette=self.theme_manager.apply(self.theme_key)
        self.tab.set_theme(self.theme_key)
        self.waveform.set_theme(self.theme_key)
        self.fretboard.set_theme(self.theme_key)
        light=self.theme_key=='4_light'
        self.tree.tag_configure('warning',foreground='#87530b' if light else '#ffd08a')
        self.tree.tag_configure('error',foreground='#a32132' if light else '#ff9ca6')

    def _instrument_changed(self, _event=None):
        instrument=INSTRUMENTS[self.instrument.get()]
        self.preset_combo.configure(values=tuple(PRESETS[instrument])+(CUSTOM,))
        self.preset.set('Стандартный'); self.tuning.set(PRESETS[instrument]['Стандартный'])

    def _preset_changed(self,_event=None):
        preset=self.preset.get()
        if preset != CUSTOM:
            self.tuning.set(PRESETS[INSTRUMENTS[self.instrument.get()]][preset])

    def _custom_tuned(self,_event=None):
        if self.tuning.get()!=PRESETS[INSTRUMENTS[self.instrument.get()]].get(self.preset.get()):
            self.preset.set(CUSTOM)

    def _advanced_settings(self):
        """Optional sensitivity controls; automatic instrument defaults stay available."""
        if self.busy:
            return
        window=tk.Toplevel(self.root)
        window.title('Чувствительность распознавания')
        window.transient(self.root); window.grab_set()
        window.configure(bg=self.palette['bg'])
        body=ttk.Frame(window,style='Shell.TFrame',padding=16)
        body.pack(fill='both',expand=True)
        ttk.Label(body,text='Дополнительные настройки',font=('Segoe UI',13,'bold')).grid(row=0,column=0,columnspan=2,sticky='w')
        ttk.Label(body,text='Пустое поле = настройка по умолчанию для инструмента.\nБольший порог уменьшает лишние ноты, но может пропустить тихие.',wraplength=430).grid(row=1,column=0,columnspan=2,sticky='w',pady=(7,12))
        labels=('Порог начала ноты (0–1)','Порог продолжения (0–1)','Минимальная длительность, мс (10–2000)')
        fields=[]
        settings=self.recognition_settings
        for row,(label,value) in enumerate(zip(labels,(settings.onset_threshold,settings.frame_threshold,settings.minimum_note_ms)),2):
            field=tk.StringVar(value='' if value is None else str(value))
            fields.append(field)
            ttk.Label(body,text=label).grid(row=row,column=0,sticky='w',pady=4)
            ttk.Entry(body,textvariable=field,width=12).grid(row=row,column=1,sticky='ew',padx=(10,0),pady=4)
        melodia=tk.BooleanVar(value=settings.melodia_trick)
        ttk.Checkbutton(body,text='Дополнительный поиск тихих и пропущенных нот',variable=melodia).grid(row=5,column=0,columnspan=2,sticky='w',pady=(8,10))
        buttons=ttk.Frame(body,style='Shell.TFrame'); buttons.grid(row=6,column=0,columnspan=2,sticky='ew')
        def reset():
            for field in fields: field.set('')
            melodia.set(True)
        def calibrated():
            profile=calibrated_mix_settings(INSTRUMENTS[self.instrument.get()])
            for field,value in zip(fields,(profile.onset_threshold,profile.frame_threshold,profile.minimum_note_ms)):
                field.set(str(value))
            melodia.set(profile.melodia_trick)
        def apply():
            try:
                values=[None if not f.get().strip() else float(f.get().replace(',','.')) for f in fields]
                self.recognition_settings=RecognitionSettings(*values,melodia.get())
            except ValueError as exc:
                messagebox.showerror('Проверьте параметры',str(exc),parent=window); return
            window.destroy()
        ttk.Button(buttons,text='По умолчанию',command=reset).pack(side='left')
        ttk.Button(body,text='Проба для микса (эксперимент)',command=calibrated).grid(row=7,column=0,columnspan=2,sticky='w',pady=(8,0))
        ttk.Button(buttons,text='Отмена',command=window.destroy).pack(side='right',padx=(7,0))
        ttk.Button(buttons,text='Применить',style='Accent.TButton',command=apply).pack(side='right')
        ttk.Label(body,text='Для первого запуска подготовьте FFmpeg. Для полного микса также нужны веса Demucs; изолированной дорожке они не нужны.',wraplength=430).grid(row=8,column=0,columnspan=2,sticky='w',pady=(14,4))
        ttk.Button(body,text='Подготовить FFmpeg…',command=lambda:self._prepare_models(window,tools_only=True)).grid(row=9,column=0,columnspan=2,sticky='ew',pady=(0,4))
        ttk.Button(body,text='Подготовить модели…',command=lambda:self._prepare_models(window)).grid(row=10,column=0,columnspan=2,sticky='ew')
        window.resizable(False,False)

    def _prepare_models(self,window=None,tools_only=False):
        """Only explicit consent starts the official weights download; never pass an audio path."""
        if self.busy:
            return
        detail=(
            'Из официального пакета imageio-ffmpeg на PyPI может понадобиться однократно загрузить FFmpeg '
            '(около 23 МБ; после распаковки около 65 МБ). Применяются условия лицензии FFmpeg (ffmpeg.org/legal.html).'
        )
        if not tools_only:
            detail += ('\n\nДля полного микса также загружаются официальные исследовательские веса '
                       'Demucs (около 52 МБ). Ознакомьтесь с условиями использования весов '
                       'на github.com/facebookresearch/demucs; программа предназначена для личного использования.')
        if not messagebox.askyesno(
            'Подготовить FFmpeg' if tools_only else 'Подготовить модели',
            detail+'\n\nФайл вашей музыки не отправляется. После подготовки распознавание полностью локальное. Продолжить?',
            parent=window or self.root,
        ):
            return
        if window is not None:
            window.destroy()
        self.cancel_event=Event()
        self.operation='tools' if tools_only else 'models'
        self._set_busy(True)
        self.status.set('Проверяю локальный FFmpeg…' if tools_only else 'Проверяю локальные инструменты и модель Demucs…')
        def worker():
            try:
                from . import recognition
                prepare=recognition.prepare_tools if tools_only else recognition.prepare_models
                prepare(progress=lambda text:self.queue.put(('progress',str(text))),cancel=self.cancel_event.is_set)
                self.queue.put(('models_cancelled' if self.cancel_event.is_set() else 'models_ready',tools_only))
            except Exception as error:
                self.queue.put(('models_cancelled',None) if self.cancel_event.is_set() else ('models_error',str(error) or type(error).__name__))
        Thread(target=worker,daemon=True,name='model-preparation').start()

    def _browse(self):
        value=filedialog.askopenfilename(parent=self.root,title='Выберите разрешённый аудиофайл',filetypes=[('Аудиофайлы','*.wav *.mp3 *.flac *.ogg *.m4a *.aac *.aiff *.aif *.opus *.wma'),('Все файлы','*.*')])
        if value:
            self.path.set(value)

    def _set_busy(self,busy):
        self.busy=busy
        if not busy: self.operation=None
        for widget in self.inputs:
            widget.state(['disabled'] if busy else ['!disabled'])
        self.start_button.configure(state='disabled' if busy else 'normal')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.export_button.configure(state='normal' if not busy and self.score is not None else 'disabled')
        if busy:
            self.assignment_combo.configure(state='disabled'); self.apply_button.configure(state='disabled'); self.delete_button.configure(state='disabled'); self.progress.start(12)
        else:
            self.progress.stop(); self._review_select()

    def _start(self):
        if self.busy: return
        try:
            options=validate_inputs(self.path.get(),INSTRUMENTS[self.instrument.get()],self.tuning.get(),self.isolated.get(),self.tempo.get(),self.max_fret.get())
        except (ValueError, OSError, KeyError) as error:
            messagebox.showerror('Проверьте параметры',str(error),parent=self.root); return
        options=replace(options,settings=self.recognition_settings)
        self.cancel_event=Event(); self.operation='recognition'; self._set_busy(True); self.status.set('Начинаю локальное распознавание…')
        self.waveform.set_waveform(None,'Чтение исходного файла…')
        def worker():
            try:
                waveform=load_waveform(options.path,self.cancel_event.is_set)
                self.queue.put(('waveform',waveform))
                if self.cancel_event.is_set():
                    self.queue.put(('cancelled',None)); return
                result=process(options,lambda text:self.queue.put(('progress',str(text))),self.cancel_event.is_set)
                self.queue.put(('cancelled' if result is None or self.cancel_event.is_set() else 'result',(result,options.path)))
            except Exception as error:
                self.queue.put(('cancelled',None) if self.cancel_event.is_set() else ('error',str(error) or type(error).__name__))
        Thread(target=worker,daemon=True,name='transcription').start()

    def _cancel(self):
        if not self.busy: return
        self.cancel_event.set(); self.cancel_button.configure(state='disabled')
        self.status.set('Отмена загрузки запрошена. Ожидаю завершения сетевой операции…' if self.operation in ('models','tools') else 'Отмена запрошена. Текущий шаг модели может завершаться не сразу…')

    def _poll(self):
        try:
            while True:
                kind,payload=self.queue.get_nowait()
                if kind=='progress':
                    if not self.cancel_event.is_set(): self.status.set(payload)
                elif kind=='waveform':
                    self.waveform.set_waveform(payload,'Предпросмотр недоступен для этого формата; распознавание может продолжиться.')
                elif kind=='result':
                    (self.score,self.tempo_hint),self.source=payload
                    self.tab_heading.set(f'Табулатура · 4/4 · {self.score.tempo:g} BPM')
                    self._refresh_metronome()
                    self.tab.set_score(self.score); self.fretboard.set_score(self.score); self._fill_review(); self._set_busy(False)
                    self.status.set('Табулатура построена. Проверьте сомнительные места перед экспортом.'); self._show_summary()
                elif kind=='models_ready':
                    self._set_busy(False); self.status.set('FFmpeg готов. Можно распознавать изолированные дорожки без интернета.' if payload else 'Локальные модели готовы. Теперь можно распознавать полный микс без интернета.')
                elif kind=='models_cancelled':
                    self._set_busy(False); self.status.set('Подготовка отменена.')
                elif kind=='models_error':
                    self._set_busy(False); self.status.set('Подготовка не завершена. При необходимости повторите её.')
                    if not self.closing: messagebox.showerror('Ошибка подготовки моделей',payload,parent=self.root)
                elif kind=='cancelled':
                    self._set_busy(False); self.status.set('Распознавание отменено. Предыдущий результат сохранён.')
                elif kind=='error':
                    self._set_busy(False); self.status.set('Распознавание не завершено. Предыдущий результат сохранён.')
                    if not self.closing:
                        messagebox.showerror('Ошибка обработки',payload.replace('(prepare_models)','(Настройки распознавания → Подготовить модели…)'),parent=self.root)
        except Empty:
            pass
        if self.closing and not self.busy:
            self.root.destroy(); return
        self.root.after(70,self._poll)

    def _show_summary(self):
        if self.score is None: return
        notes=[n for chord in self.score.chords for n in chord.notes]
        placed=sum(n.string is not None and n.fret is not None for n in notes)
        flagged=sum(review_flag(n)!='—' for n in notes)
        warnings=' '.join(map(str,self.score.warnings[:3]))
        if len(self.score.warnings)>3: warnings+=f' (+{len(self.score.warnings)-3} примечаний; проверьте список нот.)'
        text=(f'Файл: {self.source.name if self.source else "—"} | {self.score.tempo:g} BPM | '
              f'нот: {len(notes)}, размещено: {placed}, проверить: {flagged}. {self.tempo_hint}')
        if warnings: text+=f' Примечания исходного расчёта: {warnings}'
        self.summary.set(text)

    def _fill_review(self):
        current=self.tree.selection()
        selection=current[0] if current else None
        self.tree.delete(*self.tree.get_children())
        if self.score is None: return
        for i,chord in enumerate(self.score.chords):
            for j,note in enumerate(chord.notes):
                flag=review_flag(note)
                if self.flagged_only.get() and flag=='—': continue
                iid=f'{i}:{j}'
                row=(time_label(note.start),f'{note.end-note.start:.2f} с / {rhythm_label(note.end-note.start,self.score.tempo)}',note_name(note.midi),
                     note.string if note.string is not None else '—',note.fret if note.fret is not None else '—',f'{note.confidence:.0%}',flag)
                self.tree.insert('', 'end',iid=iid,values=row,tags=('error' if note.string is None or note.fret is None else 'warning' if flag!='—' else 'normal',))
        if selection and self.tree.exists(selection): self.tree.selection_set(selection)
        self._review_select()

    def _hover_note(self,i,j):
        if self.score is None: return
        if i is None:
            selected=self.tab.selected
            self.fretboard.show_note(self.score.chords[selected[0]].notes[selected[1]] if selected else None)
        else:
            self.fretboard.show_note(self.score.chords[i].notes[j])

    def _canvas_select(self,i,j):
        iid=f'{i}:{j}'
        if not self.tree.exists(iid):
            self.flagged_only.set(False); self._fill_review()
        if self.tree.exists(iid):
            self._selection_guard=True; self.tree.selection_set(iid); self.tree.see(iid); self._selection_guard=False
            self._review_select(scroll=False)

    def _review_select(self,_event=None,scroll=True):
        if self._selection_guard: return
        items=self.tree.selection()
        self.edit_options={}; self.assignment.set('')
        if not items or self.score is None:
            self.assignment_combo.configure(values=(),state='disabled'); self.apply_button.configure(state='disabled'); self.delete_button.configure(state='disabled')
            self.assignment_info.set('Выберите ноту на табулатуре или в таблице.'); self.fretboard.show_note(None); return
        i,j=map(int,items[0].split(':')); n=self.score.chords[i].notes[j]
        self.fretboard.show_note(n)
        if self.tab.selected!=(i,j): self.tab.select_note(i,j,scroll=scroll)
        choices=playable_choices(self.score,i,j)
        self.edit_options={f'Струна {string}, лад {fret}':(string,fret) for string,fret in choices}
        self.assignment_combo.configure(values=tuple(self.edit_options),state='readonly' if choices and not self.busy else 'disabled')
        self.apply_button.configure(state='normal' if choices and not self.busy else 'disabled')
        self.delete_button.configure(state='disabled' if self.busy else 'normal')
        if choices:
            label=next((key for key,v in self.edit_options.items() if v==(n.string,n.fret)),next(iter(self.edit_options)))
            self.assignment.set(label)
        self.assignment_info.set(('Доступные варианты не меняют высоту и время ноты. ' if choices else 'Нет свободной струны с подходящим ладом. ') + (getattr(n,'reason','') or ''))

    def _apply_assignment(self):
        if self.busy or self.score is None or not self.tree.selection(): return
        option=self.edit_options.get(self.assignment.get())
        if option is None: return
        i,j=map(int,self.tree.selection()[0].split(':'))
        try:
            self.score=assign_note(self.score,i,j,*option)
        except ValueError as error:
            messagebox.showerror('Аппликатура',str(error),parent=self.root); return
        self.tab.set_score(self.score); self.fretboard.set_score(self.score); self._fill_review(); self._show_summary()
        self.status.set('Аппликатура ноты подтверждена; высота и длительность сохранены.')

    def _delete_note(self):
        if self.busy or self.score is None or not self.tree.selection(): return
        i,j=map(int,self.tree.selection()[0].split(':'))
        note=self.score.chords[i].notes[j]
        if not messagebox.askyesno('Удалить ноту',f'Удалить распознанную ноту {note_name(note.midi)} в {time_label(note.start)}? Другие ноты не изменятся.',parent=self.root): return
        self.score=remove_note(self.score,i,j)
        self.tree.selection_remove(*self.tree.selection())
        self.tab.set_score(self.score); self.fretboard.set_score(self.score); self._fill_review(); self._show_summary()
        self.status.set('Нота удалена по вашему решению. Остальные ноты сохранены.')

    def _export(self):
        if self.busy or self.score is None: return
        missing=sum(n.string is None or n.fret is None for chord in self.score.chords for n in chord.notes)
        playable=sum(n.string is not None and n.fret is not None for chord in self.score.chords for n in chord.notes)
        if not playable:
            messagebox.showwarning('Экспорт недоступен','В табулатуре пока нет размещённых нот.',parent=self.root); return
        if missing and not messagebox.askyesno('Неполная табулатура',f'Неразмещённых нот: {missing}. Они не смогут попасть в GP5. Сохранить размещённые ноты?',parent=self.root): return
        file=filedialog.asksaveasfilename(parent=self.root,title='Сохранить табулатуру для Guitar Pro 5',initialfile=(self.source.stem if self.source else 'tablature')+'.gp5',defaultextension='.gp5',filetypes=[('Guitar Pro 5','*.gp5')])
        if not file: return
        try:
            from .tablature import export_gp5
            export_gp5(self.score,Path(file),title=self.source.stem if self.source else 'Audio to Tabs')
            self.status.set(f'GP5 сохранён: {file}')
        except Exception as error:
            messagebox.showerror('Ошибка сохранения',str(error) or type(error).__name__,parent=self.root)

    def _close(self):
        self._stop_metronome()
        if self.busy:
            if not messagebox.askyesno('Завершить работу','Подготовка моделей ещё идёт. Отменить и закрыть после завершения текущего шага?' if self.operation in ('models','tools') else 'Распознавание ещё идёт. Отменить и закрыть после завершения текущего шага?',parent=self.root): return
            self.closing=True; self._cancel(); return
        self.root.destroy()


def main():
    root=tk.Tk()
    Application(root)
    root.mainloop()
