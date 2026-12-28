"""Local, heuristic string assignment and GP5 export of recognized note events.

Input tuning is always physical order thickest to thinnest (e.g. E2 A2 ...).
Output string numbering follows Guitar Pro: 1 is the thinnest string.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median
from math import isfinite
import re
from typing import Iterable, TYPE_CHECKING

if TYPE_CHECKING:
    from .recognition import NoteEvent

DEFAULT_TUNINGS = {"guitar": (40, 45, 50, 55, 59, 64), "bass": (28, 33, 38, 43)}
PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_NATURAL = dict(zip("CDEFGAB", (0, 2, 4, 5, 7, 9, 11)))


def note_name(midi: int) -> str:
    return f"{PITCH_NAMES[midi % 12]}{midi // 12 - 1}"


def parse_tuning(text: str | Iterable[int], instrument: str = "guitar") -> tuple[int, ...]:
    """Parse MIDI values or scientific pitch names, low/thick string first."""
    if instrument not in DEFAULT_TUNINGS:
        raise ValueError("Выберите гитару или бас.")
    if isinstance(text, str):
        parts = re.split(r"[,;/\s]+", text.strip()) if text.strip() else []
    else:
        parts = list(text)
    if not parts:
        return DEFAULT_TUNINGS[instrument]
    result = []
    for value in parts:
        value = str(value).strip().replace("♯", "#").replace("♭", "b")
        if re.fullmatch(r"\d{1,3}", value):
            midi = int(value)
        else:
            match = re.fullmatch(r"([A-Ga-g])([#bB]?)(-?\d)", value)
            if not match:
                raise ValueError(f"Неизвестная нота строя: {value}. Пример: E2 A2 D3 G3 B3 E4")
            letter, accidental, octave = match.groups()
            midi = 12 * (int(octave) + 1) + _NATURAL[letter.upper()] + (1 if accidental == "#" else -1 if accidental else 0)
        if not 0 <= midi <= 127:
            raise ValueError(f"Нота строя вне диапазона MIDI: {value}")
        result.append(midi)
    if not (4 <= len(result) <= 7):
        raise ValueError("GP5 поддерживает здесь от 4 до 7 струн; укажите каждую струну от толстой к тонкой.")
    return tuple(result)


@dataclass(frozen=True)
class TabNote:
    start: float
    end: float
    midi: int
    confidence: float
    string: int | None
    fret: int | None
    ambiguous: bool = False
    alternatives: tuple[tuple[int, int], ...] = ()
    reason: str = ""
    detected_end: float | None = None  # original tail before a conservative reattack trim


@dataclass(frozen=True)
class TabChord:
    start: float
    end: float
    notes: tuple[TabNote, ...]


@dataclass(frozen=True)
class TabScore:
    tuning: tuple[int, ...]
    tempo: float
    instrument: str
    chords: tuple[TabChord, ...]
    warnings: tuple[str, ...]
    duration: float
    max_fret: int = 24


def _possibilities(midi: int, tuning: tuple[int, ...], max_fret: int) -> tuple[tuple[int, int], ...]:
    return tuple((len(tuning) - i, midi - pitch) for i, pitch in enumerate(tuning) if 0 <= midi - pitch <= max_fret)


def build_tab(events: Iterable[NoteEvent], tuning: str | Iterable[int], tempo: float = 120,
              max_fret: int = 24, instrument: str = "guitar", chord_window: float = 0.045) -> TabScore:
    tuning = parse_tuning(tuning, instrument)
    if not isfinite(tempo) or not 20 <= float(tempo) <= 320:
        raise ValueError("Темп должен быть от 20 до 320 BPM.")
    if not isinstance(max_fret, int) or not 1 <= max_fret <= 36:
        raise ValueError("Максимальный лад: 1–36.")
    if not 0 <= chord_window <= .25:
        raise ValueError("Недопустимое окно группировки.")
    clean, warnings = [], []
    for event in events:
        start, end, midi, confidence = float(event.start), float(event.end), event.midi, float(event.confidence)
        if not all(map(isfinite, (start, end, confidence))) or start < 0 or end <= start or int(midi) != midi or not 0 <= midi <= 127:
            warnings.append("Некорректное событие распознавания пропущено.")
            continue
        clean.append((start, end, int(midi), max(0., min(1., confidence))))
    clean.sort(key=lambda e: (e[0], e[2], -e[3]))
    groups: list[list[tuple]] = []
    for event in clean:
        if not groups or event[0] - groups[-1][0][0] > chord_window:
            groups.append([])
        groups[-1].append(event)
    chords, active = [], {}  # conventional string -> (chord index, note index, TabNote)
    hand = 2.0
    for group in groups:
        onset = group[0][0]
        # Stronger events get priority if a chord has more notes than strings.
        options = [(_possibilities(e[2], tuning, max_fret), e) for e in group]
        options.sort(key=lambda pair: (len(pair[0]), -pair[1][3], pair[1][2]))
        # Beam search avoids exponential growth for noisy/polyphonic detections.
        # Each state tracks used strings, assigned frets, and cumulative cost.
        beam = [(0., frozenset(), (), ())]
        for possible, event in options:
            nxt = []
            for cost, used, frets, assignments in beam:
                # Leaving a genuine candidate unassigned is intentionally expensive.
                nxt.append((cost + 90 + event[3] * 40, used, frets, assignments + (None,)))
                for string, fret in possible:
                    if string in used:
                        continue
                    # A second detected attack of the same sounding pitch can
                    # restart the same string. Only tolerate a small overlap
                    # (<=80ms) of the estimated ringing tail, and never split an
                    # event or assume a missing attack. Other overlaps remain
                    # conflicts requiring review.
                    previous = active.get(string)
                    if previous is not None:
                        earlier = previous[2]
                        tail = earlier.end-onset
                        if tail > 1e-8 and not (earlier.midi == event[2] and
                                onset-earlier.start > max(chord_window, .045) and tail <= .080):
                            continue
                    nonzero = frets + ((fret,) if fret else ())
                    span = max(nonzero) - min(nonzero) if len(nonzero) > 1 else 0
                    oldspan = max(frets) - min(frets) if len(frets) > 1 else 0
                    stretch = 2 * max(0, span - 4) ** 2 - 2 * max(0, oldspan - 4) ** 2
                    local = (0.6 * fret + .8 * abs(fret - hand) if fret else -.5) + stretch
                    nxt.append((cost + local, used | {string}, nonzero, assignments + ((string, fret),)))
            nxt.sort(key=lambda x: (x[0], tuple((99,99) if a is None else a for a in x[3])))
            beam = nxt[:256]
        _, _, frets, chosen = beam[0]
        notes = []
        for (possible, event), assignment in zip(options, chosen):
            start, end, midi, conf = event
            reason = ""
            if assignment is None:
                reason = "Нота вне диапазона строя" if not possible else "Нет свободной струны для этого созвучия"
                warnings.append(f"{start:.2f} с: {note_name(midi)} — {reason}.")
            string, fret = assignment or (None, None)
            ambiguous = len(possible) > 1 or conf < .5 or assignment is None
            if string is not None and string in active:
                ci, ni, earlier = active[string]
                if earlier.end > onset+1e-8:
                    # Preserve the measured original endpoint for review.
                    # This only shortens an estimated duration to an already
                    # recognized repeat onset; no pitch or onset is invented.
                    prior = chords[ci]
                    prior_notes = list(prior.notes)
                    prior_notes[ni] = replace(earlier, end=onset,
                        detected_end=earlier.detected_end or earlier.end,
                        reason='Хвост укорочен по следующей распознанной атаке — проверить')
                    chords[ci] = replace(prior, notes=tuple(prior_notes),
                                         end=max(n.end for n in prior_notes))
            notes.append(TabNote(start, end, midi, conf, string, fret, ambiguous, possible, reason))
        if frets:
            hand = float(median(frets))
        if frets and len(frets) > 1 and max(frets) - min(frets) > 5:
            warnings.append(f"{onset:.2f} с: широкий захват аккорда; проверьте аппликатуру.")
        notes.sort(key=lambda n:(n.string is None, n.string or 99, n.midi))
        chords.append(TabChord(onset, max(n.end for n in notes), tuple(notes)))
        for note_index, note in enumerate(notes):
            if note.string is not None:
                active[note.string] = (len(chords)-1, note_index, note)
    return TabScore(tuning, float(tempo), instrument, tuple(chords), tuple(warnings), max((e[1] for e in clean), default=0.), max_fret)


def render_tab(score: TabScore, include_note_names: bool = False) -> str:
    """Plain-text fallback including measured onset and original durations."""
    lines = [f"{score.tempo:g} BPM • строй от тонкой к толстой • ? = требует проверки"]
    for begin in range(0, len(score.chords), 12):
        block = score.chords[begin:begin + 12]
        columns = [f"{c.start:.2f}" for c in block]
        labels = ["/".join(note_name(n.midi) for n in chord.notes) for chord in block]
        width = max(6, max(map(len, columns), default=0) + 1,
                    max(map(len, labels), default=0) + 1 if include_note_names else 0)
        lines.append("Время, с  " + "".join(v.center(width) for v in columns))
        if include_note_names:
            lines.append("Ноты      " + "".join(v.center(width) for v in labels))
        for n, pitch in enumerate(reversed(score.tuning), 1):
            cells = []
            for chord in block:
                note = next((v for v in chord.notes if v.string == n), None)
                marker = "-" if note is None else str(note.fret) + ("?" if note.ambiguous else "")
                cells.append(marker.center(width, "-"))
            lines.append(f"{note_name(pitch):>5} {n} |" + "".join(cells) + "|")
        lines.append("")
    lines.extend(score.warnings)
    return "\n".join(lines)


def export_gp5(score: TabScore, path: str | Path, title: str = "Audio to Tabs") -> Path:
    """Export playable detections to a real GP5.10 file; 4/4 and constant BPM.

    Starts and ends are snapped to 1/32 notes. Leading/intermediate rests and
    sustained notes crossing beats/barlines are represented as rests and ties.
    Unassigned notes are not invented: the GUI retains them for manual review.
    """
    import guitarpro as gp
    from guitarpro.models import Song, GuitarString, Measure, MeasureHeader, Beat, Note, Duration, BeatStatus, NoteType, MeasureClef

    destination = Path(path).expanduser()
    if destination.suffix.lower() != '.gp5':
        raise ValueError("Укажите файл с расширением .gp5.")
    if not destination.parent.is_dir():
        raise ValueError("Папка для экспорта не существует.")
    if not 4 <= len(score.tuning) <= 7:
        raise ValueError("GP5 поддерживает от 4 до 7 струн.")
    bpm = int(round(score.tempo))
    units_per_second = bpm * 8 / 60  # 32nd notes, 8 per quarter
    # Collect quantized events by string. Keep distinct attacks even when two
    # very close onsets snap to the same grid point; this slightly moves an
    # attack rather than introducing a note on a different pitch/string.
    strings: dict[int, list[tuple[int, int, TabNote]]] = {}
    for chord in score.chords:
        for note in chord.notes:
            if note.string is None or note.fret is None:
                continue
            if not (1 <= note.string <= len(score.tuning) and 0 <= note.fret <= score.max_fret and score.tuning[-note.string] + note.fret == note.midi):
                raise ValueError("Нота имеет несовместимую струну или лад; исправьте аппликатуру.")
            if not isfinite(note.start) or not isfinite(note.end) or note.start < 0 or note.end <= note.start:
                raise ValueError("Некорректная длительность ноты.")
            start = max(0, round(chord.start * units_per_second))
            end = max(start + 1, round(note.end * units_per_second))
            strings.setdefault(note.string, []).append((start, end, note))
    if not strings:
        raise ValueError("Нет исполнимых нот для экспорта. Проверьте строй и распознавание.")
    quantized = []
    for string, seq in strings.items():
        seq.sort(key=lambda event:(event[0], event[2].start))
        previous_start = -1
        current = []
        for start, end, note in seq:
            start = max(start, previous_start + 1)
            end = max(start + 1, end)
            if current and current[-1][1] > start:
                prev = current[-1]
                current[-1] = (prev[0], start, prev[2])
            current.append((start, end, note))
            previous_start = start
        quantized.extend(current)
    last_unit = max(max(q[1] for q in quantized), round(score.duration * units_per_second))
    measure_count = max(1, (last_unit + 31) // 32)
    song = Song()
    # GP5 uses a legacy code page; keep title safe in the default GP5 encoding.
    song.title = str(title or 'Audio to Tabs').encode('cp1252', 'replace').decode('cp1252')
    song.tempo = bpm
    song.notice = ['Automatic transcription - review notes and fingering.', 'Approximate 4/4 rhythm, constant BPM, 1/32 grid.', f'Unassigned notes omitted: {sum(n.string is None for c in score.chords for n in c.notes)}.']
    track = song.tracks[0]
    track.name = 'Bass' if score.instrument == 'bass' else 'Guitar'
    track.fretCount = score.max_fret
    track.indicateTuning = True
    track.strings = [GuitarString(number=i, value=pitch) for i, pitch in enumerate(reversed(score.tuning), 1)]
    track.channel.instrument = 33 if score.instrument == 'bass' else 24
    song.measureHeaders = [MeasureHeader(number=i+1, start=960+i*3840) for i in range(measure_count)]
    track.measures = [Measure(track=track, header=h, clef=MeasureClef.bass if score.instrument == 'bass' else MeasureClef.treble) for h in song.measureHeaders]
    starts: dict[int, list[tuple[int, int, TabNote]]] = {}
    ends: dict[int, list[tuple[int, int, TabNote]]] = {}
    for q in quantized:
        starts.setdefault(q[0], []).append(q)
        ends.setdefault(q[1], []).append(q)
    boundaries = sorted(set(starts) | set(ends) | set(range(0, measure_count*32+1, 32)))
    active: dict[int, tuple[int, int, TabNote]] = {}
    for i, unit in enumerate(boundaries[:-1]):
        for q in ends.get(unit, []):
            active.pop(q[2].string, None)
        for q in starts.get(unit, []):
            active[q[2].string] = q
        remaining = boundaries[i+1] - unit
        pos = unit
        while remaining:
            # Use conventional binary durations (whole, half, quarter, ...).
            size = max(s for s in (32,16,8,4,2,1) if s <= remaining)
            voice = track.measures[pos // 32].voices[0]
            beat = Beat(voice=voice, duration=Duration(value=32//size), start=960+pos*120,
                        status=BeatStatus.normal if active else BeatStatus.rest)
            for initial, _, tab_note in sorted(active.values(), key=lambda q:q[2].string):
                beat.notes.append(Note(beat=beat, string=tab_note.string, value=tab_note.fret,
                                       type=NoteType.normal if initial == pos else NoteType.tie, velocity=95))
            voice.beats.append(beat)
            pos += size
            remaining -= size
    # Write atomically: a failed GP encoder must never leave a partial user file.
    import os
    import tempfile
    fd, temporary = tempfile.mkstemp(prefix='.audio-to-tabs-', suffix='.gp5', dir=destination.parent)
    os.close(fd)
    try:
        gp.write(song, str(temporary), version=(5,1,0))
        # Ensure serialization can be parsed as GP5 before replacing destination.
        check = gp.parse(str(temporary))
        if check.versionTuple != (5,1,0) or not check.tracks or len(check.tracks[0].strings) != len(score.tuning):
            raise ValueError('Не удалось проверить сохранённый GP5.')
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    return destination
