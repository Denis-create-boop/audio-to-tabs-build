"""Interactive guitar/bass fretboard reflecting detected notes, not invented ones."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from .tab_view import note_name, rhythm_label
from .themes import THEMES, DEFAULT_THEME

RU_NOTES=('До','До♯','Ре','Ре♯','Ми','Фа','Фа♯','Соль','Соль♯','Ля','Ля♯','Си')


class FretboardView(ttk.Frame):
    def __init__(self,parent):
        super().__init__(parent)
        self.palette=THEMES[DEFAULT_THEME]
        self.score=None; self.note=None
        self.preview=None
        self.expanded=True
        self.columnconfigure(0,weight=1)
        top=ttk.Frame(self); top.grid(row=0,column=0,sticky='ew',pady=(0,4)); top.columnconfigure(1,weight=1)
        self.toggle=ttk.Button(top,text='Скрыть гриф',command=self._toggle,width=15); self.toggle.grid(row=0,column=0,sticky='w')
        self.description=tk.StringVar(value='Наведите на цифру табулатуры или выберите ноту в списке.')
        ttk.Label(top,textvariable=self.description,wraplength=620).grid(row=0,column=1,padx=10,sticky='ew')
        self.canvas=tk.Canvas(self,height=70,bg=self.palette['well'],highlightthickness=0)
        self.canvas.grid(row=1,column=0,sticky='ew')
        self.scroll=ttk.Scrollbar(self,orient='horizontal',command=self.canvas.xview)
        self.scroll.grid(row=2,column=0,sticky='ew');self.canvas.configure(xscrollcommand=self.scroll.set)
        self.canvas.bind('<Configure>',lambda _e:self._draw())

    def set_theme(self,key):
        self.palette=THEMES[key]; position=self.canvas.xview()[0]; self.canvas.configure(bg=self.palette['well']); self._draw(); self.canvas.xview_moveto(position)

    def _toggle(self):
        self.expanded=not self.expanded
        if self.expanded:
            self.canvas.grid(); self.scroll.grid(); self.toggle.configure(text='Скрыть гриф'); self._draw()
        else:
            self.canvas.grid_remove(); self.scroll.grid_remove(); self.toggle.configure(text='Показать гриф')

    def set_preview(self,tuning,max_fret):
        if self.score is not None:
            return
        preview=(tuple(tuning),max_fret)
        if preview==self.preview:return
        self.preview=preview
        self.description.set('Предпросмотр выбранного строя. Ноты появятся после распознавания.')
        if self.canvas.winfo_ismapped(): self._draw()

    def set_score(self,score):
        self.score=score; self.note=None
        self.description.set('Наведите на цифру табулатуры или выберите ноту в списке.')
        self._draw()

    def show_note(self,note):
        if note is self.note: return
        self.note=note
        if note is None:
            self.description.set('Наведите на цифру табулатуры или выберите ноту в списке.')
        elif note.string is None or note.fret is None:
            self.description.set(f'Распознано: {RU_NOTES[note.midi%12]} ({note_name(note.midi)}) · {note.end-note.start:.2f} с — не размещена на грифе.')
        else:
            duration=note.end-note.start
            rhythm=rhythm_label(duration,self.score.tempo) if self.score else ''
            self.description.set(f'Распознано: {RU_NOTES[note.midi%12]} ({note_name(note.midi)}) · струна {note.string} · лад {note.fret} · {duration:.2f} с ({rhythm})')
        self._draw_marker()
        if self.score and note and note.fret is not None:
            bounds=self.canvas.bbox('selected_fret')
            region=self.canvas.cget('scrollregion').split()
            if bounds and region and float(region[2])>self.canvas.winfo_width():
                left=self.canvas.canvasx(0); right=left+self.canvas.winfo_width()
                if bounds[0]<left or bounds[2]>right:
                    self.canvas.xview_moveto(max(0,(bounds[0]-60)/float(region[2])))

    def _draw(self):
        c=self.canvas; c.delete('all')
        width=max(c.winfo_width(),450)
        if self.score is None and self.preview is None:
            c.create_text(16,25,text='Гриф появится после распознавания.',fill=self.palette['muted'],anchor='w',font=('Segoe UI',9)); return
        raw_tuning,max_fret=(self.score.tuning,self.score.max_fret) if self.score is not None else self.preview
        tuning=list(reversed(raw_tuning)); strings=len(tuning)
        left,step,top,spacing=62,29,25,11
        total_width=max(width,left+(max_fret+1)*step+12)
        height=top+(strings-1)*spacing+14
        c.configure(height=height,scrollregion=(0,0,total_width,height))
        c.create_rectangle(left-step/2,top-9,left+(max_fret+.5)*step,top+(strings-1)*spacing+9,
                           fill=self.palette['raised'],outline='')
        for fret in range(max_fret+1):
            x=left+fret*step
            c.create_text(x,14,text=str(fret),font=('Consolas',8),fill=self.palette['muted'])
            c.create_line(x+step/2,top-9,x+step/2,top+(strings-1)*spacing+9,fill=self.palette['hint'],width=2 if fret==0 else 1)
        for i,pitch in enumerate(tuning):
            y=top+i*spacing
            c.create_text(9,y,text=f'{i+1} {note_name(pitch)}',anchor='w',font=('Consolas',8),fill=self.palette['text'])
            c.create_line(left-step/2,y,left+(max_fret+.5)*step,y,fill=self.palette['grid'],width=1 if i<2 else 2)
        for fret in (3,5,7,9,12,15,17,19,21,24,27,29,31,33,36):
            if fret<=max_fret:
                x=left+fret*step; y=top+(strings-1)*spacing/2
                c.create_oval(x-3,y-3,x+3,y+3,fill=self.palette['hint'],outline='')
        self._draw_marker()

    def _draw_marker(self):
        c = self.canvas
        c.delete('selected_fret')
        if self.score is None and self.preview is None:
            return
        raw_tuning,max_fret=(self.score.tuning,self.score.max_fret) if self.score is not None else self.preview
        strings = len(raw_tuning)
        left,step,top,spacing=62,29,25,11
        note=self.note
        if note and note.string is not None and note.fret is not None and 1<=note.string<=strings and 0<=note.fret<=max_fret:
            x=left+note.fret*step; y=top+(note.string-1)*spacing
            c.create_oval(x-7,y-7,x+7,y+7,fill=self.palette['accent'],outline=self.palette['text'],width=1,tags=('selected_fret',))
