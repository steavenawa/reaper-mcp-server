"""Pitch-class and interval primitives.

Kept deliberately small and allocation-free where it matters: the analysis
engine turns thousands of notes into numpy arrays and only ever falls back to
these helpers at the boundaries.
"""

from __future__ import annotations

from typing import List, Sequence

PC_NAMES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')
PC_NAMES_FLAT = ('C', 'Db', 'D', 'Eb', 'E', 'F', 'Gb', 'G', 'Ab', 'A', 'Bb', 'B')

#: Roman numerals for a major scale degree, and the flat/sharp variants used by
#: borrowed chords. Index 0 is the tonic.
ROMAN = ('I', 'II', 'III', 'IV', 'V', 'VI', 'VII')

INTERVAL_NAMES = {
    0: 'P1', 1: 'm2', 2: 'M2', 3: 'm3', 4: 'M3', 5: 'P4', 6: 'TT',
    7: 'P5', 8: 'm6', 9: 'M6', 10: 'm7', 11: 'M7', 12: 'P8',
}


def pc_name(pc: int, flats: bool = False) -> str:
    return (PC_NAMES_FLAT if flats else PC_NAMES)[pc % 12]


def name_to_pc(name: str) -> int:
    """Parse ``C``, ``F#``, ``Bb``, ``Db`` into a pitch class."""
    text = name.strip()
    if not text:
        raise ValueError('empty pitch name')
    letter = text[0].upper()
    base = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}[letter]
    offset = 0
    for ch in text[1:]:
        if ch in '#♯':
            offset += 1
        elif ch in 'b♭':
            offset -= 1
    return (base + offset) % 12


def interval_name(semitones: int) -> str:
    return INTERVAL_NAMES.get(semitones % 12, f'{semitones}st')


def pc_set(notes: Sequence[int]) -> List[int]:
    """Sorted, unique pitch classes of a note list."""
    return sorted({n % 12 for n in notes})


def transpose_pcs(pcs: Sequence[int], semitones: int) -> List[int]:
    return sorted({(p + semitones) % 12 for p in pcs})


def pc_interval(a: int, b: int) -> int:
    """Ascending interval from ``a`` up to ``b``, in semitones (0-11)."""
    return (b - a) % 12


def is_consonant_interval(semitones: int) -> bool:
    """Perfect consonances, imperfect consonances, then dissonances.

    Used by the voice-leading check: a m2/M2/m7 between adjacent voices in the
    same register is what actually sounds wrong, not every non-chord tone.
    """
    return semitones % 12 in (0, 3, 4, 5, 7, 8, 9)


def circle_of_fifths_distance(a: int, b: int) -> int:
    """Number of fifths between two pitch classes, -6..6."""
    diff = (b - a) % 12
    fifths = (diff * 7) % 12
    return fifths if fifths <= 6 else fifths - 12


def voice_leading_distance(a: Sequence[int], b: Sequence[int]) -> int:
    """Total semitone motion when the nearest voice is paired.

    Greedy nearest matching is used rather than a full assignment problem: for
    the handful of voices in a chord it agrees with the minimal assignment in
    every case that matters, and it never turns an analysis into an O(n!) hot
    spot.
    """
    left = sorted(a)
    right = sorted(b)
    remaining = list(right)
    total = 0
    for pitch in left:
        if not remaining:
            remaining = list(right)
        best_index = min(range(len(remaining)), key=lambda i: abs(remaining[i] - pitch))
        total += abs(remaining.pop(best_index) - pitch)
    return total
