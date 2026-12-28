"""Synthetic short note sequences only. No song or model material."""
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from audio_to_tabs.tablature import DEFAULT_TUNINGS, build_tab, export_gp5, parse_tuning, render_tab

@dataclass(frozen=True)
class Event:
    start: float
    end: float
    midi: int
    confidence: float = .95

class TablatureTests(unittest.TestCase):
    def test_tuning_defaults_alternate_and_invalid(self):
        self.assertEqual(parse_tuning('', 'guitar'), (40,45,50,55,59,64))
        self.assertEqual(parse_tuning('E1 A1 D2 G2','bass'),(28,33,38,43))
        self.assertEqual(parse_tuning('D2 A2 D3 G3 B3 E4'), (38,45,50,55,59,64))
        self.assertEqual(parse_tuning('Eb2, Bb2, F3, C4'),(39,46,53,60))
        self.assertEqual(parse_tuning('28 33 38 43','bass'),DEFAULT_TUNINGS['bass'])
        for invalid in ('E2 A2 Z3 G3','E2 A2','128 30 40 50'):
            with self.assertRaises(ValueError): parse_tuning(invalid)

    def test_chord_string_conflict_and_midi_consistency(self):
        score = build_tab([Event(0,.3,p) for p in (40,47,52,55,59,64)], DEFAULT_TUNINGS['guitar'])
        notes = score.chords[0].notes
        self.assertEqual(len(notes),6)
        self.assertEqual(len({n.string for n in notes}),6)
        self.assertTrue(all(n.fret is not None and score.tuning[-n.string]+n.fret==n.midi for n in notes))
        self.assertTrue(any(n.ambiguous for n in notes))
        self.assertIn('0',render_tab(score))

    def test_recognized_note_names_with_octave_toggle(self):
        score = build_tab([Event(0, .3, 40), Event(.5, .8, 42), Event(1,1.3,45)], DEFAULT_TUNINGS['guitar'])
        labeled = render_tab(score, include_note_names=True)
        self.assertIn('Ноты', labeled)
        self.assertIn('E2', labeled)
        self.assertIn('F#2', labeled)
        self.assertIn('A2', labeled)
        self.assertNotIn('Ноты', render_tab(score, include_note_names=False))

    def test_overlap_uses_distinct_strings_or_flags(self):
        score = build_tab([Event(0,1.0,40),Event(.5,.8,41)], DEFAULT_TUNINGS['guitar'])
        self.assertEqual(score.chords[0].notes[0].string,6)
        self.assertIsNone(score.chords[1].notes[0].string)
        self.assertTrue(score.warnings)
        self.assertIn('Нет свободной струны',score.warnings[0])

    def test_range_uncertainty_and_empty(self):
        score = build_tab([Event(0,.2,20),Event(.25,.5,40,.35)], DEFAULT_TUNINGS['guitar'], max_fret=12)
        self.assertIsNone(score.chords[0].notes[0].fret)
        self.assertTrue(score.chords[0].notes[0].ambiguous)
        self.assertTrue(score.chords[1].notes[0].ambiguous)
        self.assertIn('вне диапазона',render_tab(score))
        self.assertFalse(build_tab([],DEFAULT_TUNINGS['guitar']).chords)
        with self.assertRaises(ValueError): build_tab([],DEFAULT_TUNINGS['guitar'],tempo=0)

    def test_gp5_roundtrip_rest_chord_tie_barline(self):
        import guitarpro
        from guitarpro.models import BeatStatus, NoteType
        score=build_tab([Event(.5,2.25,40),Event(.5,1.0,52),Event(2.5,2.75,55)], DEFAULT_TUNINGS['guitar'],120)
        with tempfile.TemporaryDirectory() as path:
            target=export_gp5(score,Path(path)/'учебный.gp5')
            song=guitarpro.parse(str(target))
            self.assertEqual(song.versionTuple,(5,1,0));self.assertEqual(song.tempo,120)
            self.assertEqual([s.value for s in song.tracks[0].strings],list(reversed(score.tuning)))
            self.assertEqual(len(song.tracks[0].measures),2)
            beats=[b for m in song.tracks[0].measures for b in m.voices[0].beats]
            self.assertEqual(beats[0].status,BeatStatus.rest); self.assertEqual(beats[0].duration.time,960)
            self.assertEqual({n.realValue for n in beats[1].notes},{40,52})
            self.assertTrue(any(n.type==NoteType.tie for b in song.tracks[0].measures[1].voices[0].beats for n in b.notes))
            attacks=[n.realValue for b in beats for n in b.notes if n.type==NoteType.normal]
            self.assertEqual(sorted(attacks),[40,52,55])
            for m in song.tracks[0].measures:
                self.assertEqual(sum(b.duration.time for b in m.voices[0].beats),3840)

    def test_distinct_bass_attacks_with_slight_tail_overlap_survive_gp5(self):
        import guitarpro
        from guitarpro.models import NoteType
        # Observed attacks every eighth note. The model's estimated 60ms ringing
        # overlap is trimmed only at the independently detected next onset.
        raw=[Event(i*.25,i*.25+.31,28) for i in range(8)]
        score=build_tab(raw,DEFAULT_TUNINGS['bass'],120,instrument='bass')
        notes=[n for c in score.chords for n in c.notes]
        self.assertEqual([(n.start,n.midi) for n in notes],[(n.start,n.midi) for n in raw])
        self.assertEqual([n.string for n in notes],[4]*8)
        self.assertEqual([n.detected_end for n in notes[:-1]],[n.end for n in raw[:-1]])
        self.assertEqual([n.end for n in notes[:-1]],[n.start for n in raw[1:]])
        self.assertIn('проверить',notes[0].reason)
        with tempfile.TemporaryDirectory() as path:
            def attacks(s,target):
                song=guitarpro.parse(str(export_gp5(s,Path(path)/target)))
                return [(b.start,n.realValue) for m in song.tracks[0].measures for b in m.voices[0].beats for n in b.notes if n.type==NoteType.normal]
            self.assertEqual(attacks(score,'repeat.gp5'),[(960+480*i,28) for i in range(8)])
            held=build_tab([Event(0,2,28)],DEFAULT_TUNINGS['bass'],120,instrument='bass')
            self.assertEqual(attacks(held,'held.gp5'),[(960,28)])
        long_overlap=build_tab([Event(0,.7,28),Event(.25,.5,28)],DEFAULT_TUNINGS['bass'],120,instrument='bass')
        self.assertIsNone(long_overlap.chords[1].notes[0].string)
        self.assertEqual(long_overlap.chords[0].notes[0].end,.7)

    def test_bass_gp5_tempo_and_validation(self):
        import guitarpro
        score=build_tab([Event(0,.3,28),Event(.4,.8,33)], 'E1 A1 D2 G2', 96, instrument='bass')
        with tempfile.TemporaryDirectory() as path:
            target=export_gp5(score,Path(path)/'bass.gp5')
            song=guitarpro.parse(str(target))
            self.assertEqual(song.tempo,96); self.assertEqual(len(song.tracks[0].strings),4)
            self.assertEqual(song.tracks[0].channel.instrument,33)
            with self.assertRaises(ValueError): export_gp5(score,Path(path)/'bass.txt')
            with self.assertRaises(ValueError): export_gp5(score,Path(path)/'absent'/'bass.gp5')
            with self.assertRaises(ValueError): export_gp5(build_tab([],DEFAULT_TUNINGS['guitar']),Path(path)/'empty.gp5')

if __name__ == '__main__': unittest.main()
