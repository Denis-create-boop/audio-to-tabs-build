"""Local 4/4 click metronome; no song playback or network."""
from __future__ import annotations

import math
from threading import Thread
from time import monotonic


def effective_bpm(text, score_bpm=None):
    value=str(text).strip().lower()
    if value in ('','auto','авто'):
        return float(score_bpm if score_bpm is not None else 120)
    try:
        bpm=float(value.replace(',','.'))
    except ValueError as exc:
        raise ValueError('Укажите BPM от 20 до 320 или Авто.') from exc
    if not math.isfinite(bpm) or not 20<=bpm<=320:
        raise ValueError('Укажите BPM от 20 до 320 или Авто.')
    return bpm


def local_click(accent):
    """Non-blocking short Windows system tone; other OS/no audio safely silent."""
    try:
        import winsound
    except ImportError:
        return
    def play():
        try:
            winsound.Beep(1450 if accent else 880,35 if accent else 25)
        except (RuntimeError,OSError):
            pass
    Thread(target=play,daemon=True,name='metronome-click').start()


class Metronome:
    """One scheduled timer; uses monotonic deadlines to avoid accumulated lag."""
    def __init__(self,scheduler,on_beat,bpm,click=local_click,clock=monotonic):
        self.scheduler=scheduler
        self.on_beat=on_beat
        self.bpm=bpm
        self.click=click
        self.clock=clock
        self.running=False
        self.job=None
        self.beat=0
        self.deadline=0
        self.current_bpm=120.

    def start(self):
        if self.running: return
        self.current_bpm=self.bpm()
        self.running=True
        self.beat=0
        self.deadline=self.clock()
        self._tick()

    def stop(self):
        self.running=False
        if self.job is not None:
            self.scheduler.after_cancel(self.job)
            self.job=None
        self.beat=0
        self.on_beat(0,self.current_bpm)

    def _tick(self):
        self.job=None
        if not self.running: return
        self.beat=self.beat%4+1
        try:
            self.current_bpm=self.bpm()
        except ValueError:
            # Partial input while typing is not a permanent tempo change.
            pass
        self.click(self.beat==1)
        self.on_beat(self.beat,self.current_bpm)
        interval=60/self.current_bpm
        now=self.clock()
        # If delayed by sleep/OS scheduling, do not emit a burst of catch-up clicks.
        self.deadline=max(self.deadline+interval,now+interval/2)
        self.job=self.scheduler.after(max(1,round((self.deadline-now)*1000)),self._tick)
