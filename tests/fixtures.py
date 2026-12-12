"""Synthetic projects with known, deliberate musical properties.

Every test that asserts "the analysis found X" needs material where X is
unambiguous. These builders are the source of truth for that: each one documents
the defect it plants, so a failing test says which assumption broke.
"""

from __future__ import annotations

from typing import Iterable, List, Optional, Sequence

from reamind.core.model import Note, Part, Project, TempoMap, Track

MAJOR_TRIADS = {'maj': (0, 4, 7), 'min': (0, 3, 7), 'dom7': (0, 4, 7, 10),
                'maj7': (0, 4, 7, 11), 'sus4': (0, 5, 7), '5': (0, 7)}

C_MAJOR_SCALE = (0, 2, 4, 5, 7, 9, 11)


def _track(index: int, name: str, instrument: str = 'Synth') -> Track:
    return Track(index=index, name=name, instrument=instrument)


def chord_notes(root: int, quality: str, start: float, duration: float,
                octave: int = 4, velocity: int = 88) -> List[Note]:
    intervals = MAJOR_TRIADS.get(quality, MAJOR_TRIADS['maj'])
    base = 12 * (octave + 1) + root
    return [Note(start, duration, base + interval, velocity) for interval in intervals]


def project(name: str, tempo: float = 120.0, beats_per_bar: int = 4,
            tracks: Optional[Sequence[Track]] = None) -> Project:
    return Project(name=name, tempo_map=TempoMap([(0.0, tempo)]),
                   time_signature=(beats_per_bar, 4),
                   tracks=list(tracks or []))


def progression_project(name: str = 'progression', tempo: float = 120.0,
                        chords: Sequence[tuple] = ((0, 'maj'), (5, 'maj'),
                                                   (7, 'maj'), (0, 'maj')),
                        bars_each: int = 2, melody: bool = True) -> Project:
    """A clean functional progression with an optional diatonic melody."""
    pad = _track(0, 'Pad')
    notes: List[Note] = []
    beat = 0.0
    for root, quality in chords:
        notes.extend(chord_notes(root, quality, beat, bars_each * 4, octave=3))
        beat += bars_each * 4
    pad.parts = [Part(name='pad', kind='midi', start_beat=0.0,
                      length_beats=beat, notes=notes)]

    tracks = [pad]
    if melody:
        lead = _track(1, 'Lead')
        melody_notes = []
        # A stepwise line inside C major: anything chromatic here would make the
        # key detector's job ambiguous, which is not what this fixture tests.
        pattern = [0, 2, 4, 7, 4, 2, 0, 7]
        for index in range(int(beat)):
            pitch = 72 + pattern[index % len(pattern)]
            melody_notes.append(Note(index, 0.9, pitch, 96))
        lead.parts = [Part(name='lead', kind='midi', start_beat=0.0,
                           length_beats=beat, notes=melody_notes)]
        tracks.append(lead)
    return project(name, tempo, tracks=tracks)


def static_harmony_project(bars: int = 24, tempo: float = 120.0) -> Project:
    """One C major chord for 24 bars - plants HARM.STATIC."""
    pad = _track(0, 'Pad')
    pad.parts = [Part(name='pad', kind='midi', start_beat=0.0,
                      length_beats=bars * 4,
                      notes=chord_notes(0, 'maj', 0, bars * 4, octave=3))]
    keys = _track(1, 'Keys')
    keys.parts = [Part(name='keys', kind='midi', start_beat=0.0,
                       length_beats=bars * 4,
                       notes=chord_notes(0, 'maj', 0, bars * 4, octave=4))]
    return project('static', tempo, tracks=[pad, keys])


def unresolved_project(bars: int = 16, tempo: float = 120.0) -> Project:
    """C - F - G - F, ending on F: plants HARM.WEAK_CLOSURE."""
    chords = ((0, 'maj'), (5, 'maj'), (7, 'maj'), (5, 'maj'))
    return progression_project('unresolved', tempo, chords=chords,
                               bars_each=max(1, bars // 4), melody=True)


def collision_project(tempo: float = 120.0) -> Project:
    """Two sustained parts an octave apart in intent, a third apart in fact.

    Plants MIX.REGISTER_COLLISION: Pad 60-72, Lead 67-79, fully overlapping in
    time and sharing seven semitones.
    """
    pad = _track(0, 'Pad')
    pad.parts = [Part(name='pad', kind='midi', start_beat=0.0, length_beats=32,
                      notes=[Note(b, 8, p, 80) for b in range(0, 32, 8)
                             for p in (60, 64, 67, 72)])]
    lead = _track(1, 'Lead')
    lead.parts = [Part(name='lead', kind='midi', start_beat=0.0, length_beats=32,
                       notes=[Note(b, 1.5, 67 + (index % 3) * 3, 100)
                              for index, b in enumerate(range(0, 32, 2))])]
    bass = _track(2, 'Bass', instrument='Bass')
    bass.parts = [Part(name='bass', kind='midi', start_beat=0.0, length_beats=32,
                       notes=[Note(b, 3.5, 36, 90) for b in range(0, 32, 4)])]
    return project('collision', tempo, tracks=[pad, lead, bass])


def pentatonic_project(bars: int = 16, tempo: float = 90.0) -> Project:
    """A 五声 melody (C D E G A) over a C drone - should read as gong pentatonic."""
    pad = _track(0, 'Pad')
    pad.parts = [Part(name='pad', kind='midi', start_beat=0.0, length_beats=bars * 4,
                      notes=[Note(0, bars * 4, 48, 70), Note(0, bars * 4, 55, 70)])]
    lead = _track(1, 'Lead')
    pattern = (0, 2, 4, 7, 9, 7, 4, 2)
    notes = []
    for index in range(bars * 4):
        pitch = 72 + pattern[index % len(pattern)]
        notes.append(Note(index, 0.9, pitch, 96))
    lead.parts = [Part(name='lead', kind='midi', start_beat=0.0,
                       length_beats=bars * 4, notes=notes)]
    return project('pentatonic', tempo, tracks=[pad, lead])


def swung_project(bars: int = 8, tempo: float = 120.0, ratio: float = 2 / 3) -> Project:
    """Straight eighths with the off-beat delayed to a triplet swing position."""
    lead = _track(0, 'Lead')
    notes = []
    for bar in range(bars):
        for beat in range(4):
            notes.append(Note(bar * 4 + beat, 0.45, 72, 100))
            notes.append(Note(bar * 4 + beat + ratio, 0.3, 76, 90))
    lead.parts = [Part(name='lead', kind='midi', start_beat=0.0,
                       length_beats=bars * 4, notes=notes)]
    return project('swung', tempo, tracks=[lead])


def holey_project(bars: int = 16, tempo: float = 120.0) -> Project:
    """A part that stops for four bars in the middle - plants ARR.HOLE."""
    lead = _track(0, 'Lead')
    notes = [Note(bar * 4, 3.5, 60, 90) for bar in range(bars)
             if not 6 <= bar < 10]
    lead.parts = [Part(name='lead', kind='midi', start_beat=0.0,
                       length_beats=bars * 4, notes=notes)]
    return project('holey', tempo, tracks=[lead])
