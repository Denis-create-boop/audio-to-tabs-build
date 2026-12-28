"""Tkinter tablature view. Its layout is independent of audio recognition and UI styling."""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil, isfinite
from bisect import bisect_right
import tkinter as tk
from tkinter import ttk
from .themes import THEMES, DEFAULT_THEME, accent_ink

PITCH_NAMES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')


def note_name(midi: int) -> str:
    return f'{PITCH_NAMES[midi % 12]}{midi // 12 - 1}'


def time_label(seconds: float) -> str:
    minutes = int(seconds // 60)
    return f'{minutes:02d}:{seconds - minutes * 60:05.2f}'


def rhythm_label(seconds: float, tempo: float) -> str:
    """Standard approximated durations for labeling a continuous-time event."""
    beats = seconds * tempo / 60
    candidates = ((4, '1'), (3, '1/2.'), (2, '1/2'), (1.5, '1/4.'),
                  (1, '1/4'), (.75, '1/8.'), (.5, '1/8'), (.375, '1/16.'),
                  (.25, '1/16'), (.125, '1/32'))
    value, name = min(candidates, key=lambda pair: abs(beats - pair[0]))
    return name if abs(value - beats) <= max(.035, beats*.08) else f'{beats:.2f} дол.'


@dataclass(frozen=True)
class System:
    first_bar: int
    bars: int
    start: float
    end: float
    x: float
    y: float
    width: float
    bar_seconds: float
    # (absolute time, horizontal offset) anchor points for notation spacing.
    anchors: tuple[tuple[float, float], ...] = ()

    def x_at(self, seconds: float) -> float:
        if not self.anchors:
            return self.x + (seconds - self.start) / self.bar_seconds * (self.width / self.bars)
        index = max(0, min(len(self.anchors)-2, bisect_right(self.anchors, (seconds, float('inf')))-1))
        t0, px0 = self.anchors[index]
        t1, px1 = self.anchors[index+1]
        return self.x + px0 + (px1-px0) * max(0., min(1., (seconds-t0)/(t1-t0)))


def layout_systems(duration: float, tempo: float, strings: int, width: int,
                   attack_times=()) -> list[System]:
    """Wrap whole measures; give dense attacks room without changing note timing."""
    if not isfinite(duration) or duration < 0 or tempo <= 0 or strings < 1:
        raise ValueError('Некорректные параметры нотного представления.')
    x, margin = 96, 24
    available = max(330, width-x-margin)
    bar_seconds = 240.0 / tempo
    total_bars = max(1, ceil(duration/bar_seconds - 1e-8))
    by_bar = [[] for _ in range(total_bars)]
    for attack in sorted(set(attack_times)):
        if 0 <= attack < total_bars*bar_seconds:
            by_bar[min(total_bars-1, int(attack/bar_seconds))].append(attack)
    bar_anchors = []
    for bar, attacks in enumerate(by_bar):
        start, end = bar*bar_seconds, (bar+1)*bar_seconds
        # The 330 px baseline stays time-proportional; close attack columns get
        # extra notation space rather than collision or a displaced fret label.
        points = [(start, 0.)]
        scale = 330/bar_seconds
        for attack in attacks:
            if attack <= start+1e-8:
                continue
            t0, px0 = points[-1]
            points.append((attack, px0+max(45., (attack-t0)*scale)))
        t0, px0 = points[-1]
        points.append((end, px0+max(45. if attacks else 0., (end-t0)*scale)))
        bar_anchors.append(points)
    systems, current, total_width, first = [], [], 0., 0
    height = strings*23+100

    def append_system():
        bars = len(current)
        anchors = []
        offset = 0.
        for points in current:
            anchors.extend((t, offset+px) for t, px in points[:-1])
            offset += points[-1][1]
        anchors.append((current[-1][-1][0], offset))
        systems.append(System(first, bars, first*bar_seconds, (first+bars)*bar_seconds,
                              x, 28+len(systems)*height, offset, bar_seconds, tuple(anchors)))

    for index, points in enumerate(bar_anchors):
        bar_width = points[-1][1]
        if current and total_width+bar_width > available:
            append_system()
            current, total_width, first = [], 0., index
        current.append(points)
        total_width += bar_width
    if current:
        append_system()
    return systems


class TabView(ttk.Frame):
    """Scrollable time-aligned strings/frets view, replaceable by future design."""
    def __init__(self, parent, on_note=None, on_hover=None):
        super().__init__(parent)
        self.theme_key = DEFAULT_THEME
        self.on_note = on_note
        self.on_hover = on_hover
        self.hovered = None
        self.score = None
        self.selected = None
        self._resize_job = None
        self.canvas = tk.Canvas(self, bg=THEMES[self.theme_key]['score'], highlightthickness=0, takefocus=True)
        vertical = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        horizontal = ttk.Scrollbar(self, orient='horizontal', command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        self.columnconfigure(0, weight=1); self.rowconfigure(0, weight=1)
        self.canvas.bind('<Configure>', self._resize)
        self.canvas.bind('<MouseWheel>', lambda e: self.canvas.yview_scroll(-int(e.delta/120), 'units'))
        self.canvas.bind('<Button-4>', lambda _e: self.canvas.yview_scroll(-1, 'units'))
        self.canvas.bind('<Button-5>', lambda _e: self.canvas.yview_scroll(1, 'units'))
        self.canvas.bind('<Button-1>', self._click)
        self.canvas.bind('<Motion>', self._hover)
        self.canvas.bind('<Leave>', self._leave)
        self._draw()

    def _resize(self, _event):
        if self._resize_job is not None:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(90, self._draw)

    def set_theme(self,key):
        self.theme_key=key
        x,y=self.canvas.xview()[0],self.canvas.yview()[0]
        self.canvas.configure(bg=THEMES[key]['score'])
        self._draw()
        self.canvas.xview_moveto(x); self.canvas.yview_moveto(y)

    def set_score(self, score):
        self.score = score
        self.selected = None
        self._draw()
        self.canvas.yview_moveto(0)

    def select_note(self, chord_index: int, note_index: int, scroll=False):
        previous = self.selected
        self.selected = (chord_index, note_index)
        # Selection is a style change, not a score change. Even a score with
        # several thousand notes keeps its existing canvas items intact.
        colors = THEMES[self.theme_key]
        if previous is not None and previous != self.selected:
            i,j = previous
            self.canvas.itemconfigure(f'note-bg:{i}:{j}', fill=colors['score'])
            self.canvas.itemconfigure(f'note-text:{i}:{j}', fill=colors['ink'])
        self.canvas.itemconfigure(f'note-bg:{chord_index}:{note_index}', fill=colors['accent'])
        self.canvas.itemconfigure(f'note-text:{chord_index}:{note_index}', fill=accent_ink(self.theme_key))
        if scroll:
            bounds = self.canvas.bbox(f'note:{chord_index}:{note_index}')
            region = self.canvas.cget('scrollregion').split()
            if bounds and region and float(region[-1]) > 0:
                self.canvas.yview_moveto(max(0, (bounds[1]-45) / float(region[-1])))
                if float(region[-2]) > self.canvas.winfo_width():
                    left = self.canvas.canvasx(0)
                    if bounds[0] < left or bounds[2] > left+self.canvas.winfo_width():
                        self.canvas.xview_moveto(max(0,(bounds[0]-100)/float(region[-2])))

    def _current_note(self):
        current = self.canvas.find_withtag('current')
        if current:
            for tag in self.canvas.gettags(current[0]):
                if tag.startswith('note:'):
                    _, chord, note = tag.split(':')
                    return int(chord), int(note)
        return None

    def _click(self, _event):
        note = self._current_note()
        if note and self.on_note:
            self.on_note(*note)

    def _hover(self, _event):
        note = self._current_note()
        if note != self.hovered:
            self.hovered = note
            if self.on_hover: self.on_hover(*(note or (None,None)))

    def _leave(self,_event):
        self.hovered=None
        if self.on_hover: self.on_hover(None,None)

    def _draw(self):
        self._resize_job = None
        c = self.canvas
        c.delete('all')
        score = self.score
        key=getattr(self,'theme_key',DEFAULT_THEME); p=THEMES[key]
        width = max(c.winfo_width(), 450)
        if score is None:
            c.create_text(24, 28, text='После распознавания здесь появятся струны, лады и время.',
                          anchor='nw', fill=p['ink'], font=('Segoe UI', 11))
            c.configure(scrollregion=(0, 0, width, max(c.winfo_height(), 100)))
            return
        fret_color = p['ink']
        tunes = list(reversed(score.tuning))
        # Unassigned detections are intentionally NOT drawn below the strings.
        # They remain in the score and in the separate review list.
        def placed(note):
            return note.string is not None and note.fret is not None and 1 <= note.string <= len(tunes)

        chord_times = [(i, ch, [(j, n) for j,n in enumerate(ch.notes) if placed(n)])
                       for i,ch in enumerate(score.chords)]
        chord_times = [(i,ch,notes) for i,ch,notes in chord_times if notes]
        systems = layout_systems(score.duration, score.tempo, len(tunes), width,
                                 [ch.start for _,ch,_ in chord_times])
        # A sweeping index retains only currently sounding chords instead of
        # scanning every chord for every line of a long score.
        chord_times.sort(key=lambda item:item[1].start)
        chord_cursor = 0
        active_chords = []
        for system in systems:
            active_chords = [entry for entry in active_chords if entry[1].end > system.start]
            while chord_cursor < len(chord_times) and chord_times[chord_cursor][1].start < system.end:
                if chord_times[chord_cursor][1].end > system.start:
                    active_chords.append(chord_times[chord_cursor])
                chord_cursor += 1
            x, y = system.x, system.y
            top = y+43
            bottom = top+(len(tunes)-1)*23
            c.create_text(x, y-2, text=f'Такт {system.first_bar+1}     {time_label(system.start)}',
                          anchor='w', fill=p['ink'], font=('Segoe UI', 9, 'bold'))
            for i, pitch in enumerate(tunes):
                line_y = top+i*23
                c.create_text(25, line_y, text=f'{i+1}  {note_name(pitch)}', anchor='w',
                              fill=p['ink'], font=('Consolas', 10))
                c.create_line(x, line_y, x+system.width, line_y, fill=p['grid'], width=1)
            for bar in range(system.bars+1):
                px = system.x_at(system.start+bar*system.bar_seconds)
                c.create_line(px, top-7, px, bottom+7, fill=p['ink'], width=2)
                if bar < system.bars:
                    c.create_text(px+6, y+12, text=str(system.first_bar+bar+1), anchor='w',
                                  fill=p['ink'], font=('Segoe UI', 8))
                    for beat in range(1, 4):
                        gx = system.x_at(system.start+(bar+beat/4)*system.bar_seconds)
                        c.create_line(gx, top-4, gx, bottom+4, fill=p['grid'], dash=(2, 4))
            # Show individual sustained note paths on all systems they intersect.
            for chord_index, chord, notes in active_chords:
                if chord.end <= system.start or chord.start >= system.end:
                    continue
                if system.start <= chord.start < system.end:
                    cx = min(x+system.width-9, system.x_at(chord.start)+7)
                    c.create_text(cx, top-13, text=rhythm_label(max(n.end for _,n in notes)-chord.start, score.tempo),
                                  fill=p['ink'], font=('Consolas', 7), anchor='w')
                for note_index, note in notes:
                    if note.end <= system.start or chord.start >= system.end:
                        continue
                    tag = f'note:{chord_index}:{note_index}'
                    note_y = top+(note.string-1)*23
                    x0 = system.x_at(max(chord.start, system.start))
                    x1 = system.x_at(min(note.end, system.end))
                    color = fret_color
                    if x1-x0 > 10:
                        c.create_line(x0+2, note_y+8, x1-2, note_y+8, fill=color,
                                      width=2, stipple='gray50', tags=(tag,))
                    if system.start <= chord.start < system.end:
                        nx = min(x+system.width-8, max(x+8, x0+7))
                        label = str(note.fret)
                        selected = self.selected == (chord_index, note_index)
                        half_width = 10
                        c.create_rectangle(nx-half_width, note_y-9, nx+half_width, note_y+9,
                                           fill=p['accent'] if selected else p['score'],
                                           outline='', tags=(tag, f'note-bg:{chord_index}:{note_index}'))
                        c.create_text(nx, note_y, text=label, fill=accent_ink(key) if selected else color,
                                      font=('Consolas', 11, 'bold'), tags=(tag, f'note-text:{chord_index}:{note_index}'))
            # Show leading / intermediate / trailing silence from actual note intervals.
            intervals=sorted((max(n.start,system.start),min(n.end,system.end))
                             for _,_,notes in active_chords for _,n in notes
                             if n.start<system.end and n.end>system.start)
            cursor=system.start
            for a,b in intervals+[(min(system.end,score.duration),min(system.end,score.duration))]:
                if a>cursor:
                    start_x,end_x=system.x_at(cursor),system.x_at(a)
                    if end_x-start_x>15:
                        c.create_line(start_x+2,bottom+15,end_x-2,bottom+15,fill=p['grid'],dash=(4,3))
                        if end_x-start_x>45:
                            c.create_text((start_x+end_x)/2,bottom+24,text='Пауза '+rhythm_label(a-cursor,score.tempo),fill=p['ink'],font=('Segoe UI',7))
                cursor=max(cursor,b)
        last = systems[-1]
        height = last.y+len(tunes)*23+80
        c.configure(scrollregion=(0, 0, max(width, max(s.x+s.width+24 for s in systems)), height))
