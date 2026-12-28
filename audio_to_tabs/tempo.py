"""Conservative tempo estimate from detected note onsets.

This is a rhythmic-grid heuristic, not a reconstruction of a recording's
original tempo map. It returns an explicit low-confidence default when sparse.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from statistics import median
from typing import Iterable, Protocol


class TimedEvent(Protocol):
    start: float


@dataclass(frozen=True)
class TempoEstimate:
    bpm: float
    confidence: float
    reason: str


def estimate_tempo(events: Iterable[TimedEvent]) -> TempoEstimate:
    starts = sorted(
        float(event.start) for event in events
        if math.isfinite(float(event.start)) and float(event.start) >= 0
    )
    onsets: list[float] = []
    for time in starts:
        if not onsets or time - onsets[-1] > 0.045:
            onsets.append(time)
    intervals = [b - a for a, b in zip(onsets, onsets[1:]) if 0.09 <= b - a <= 2.0]
    if len(intervals) < 3:
        return TempoEstimate(120.0, 0.0, "Мало нот для оценки темпа; выбран 120 BPM. Уточните вручную.")
    typical = median(intervals)
    # Match the detected intervals to a sixteenth-note grid and prefer a
    # plausible pulse near the typical note separation. This does not resolve
    # every half/double-tempo ambiguity.
    candidates: list[tuple[float, int, float]] = []
    for bpm in range(45, 221):
        beat = 60.0 / bpm
        deviations = [abs(dt - max(1, round(dt / (beat / 4))) * (beat / 4)) for dt in intervals]
        residual = sum(min(error, 0.10) for error in deviations) / len(deviations)
        ratio = typical / beat
        # A quarter-note pulse is preferred to an equally valid half/double
        # subdivision, but short intervals may be eighth notes.
        preference = 0.014 * abs(math.log2(max(ratio, 1e-6)))
        extreme = 0.00005 * abs(bpm - 120)
        candidates.append((residual + preference + extreme, bpm, residual))
    candidates.sort()
    _, bpm, residual = candidates[0]
    aligned = sum(
        abs(dt - max(1, round(dt / (15.0 / bpm))) * (15.0 / bpm)) <= 0.035
        for dt in intervals
    ) / len(intervals)
    # Deliberately cap the score: subdivisions can mimic another pulse and
    # syncopation or tempo changes can make the estimate misleading.
    confidence = round(min(0.85, aligned * max(0.0, 1 - residual / 0.08)), 2)
    if confidence < 0.38:
        return TempoEstimate(120.0, confidence, "Ритмическая сетка неустойчива; выбран 120 BPM. Уточните вручную.")
    return TempoEstimate(float(bpm), confidence, "Оценка по интервалам нот; проверьте темп и ритм вручную.")
