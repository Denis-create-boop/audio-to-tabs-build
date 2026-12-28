"""Bounded real waveform preview; never synthesize a replacement."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from .themes import THEMES, DEFAULT_THEME


@dataclass(frozen=True)
class Waveform:
    peaks: tuple[tuple[float,float], ...]
    duration: float


def load_waveform(path: Path, cancelled=lambda:False, bins: int=600) -> Waveform | None:
    """Display source, not a purported isolated stem. Optional on unsupported codecs."""
    try:
        import soundfile as sf
        import numpy as np
        with sf.SoundFile(str(path)) as audio:
            total, rate = len(audio), audio.samplerate
            if total <= 0 or rate <= 0:
                return None
            n = min(total, bins)
            peaks=[]
            for i in range(n):
                if cancelled(): return None
                size = (i+1)*total//n - i*total//n
                low,high=0.,0.
                while size:
                    if cancelled(): return None
                    block=audio.read(min(size,32768),dtype='float32',always_2d=True)
                    if not len(block): break
                    size-=len(block)
                    low=min(low,float(np.nanmin(block))); high=max(high,float(np.nanmax(block)))
                peaks.append((max(-1.,low), min(1.,high)))
            return Waveform(tuple(peaks),total/rate)
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


class WaveformView(ttk.Frame):
    def __init__(self,parent):
        super().__init__(parent)
        self.palette=THEMES[DEFAULT_THEME]
        self.data=None
        self.message='Волна исходного файла появится после начала обработки.'
        self.canvas=tk.Canvas(self,height=50,bg=self.palette['well'],highlightthickness=0)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda _e:self._draw())

    def set_theme(self,key):
        self.palette=THEMES[key]; self.canvas.configure(bg=self.palette['well']); self._draw()

    def set_waveform(self,data,message=''):
        self.data=data
        self.message=message
        self._draw()

    def _draw(self):
        c=self.canvas; c.delete('all')
        w,h=max(c.winfo_width(),1),max(c.winfo_height(),1)
        if self.data is None:
            c.create_text(12,h/2,text=self.message,anchor='w',fill=self.palette['muted'],font=('Segoe UI',9)); return
        x0,x1=12,max(w-12,13)
        y=h/2
        c.create_line(x0,y,x1,y,fill=self.palette['grid'])
        step=(x1-x0)/len(self.data.peaks)
        for i,(lo,hi) in enumerate(self.data.peaks):
            x=x0+(i+.5)*step
            c.create_line(x,y-hi*(h/2-9),x,y-lo*(h/2-9),fill=self.palette['accent'])
        c.create_text(x0,h-2,text='0:00',anchor='sw',fill=self.palette['muted'],font=('Segoe UI',8))
        mins,seconds=divmod(self.data.duration,60)
        c.create_text(x1,h-2,text=f'{int(mins)}:{int(seconds):02d}',anchor='se',fill=self.palette['muted'],font=('Segoe UI',8))
