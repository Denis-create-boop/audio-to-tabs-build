"""Windows/Tkinter interface with five approved selectable palettes."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
import math
import os
import re
from time import monotonic
from queue import Queue, Empty
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from typing import Optional, TYPE_CHECKING

from .tab_view import TabView, note_name, time_label, rhythm_label
from .fretboard import FretboardView
from .themes import ThemeManager, THEMES, THEME_LABELS, load_theme, save_theme
from .metronome import Metronome, effective_bpm
if TYPE_CHECKING:
    from .recognition import RecognitionSettings


def _default_recognition_settings():
    from .recognition import RecognitionSettings
    return RecognitionSettings()

PRESETS = {
    'guitar': {
        'Стандартный': 'E2 A2 D3 G3 B3 E4',
        'Eb стандартный': 'D#2 G#2 C#3 F#3 A#3 D#4',
        'D стандартный': 'D2 G2 C3 F3 A3 D4',
        'C стандартный': 'C2 F2 A#2 D#3 G3 C4',
        'Drop D': 'D2 A2 D3 G3 B3 E4',
        'Drop C#': 'C#2 G#2 C#3 F#3 A#3 D#4',
        'Drop C': 'C2 G2 C3 F3 A3 D4',
        'Drop B': 'B1 F#2 B2 E3 G#3 C#4',
        'Drop A': 'A1 E2 A2 D3 F#3 B3',
        'Открытый G': 'D2 G2 D3 G3 B3 D4',
        'Открытый D': 'D2 A2 D3 F#3 A3 D4',
        'DADGAD': 'D2 A2 D3 G3 A3 D4',
        '7 струн — B': 'B1 E2 A2 D3 G3 B3 E4',
        '7 струн — Drop A': 'A1 E2 A2 D3 G3 B3 E4',
    },
    'bass': {
        'Стандартный': 'E1 A1 D2 G2',
        'Eb стандартный': 'D#1 G#1 C#2 F#2',
        'D стандартный': 'D1 G1 C2 F2',
        'C стандартный': 'C1 F1 A#1 D#2',
        'Drop D': 'D1 A1 D2 G2',
        'Drop C': 'C1 G1 C2 F2',
        'Drop B': 'B0 F#1 B1 E2',
        'Drop A': 'A0 E1 A1 D2',
        '5 струн — B': 'B0 E1 A1 D2 G2',
        '5 струн — Drop A': 'A0 E1 A1 D2 G2',
        '5 струн — A стандартный': 'A0 D1 G1 C2 F2',
        '6 струн — B': 'B0 E1 A1 D2 G2 C3',
        '6 струн — Drop A': 'A0 E1 A1 D2 G2 C3',
    },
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
    settings: RecognitionSettings = field(default_factory=_default_recognition_settings)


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
    notes[note_index] = replace(notes[note_index], string=string, fret=fret, ambiguous=False,
                                reason=notes[note_index].reason if notes[note_index].detected_end is not None else '')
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
        return getattr(note,'reason','') or 'Не размещена'
    flags = []
    if note.confidence < .6:
        flags.append('Низкая уверенность')
    if note.ambiguous:
        flags.append('Варианты аппликатуры')
    if getattr(note,'reason',''):
        flags.append(note.reason)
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
        self._recognition_settings = None
        self._last_preset = 'Стандартный'
        self.status = tk.StringVar(value='Выберите инструмент, строй и собственный/разрешённый аудиофайл.')
        self.progress_label=tk.StringVar(value='Готово к запуску')
        self._progress_start=None
        self._progress_stage=''
        self.summary = tk.StringVar(value='Распознавание выполняется локально. Положение нот на грифе — оценка.')
        self.tab_heading = tk.StringVar(value='Табулатура · 4/4')
        self.metro_label = tk.StringVar(value='120 BPM')
        self.metro_beat = tk.StringVar(value='○ ○ ○ ○')
        self.flagged_only = tk.BooleanVar(value=True)
        self.assignment = tk.StringVar()
        self.assignment_info = tk.StringVar(value='Выберите ноту на табулатуре или в таблице.')
        self.queue = Queue()
        self.cancel_event = Event()
        self.busy = False
        self.operation = None
        self.setup_window = None
        self._setup_job = None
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
        self._apply_theme(style=False)
        self._preview_tuning()
        self._poll_job=self.root.after(70,self._poll)
        self.root.bind('<Destroy>',self._on_destroy,add='+')

    def _on_destroy(self,event):
        if event.widget is self.root:
            for job in (self._poll_job,self._setup_job):
                if job is not None:self.root.after_cancel(job)
            self._poll_job=None;self._setup_job=None

    def _startup_setup_check(self,force=False):
        """After mapping, check only the local decoder/model cache in the background."""
        self._setup_job=None
        if not force and os.environ.get('AUDIO_TO_TABS_SKIP_SETUP_PROMPT')=='1':
            return
        def worker():
            try:
                from .recognition import local_tools_status
                availability=local_tools_status()
                self.queue.put(('setup_availability',(availability.ffmpeg,availability.demucs)))
            except Exception:
                # A startup capability check must not stop offline use.
                self.queue.put(('setup_check_failed',None))
        Thread(target=worker,daemon=True,name='setup-readiness').start()

    def _setup_welcome(self,tools_ready,models_ready):
        if self.busy or self.closing or (tools_ready and models_ready):
            return
        if self.setup_window is not None and self.setup_window.winfo_exists():
            self.setup_window.lift();return
        window=tk.Toplevel(self.root)
        self.setup_window=window
        window.title('Первичная настройка Audio to Tabs')
        window.transient(self.root);window.configure(bg=self.palette['bg'])
        body=ttk.Frame(window,padding=18);body.pack(fill='both',expand=True)
        ttk.Label(body,text='Подготовка к работе',font=('Segoe UI',14,'bold')).pack(anchor='w')
        explanation='Для распознавания целой песни нужен Demucs; FFmpeg читает большинство аудиоформатов. Подготовка бесплатна, выполняется один раз, с официальных источников.'
        ttk.Label(body,text=explanation,wraplength=415).pack(anchor='w',pady=(8,10))
        ttk.Label(body,text='FFmpeg: '+('готов' if tools_ready else 'не подготовлен')+'\nDemucs: '+('готов' if models_ready else 'не подготовлен'),font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(0,8))
        ttk.Label(body,text='Можно пропустить. Аудио не отправляется; загрузка начинается только после вашего подтверждения.',wraplength=415,style='Hint.TLabel').pack(anchor='w')
        buttons=ttk.Frame(body);buttons.pack(fill='x',pady=(14,0))
        ttk.Button(buttons,text='Пропустить',command=window.destroy).pack(side='right',padx=(5,0))
        if not tools_ready and not models_ready:
            ttk.Button(buttons,text='Только FFmpeg',command=lambda:self._prepare_models(window,tools_only=True)).pack(side='left',padx=(0,5))
        ttk.Button(buttons,text='Подготовить',style='Accent.TButton',command=lambda:self._prepare_models(window,tools_only=models_ready)).pack(side='left')
        window.resizable(False,False)
        # Nonblocking modal: Tk's event loop continues; skip or X closes immediately.
        window.grab_set();window.lift()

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
        sidebar=ttk.Frame(shell,style='Shell.TFrame'); sidebar.grid(row=0,column=0,sticky='nsw',padx=(0,12)); sidebar.rowconfigure(0,weight=1)
        self.controls_canvas=tk.Canvas(sidebar,width=250,bg=self.palette['bg'],highlightthickness=0)
        self.controls_canvas.grid(row=0,column=0,sticky='ns')
        sidebar_scroll=ttk.Scrollbar(sidebar,orient='vertical',command=self.controls_canvas.yview)
        sidebar_scroll.grid(row=0,column=1,sticky='ns');self.controls_canvas.configure(yscrollcommand=sidebar_scroll.set)
        controls=ttk.Frame(self.controls_canvas,style='Card.TFrame',padding=12)
        controls.columnconfigure(0,weight=1)
        control_window=self.controls_canvas.create_window(0,0,window=controls,anchor='nw')
        def control_resize(_event=None):
            self.controls_canvas.configure(scrollregion=self.controls_canvas.bbox('all'),width=max(250,controls.winfo_reqwidth()))
        controls.bind('<Configure>',control_resize)
        self.controls_canvas.bind('<Configure>',lambda event:self.controls_canvas.itemconfigure(control_window,width=event.width))
        self.controls_canvas.bind('<MouseWheel>',lambda event:self.controls_canvas.yview_scroll(-int(event.delta/120),'units'))
        def caption(text,row):
            ttk.Label(controls,text=text).grid(row=row,column=0,sticky='w',pady=(7,2))
        caption('Инструмент',0)
        inst=ttk.Combobox(controls,textvariable=self.instrument,values=tuple(INSTRUMENTS),state='readonly',width=23)
        self.instrument_combo=inst
        inst.grid(row=1,column=0,sticky='ew'); inst.bind('<<ComboboxSelected>>',self._instrument_changed)
        caption('Строй',2)
        self.preset_combo=ttk.Combobox(controls,textvariable=self.preset,values=tuple(PRESETS['guitar'])+(CUSTOM,),state='readonly',width=23)
        self.preset_combo.grid(row=3,column=0,sticky='ew'); self.preset_combo.bind('<<ComboboxSelected>>',self._preset_changed)
        caption('Струны: от низкой к высокой',4)
        tuning_row=ttk.Frame(controls); tuning_row.grid(row=5,column=0,sticky='ew'); tuning_row.columnconfigure(0,weight=1)
        tune=ttk.Entry(tuning_row,textvariable=self.tuning,width=16,state='readonly'); tune.grid(row=0,column=0,sticky='ew')
        self.custom_button=ttk.Button(tuning_row,text='Свой…',command=self._custom_tuning); self.custom_button.grid(row=0,column=1,padx=(4,0))
        caption('Темп (BPM или Авто)',6)
        bpm=ttk.Entry(controls,textvariable=self.tempo); bpm.grid(row=7,column=0,sticky='ew')
        caption('Максимальный лад',8)
        frets=ttk.Spinbox(controls,from_=1,to=36,textvariable=self.max_fret); frets.grid(row=9,column=0,sticky='ew'); self.max_fret.trace_add('write',lambda *_:self._preview_tuning())
        caption('Аудиофайл',10)
        path_entry=ttk.Entry(controls,textvariable=self.path,width=25); path_entry.grid(row=11,column=0,sticky='ew')
        browse=ttk.Button(controls,text='Выбрать файл…',command=self._browse); browse.grid(row=12,column=0,sticky='ew',pady=(4,2))
        iso=ttk.Checkbutton(controls,text='Изолированная партия',variable=self.isolated); iso.grid(row=13,column=0,sticky='w',pady=(8,0))
        ttk.Label(controls,text='Только файл с отдельной партией. Для целой песни не включать: дорожка выделится автоматически.',style='Hint.TLabel',font=('Segoe UI',9),wraplength=220).grid(row=14,column=0,sticky='w')
        self.inputs += [inst,self.preset_combo,tune,self.custom_button,bpm,frets,path_entry,browse,iso]
        self.start_button=ttk.Button(controls,text='Распознать табулатуру',style='Accent.TButton',command=self._start); self.start_button.grid(row=15,column=0,sticky='ew',pady=(15,5))
        self.cancel_button=ttk.Button(controls,text='Отмена',command=self._cancel,state='disabled'); self.cancel_button.grid(row=16,column=0,sticky='ew',pady=3)
        self.progress=ttk.Progressbar(controls,mode='indeterminate'); self.progress.grid(row=17,column=0,sticky='ew',pady=(8,2))
        ttk.Label(controls,textvariable=self.progress_label,wraplength=220,style='Hint.TLabel',font=('Segoe UI',9)).grid(row=18,column=0,sticky='w',pady=(0,8))
        self.export_button=ttk.Button(controls,text='Сохранить GP5…',command=self._export,state='disabled'); self.export_button.grid(row=19,column=0,sticky='ew')
        work=ttk.Frame(shell,style='Shell.TFrame'); work.grid(row=0,column=1,sticky='nsew'); work.columnconfigure(0,weight=1); work.rowconfigure(1,weight=1)
        fret_card=ttk.Frame(work,style='Card.TFrame',padding=(10,5)); fret_card.grid(row=0,column=0,sticky='ew',pady=(0,8)); fret_card.columnconfigure(0,weight=1)
        self.fretboard=FretboardView(fret_card); self.fretboard.grid(row=0,column=0,sticky='ew')
        paned=ttk.Panedwindow(work,orient='vertical'); paned.grid(row=1,column=0,sticky='nsew')
        tab_frame=ttk.Frame(paned,style='Card.TFrame',padding=10); tab_frame.columnconfigure(0,weight=1); tab_frame.rowconfigure(2,weight=1)
        tab_title=ttk.Frame(tab_frame); tab_title.grid(row=0,column=0,sticky='ew',pady=(0,5))
        ttk.Label(tab_title,textvariable=self.tab_heading,font=('Segoe UI',11,'bold')).pack(side='left')
        self.review_toggle=ttk.Button(tab_title,text='Проверить ноты',command=self._toggle_review); self.review_toggle.pack(side='right')
        metro=ttk.Frame(tab_frame); metro.grid(row=1,column=0,sticky='ew',pady=(0,5))
        ttk.Label(metro,textvariable=self.metro_label,font=('Segoe UI',11,'bold')).pack(side='left',padx=(0,8))
        ttk.Label(metro,textvariable=self.metro_beat,style='Hint.TLabel',font=('Segoe UI',11)).pack(side='left',padx=(0,8))
        self.metro_button=ttk.Button(metro,text='Метроном',command=self._toggle_metronome); self.metro_button.pack(side='left')
        self.tab=TabView(tab_frame,on_note=self._canvas_select,on_hover=self._hover_note); self.tab.grid(row=2,column=0,sticky='nsew')
        ttk.Label(tab_frame,text='Линии под цифрами — длительность. Пустые участки — нет размещённых нот. Сомнительные и неразмещённые ноты — отдельно в списке проверки.',wraplength=790).grid(row=3,column=0,sticky='ew',padx=6,pady=4)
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
            self._show_summary()
            self._review_select(scroll=False)
        else:
            self.paned.forget(self.review)
            self.review_toggle.configure(text='Проверить ноты')
            self._show_summary()

    def _theme_changed(self,_event=None):
        self._stop_metronome()
        self.theme_key=next((k for k,label in THEME_LABELS.items() if label==self.theme_choice.get()),self.theme_key)
        self._apply_theme()
        try:
            save_theme(self.theme_key)
        except OSError:
            self.status.set('Тема применена, но её не удалось сохранить в локальных настройках.')

    def _apply_theme(self,style=True):
        if style: self.palette=self.theme_manager.apply(self.theme_key)
        self.tab.set_theme(self.theme_key)
        self.controls_canvas.configure(bg=self.palette['bg'])
        self.fretboard.set_theme(self.theme_key)
        light=self.theme_key=='4_light'
        self.tree.tag_configure('warning',foreground='#87530b' if light else '#ffd08a')
        self.tree.tag_configure('error',foreground='#a32132' if light else '#ff9ca6')

    @property
    def recognition_settings(self):
        if self._recognition_settings is None:
            self._recognition_settings=_default_recognition_settings()
        return self._recognition_settings

    @recognition_settings.setter
    def recognition_settings(self,value):
        self._recognition_settings=value

    def _instrument_changed(self, _event=None):
        instrument=INSTRUMENTS[self.instrument.get()]
        self.preset_combo.configure(values=tuple(PRESETS[instrument])+(CUSTOM,))
        self.preset.set('Стандартный'); self._last_preset='Стандартный'
        self.tuning.set(PRESETS[instrument]['Стандартный'])
        self._preview_tuning()

    def _preset_changed(self,_event=None):
        preset=self.preset.get()
        if preset == CUSTOM:
            self._custom_tuning()
        else:
            self._last_preset=preset
            self.tuning.set(PRESETS[INSTRUMENTS[self.instrument.get()]][preset])
            self._preview_tuning()

    def _preview_tuning(self):
        # A previous score keeps its own tuning until successfully replaced.
        if self.score is not None or not hasattr(self,'fretboard'):
            return
        from .tablature import parse_tuning
        try:
            tuning=parse_tuning(self.tuning.get(),INSTRUMENTS[self.instrument.get()])
            max_fret=int(self.max_fret.get())
            if not 1<=max_fret<=36: return
        except ValueError:
            return
        self.fretboard.set_preview(tuning,max_fret)

    def _custom_tuning(self):
        if self.busy:
            return
        from .tablature import parse_tuning
        instrument=INSTRUMENTS[self.instrument.get()]
        original=self._last_preset
        pitches=list(parse_tuning(self.tuning.get(),instrument))
        window=tk.Toplevel(self.root)
        window.title('Свой строй'); window.transient(self.root); window.grab_set()
        window.configure(bg=self.palette['bg'])
        body=ttk.Frame(window,padding=16); body.pack(fill='both',expand=True)
        ttk.Label(body,text='Свой строй',font=('Segoe UI',13,'bold')).grid(row=0,column=0,columnspan=3,sticky='w')
        count=tk.StringVar(value=str(len(pitches)))
        ttk.Label(body,text='Количество струн (4–7)').grid(row=1,column=0,sticky='w',pady=8)
        counts=ttk.Combobox(body,textvariable=count,values=('4','5','6','7'),state='readonly',width=5)
        counts.grid(row=1,column=1,sticky='w')
        ttk.Label(body,text='От толстой к тонкой. Нота и октава каждой струны.',wraplength=365).grid(row=2,column=0,columnspan=3,sticky='w',pady=(0,8))
        rows=ttk.Frame(body); rows.grid(row=3,column=0,columnspan=3,sticky='ew')
        fields=[]
        notes=('C','C#','D','D#','E','F','F#','G','G#','A','A#','B')
        def valid_current():
            return [n.get()+o.get() for n,o in fields]
        def resize(_event=None):
            nonlocal pitches
            if fields:
                try:pitches=list(parse_tuning(' '.join(valid_current()),instrument))
                except ValueError as exc:
                    count.set(str(len(fields))); messagebox.showerror('Проверьте строй',str(exc),parent=window); return
            size=int(count.get())
            if size<len(pitches):pitches=pitches[-size:]
            while size>len(pitches):pitches.insert(0,max(0,pitches[0]-5))
            for child in rows.winfo_children():child.destroy()
            fields.clear()
            for index,midi in enumerate(pitches):
                pitch=tk.StringVar(value=notes[midi%12]); octave=tk.StringVar(value=str(midi//12-1))
                ttk.Label(rows,text=f'Струна {size-index}').grid(row=index,column=0,sticky='w',padx=(0,12),pady=3)
                pitch_box=ttk.Combobox(rows,textvariable=pitch,values=notes,state='readonly',width=6)
                pitch_box.grid(row=index,column=1,padx=4,pady=3)
                octave_box=ttk.Combobox(rows,textvariable=octave,state='readonly',width=5)
                octave_box.grid(row=index,column=2,padx=4,pady=3)
                def update_octaves(_event=None,pitch=pitch,octave=octave,octave_box=octave_box):
                    allowed=tuple(str(n) for n in range(-1,10 if notes.index(pitch.get())<=7 else 9))
                    octave_box.configure(values=allowed)
                    if octave.get() not in allowed:
                        octave.set(allowed[-1])
                        self.status.set('Октава 9 недоступна для этой ноты; выбрана допустимая октава 8.')
                pitch_box.bind('<<ComboboxSelected>>',update_octaves)
                update_octaves()
                fields.append((pitch,octave))
        def cancel():
            self.preset.set(original); window.destroy()
        def apply():
            try:
                tuning=parse_tuning(' '.join(valid_current()),instrument)
            except ValueError as exc:
                messagebox.showerror('Проверьте строй',str(exc),parent=window); return
            self.tuning.set(' '.join(note_name(n) for n in tuning))
            self._last_preset=CUSTOM; self.preset.set(CUSTOM); window.destroy(); self._preview_tuning()
        controls=ttk.Frame(body); controls.grid(row=4,column=0,columnspan=3,sticky='ew',pady=(12,0))
        ttk.Button(controls,text='Отмена',command=cancel).pack(side='right',padx=(5,0))
        ttk.Button(controls,text='Применить',style='Accent.TButton',command=apply).pack(side='right')
        counts.bind('<<ComboboxSelected>>',resize)
        window.protocol('WM_DELETE_WINDOW',cancel)
        window.resizable(False,False)
        resize()

    def _advanced_settings(self):
        """Optional sensitivity controls; automatic instrument defaults stay available."""
        from .recognition import RecognitionSettings, calibrated_mix_settings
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

    def _update_elapsed(self):
        if self._progress_start is not None:
            seconds=int(monotonic()-self._progress_start)
            mins,secs=divmod(seconds,60)
            self.progress_label.set(f'{mins:02d}:{secs:02d} · {self._progress_stage}')

    def _show_progress(self,message):
        self.status.set(message)
        match=re.fullmatch(r'Разделение микса: (\d{1,3})%',message)
        if match and 0<=int(match.group(1))<=100:
            percent=int(match.group(1))
            self.progress.stop();self.progress.configure(mode='determinate',maximum=100,value=percent)
            self._progress_stage=f'Разделение: {percent}% этапа'
        else:
            if self.progress.cget('mode')!='indeterminate':
                self.progress.configure(mode='indeterminate',value=0);self.progress.start(12)
            if 'Декодирование' in message:self._progress_stage='Декодирование'
            elif 'Разделение микса' in message:self._progress_stage='Разделение микса'
            elif 'Распознавание высоты' in message:self._progress_stage='Распознавание нот'
            elif 'Подбираю струны' in message:self._progress_stage='Построение табулатуры'
            elif 'Загружено' in message or 'загрузка' in message.lower():self._progress_stage='Загрузка инструментов'
            else:self._progress_stage='Подготовка'
        self._update_elapsed()

    def _set_busy(self,busy,completed=False):
        self.busy=busy
        if not busy: self.operation=None
        for widget in self.inputs:
            widget.state(['disabled'] if busy else ['!disabled'])
        self.start_button.configure(state='disabled' if busy else 'normal')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.export_button.configure(state='normal' if not busy and self.score is not None else 'disabled')
        if busy:
            self.assignment_combo.configure(state='disabled'); self.apply_button.configure(state='disabled'); self.delete_button.configure(state='disabled')
            self._progress_start=monotonic();self._progress_stage='Подготовка';self._update_elapsed()
            self.progress.configure(mode='indeterminate',value=0);self.progress.start(12)
        else:
            self.progress.stop();self.progress.configure(mode='determinate',maximum=100,value=100 if completed else 0)
            self._progress_stage='Завершено' if completed else 'Остановлено';self._update_elapsed();self._progress_start=None
            self._review_select()

    def _start(self):
        if self.busy: return
        try:
            options=validate_inputs(self.path.get(),INSTRUMENTS[self.instrument.get()],self.tuning.get(),self.isolated.get(),self.tempo.get(),self.max_fret.get())
        except (ValueError, OSError, KeyError) as error:
            messagebox.showerror('Проверьте параметры',str(error),parent=self.root); return
        options=replace(options,settings=self.recognition_settings)
        self.cancel_event=Event(); self.operation='recognition'; self._set_busy(True); self.status.set('Начинаю локальное распознавание…')
        def worker():
            try:
                # Check local preparation only; never download during recognition.
                portable_formats={'.wav','.flac','.aiff','.aif','.ogg'}
                if not options.isolated or options.path.suffix.lower() not in portable_formats:
                    from .recognition import local_tools_status
                    self.queue.put(('progress','Проверяю локальные инструменты…'))
                    availability=local_tools_status()
                    if self.cancel_event.is_set():
                        self.queue.put(('cancelled',None));return
                    if not availability.ffmpeg or (not options.isolated and not availability.demucs):
                        self.queue.put(('needs_setup',(availability.ffmpeg,availability.demucs)));return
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
        self._poll_job=None
        try:
            while True:
                kind,payload=self.queue.get_nowait()
                if kind=='progress':
                    if not self.cancel_event.is_set(): self._show_progress(payload)
                elif kind=='setup_availability':
                    self._setup_welcome(*payload)
                elif kind=='setup_check_failed':
                    if not self.busy: self.status.set('Локальные зависимости не удалось проверить. При необходимости подготовьте их в настройках.')
                elif kind=='needs_setup':
                    self._set_busy(False)
                    self.status.set('Нужна однократная подготовка локальных инструментов. Загрузка только по вашему согласию.')
                    self._setup_welcome(*payload)
                elif kind=='result':
                    (self.score,self.tempo_hint),self.source=payload
                    self.tab_heading.set(f'Табулатура · 4/4 · {self.score.tempo:g} BPM')
                    self._refresh_metronome()
                    self.tab.set_score(self.score); self.fretboard.set_score(self.score); self._fill_review(); self._set_busy(False,completed=True)
                    self.status.set('Табулатура построена. Проверьте сомнительные места перед экспортом.'); self._show_summary()
                elif kind=='models_ready':
                    self._set_busy(False,completed=True); self.status.set('FFmpeg готов. Можно распознавать изолированные дорожки без интернета.' if payload else 'Локальные модели готовы. Теперь можно распознавать полный микс без интернета.')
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
                        if '(prepare_models)' in payload or '(prepare-tools)' in payload:
                            self._startup_setup_check(force=True)
                        else:
                            messagebox.showerror('Ошибка обработки',payload,parent=self.root)
        except Empty:
            pass
        if self.busy:self._update_elapsed()
        if self.closing and not self.busy:
            self.root.destroy(); return
        self._poll_job=self.root.after(70,self._poll)

    def _show_summary(self):
        if self.score is None: return
        notes=[n for chord in self.score.chords for n in chord.notes]
        placed=sum(n.string is not None and n.fret is not None for n in notes)
        flagged=sum(review_flag(n)!='—' for n in notes)
        self.review_toggle.configure(text=f'Проверить ноты ({flagged})' if not self.review_open else f'Скрыть проверку ({flagged})')
        text=(f'Файл: {self.source.name if self.source else "—"} | {self.score.tempo:g} BPM | '
              f'нот: {len(notes)}, размещено: {placed}, проверить: {flagged}. {self.tempo_hint}')
        if self.score.warnings: text+=f' Примечаний исходного расчёта: {len(self.score.warnings)}.'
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
        self.assignment_info.set(('Доступные варианты не меняют высоту и время ноты. ' if choices else 'Нет свободной струны с подходящим ладом. ') + (getattr(n,'reason','') or '') + (f' Исходное окончание: {time_label(n.detected_end)}.' if n.detected_end is not None else ''))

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


def main(on_ready=None):
    """Call on_ready(root) after the actual application window is mapped."""
    root=tk.Tk()
    root.withdraw()
    try:
        app=Application(root)
        root.update_idletasks()
        root.deiconify()
        root.update()
        if on_ready is not None:
            on_ready(root)
        root.lift()
        root.after_idle(root.lift)
        app._setup_job=root.after(200,app._startup_setup_check)
        root.mainloop()
    except Exception:
        try: root.destroy()
        except tk.TclError: pass
        raise
