"""Theory: keys, chords, roman numerals, cadences, rhythm."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as F  # noqa: E402

from reamind.core.model import Note  # noqa: E402
from reamind.theory.chords import ChordDetector, progression  # noqa: E402
from reamind.theory.harmony import analyse_harmony  # noqa: E402
from reamind.theory.keys import chroma_from_notes, detect_key  # noqa: E402
from reamind.theory.rhythm import (analyse_rhythm, detect_backbeat,  # noqa: E402
                                   detect_four_on_floor)


def _notes(project):
    return project.notes


def test_key_of_major_progression() -> None:
    project = F.progression_project()
    key = detect_key(chroma_from_notes(_notes(project)))
    assert key.label == 'C major'
    assert key.confidence > 0.5


def test_key_of_minor_progression() -> None:
    project = F.progression_project(
        chords=((9, 'min'), (5, 'maj'), (7, 'maj'), (9, 'min')), melody=False)
    key = detect_key(chroma_from_notes(_notes(project)))
    assert key.label == 'A minor'


def test_pentatonic_key() -> None:
    project = F.pentatonic_project()
    key = detect_key(chroma_from_notes(_notes(project)))
    assert 'pentatonic' in key.mode
    assert key.pentatonic_fit > 0.9


def test_chords_of_a_progression() -> None:
    project = F.progression_project(chords=((0, 'maj'), (5, 'maj'),
                                            (7, 'maj'), (0, 'maj')),
                                    bars_each=4, melody=False)
    notes = _notes(project)
    key = detect_key(chroma_from_notes(notes))
    chords = ChordDetector().detect(notes, key=key)
    assert progression(chords)[:4] == ['C', 'F', 'G', 'C']


def test_seventh_chords_are_named() -> None:
    notes = []
    for index, (root, quality) in enumerate(((2, 'min'), (7, 'dom7'), (0, 'maj7'))):
        intervals = {'min': (0, 3, 7, 10), 'dom7': (0, 4, 7, 10),
                     'maj7': (0, 4, 7, 11)}[quality]
        notes.extend(Note(index * 4, 4, 48 + root + interval, 90)
                     for interval in intervals)
    chords = ChordDetector().detect(notes)
    labels = [chord.label for chord in chords]
    assert 'Dm7' in labels and 'G7' in labels and 'Cmaj7' in labels


def test_roman_numerals_and_cadence() -> None:
    project = F.progression_project(chords=((0, 'maj'), (5, 'maj'),
                                            (7, 'maj'), (0, 'maj')),
                                    bars_each=4, melody=False)
    notes = _notes(project)
    key = detect_key(chroma_from_notes(notes))
    chords = ChordDetector().detect(notes, key=key)
    report = analyse_harmony(chords, key, notes)
    romans = [reading.roman for reading in report.readings]
    assert romans[0] == 'I'
    assert 'V' in romans and 'IV' in romans
    assert report.cadences, 'V-I at the end should register as a cadence'


def test_borrowed_chord_flagged() -> None:
    project = F.progression_project(chords=((0, 'maj'), (8, 'maj'),
                                            (7, 'maj'), (0, 'maj')),
                                    bars_each=4, melody=False)
    notes = _notes(project)
    key = detect_key(chroma_from_notes(notes))
    chords = ChordDetector().detect(notes, key=key)
    report = analyse_harmony(chords, key, notes)
    assert any(reading.borrowed for reading in report.readings)


def test_swing_ratio_of_swung_material() -> None:
    project = F.swung_project(ratio=2 / 3)
    stats = analyse_rhythm(_notes(project))
    assert 0.6 < stats.swing_ratio < 0.7
    assert stats.swing_confidence > 0.3


def test_straight_material_is_not_swung() -> None:
    project = F.progression_project(melody=True)
    stats = analyse_rhythm(_notes(project))
    assert abs(stats.swing_ratio - 0.5) < 0.08


def test_four_on_floor_and_backbeat() -> None:
    kick = [Note(index, 0.2, 36, 100) for index in range(16)]
    snare = [Note(index + 1, 0.2, 38, 100) for index in range(0, 16, 2)]
    assert detect_four_on_floor(kick) == 1.0
    assert detect_backbeat(snare) == 1.0


def test_quantize_error_detects_loose_timing() -> None:
    loose = [Note(index + 0.12, 0.2, 60, 90) for index in range(8)]
    tight = [Note(float(index), 0.2, 60, 90) for index in range(8)]
    assert analyse_rhythm(loose).quantize_error > 0.05
    assert analyse_rhythm(tight).quantize_error < 1e-9
