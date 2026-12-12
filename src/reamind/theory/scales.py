"""Scale and chord vocabularies.

Two things live here that the rest of the package depends on:

* **Key profiles** - the published pitch-class weightings used to score a
  chroma vector against all 24 keys. Krumhansl-Kessler is the default because
  it is the most stable on short excerpts; Temperley's is offered because it is
  less biased towards the tonic and sometimes wins on loop-based material.
* **Chord templates** - the quality set the detector can name. It is
  deliberately bigger than "triads plus sevenths": sus, add9, 6/9 and power
  chords are exactly what a pop or EDM sketch uses, and a detector that cannot
  name them reports everything as an inversion of something else.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

# -- scales ---------------------------------------------------------------

SCALES: Dict[str, Tuple[int, ...]] = {
    'major': (0, 2, 4, 5, 7, 9, 11),
    'ionian': (0, 2, 4, 5, 7, 9, 11),
    'dorian': (0, 2, 3, 5, 7, 9, 10),
    'phrygian': (0, 1, 3, 5, 7, 8, 10),
    'lydian': (0, 2, 4, 6, 7, 9, 11),
    'mixolydian': (0, 2, 4, 5, 7, 9, 10),
    'minor': (0, 2, 3, 5, 7, 8, 10),
    'aeolian': (0, 2, 3, 5, 7, 8, 10),
    'locrian': (0, 1, 3, 5, 6, 8, 10),
    'harmonic_minor': (0, 2, 3, 5, 7, 8, 11),
    'melodic_minor': (0, 2, 3, 5, 7, 9, 11),
    'major_pentatonic': (0, 2, 4, 7, 9),
    'minor_pentatonic': (0, 3, 5, 7, 10),
    'blues': (0, 3, 5, 6, 7, 10),
    'whole_tone': (0, 2, 4, 6, 8, 10),
    'octatonic': (0, 2, 3, 5, 6, 8, 9, 11),
    # Chinese modes: gong/shang/jue/zhi/yu are the five rotations of the
    # pentatonic scale. Naming the rotation matters for 国风 feedback because
    # the "key" of a 五声 melody is the gong, not the lowest note.
    'gong': (0, 2, 4, 7, 9),
    'shang': (0, 2, 5, 7, 10),
    'jue': (0, 3, 5, 8, 10),
    'zhi': (0, 2, 5, 7, 9),
    'yu': (0, 3, 5, 7, 10),
    'maj_min_b5': (0, 1, 4, 7, 9),
}

PENTATONICS = {'major_pentatonic', 'minor_pentatonic', 'gong', 'shang', 'jue',
               'zhi', 'yu', 'blues'}

MODE_LABELS: Dict[str, str] = {
    'major': 'major', 'ionian': 'major', 'minor': 'minor', 'aeolian': 'minor',
    'dorian': 'dorian', 'phrygian': 'phrygian', 'lydian': 'lydian',
    'mixolydian': 'mixolydian', 'harmonic_minor': 'harmonic minor',
    'melodic_minor': 'melodic minor', 'locrian': 'locrian',
    'major_pentatonic': 'major pentatonic', 'minor_pentatonic': 'minor pentatonic',
    'blues': 'blues', 'gong': 'gong (五声宫)', 'shang': 'shang (五声商)',
    'jue': 'jue (五声角)', 'zhi': 'zhi (五声徵)', 'yu': 'yu (五声羽)',
    'whole_tone': 'whole tone', 'octatonic': 'octatonic',
}

# -- key profiles ---------------------------------------------------------

KRUMHANSL_MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
KRUMHANSL_MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
TEMPERLEY_MAJOR = (5.0, 2.0, 3.5, 2.0, 4.5, 4.0, 2.0, 4.5, 2.0, 3.5, 1.5, 4.0)
TEMPERLEY_MINOR = (5.0, 2.0, 3.5, 4.5, 2.0, 4.0, 2.0, 4.5, 3.5, 2.0, 1.5, 4.0)

KEY_PROFILES: Dict[str, Tuple[Tuple[float, ...], Tuple[float, ...]]] = {
    'krumhansl': (KRUMHANSL_MAJOR, KRUMHANSL_MINOR),
    'temperley': (TEMPERLEY_MAJOR, TEMPERLEY_MINOR),
}


def scale_pcs(tonic: int, mode: str) -> List[int]:
    return sorted({(tonic + step) % 12 for step in SCALES[mode]})


def scale_degree(tonic: int, pc: int, mode: str = 'major') -> int:
    """Diatonic degree (1-7) of ``pc``, or 0 when it is outside the scale."""
    steps = SCALES.get(mode, SCALES['major'])
    interval = (pc - tonic) % 12
    for index, step in enumerate(steps):
        if step == interval:
            return index + 1
    return 0


# -- chords ---------------------------------------------------------------

#: quality -> intervals above the root
CHORD_SHAPES: Dict[str, Tuple[int, ...]] = {
    'maj': (0, 4, 7),
    'min': (0, 3, 7),
    'dim': (0, 3, 6),
    'aug': (0, 4, 8),
    'sus2': (0, 2, 7),
    'sus4': (0, 5, 7),
    '5': (0, 7),
    '6': (0, 4, 7, 9),
    'm6': (0, 3, 7, 9),
    '7': (0, 4, 7, 10),
    'maj7': (0, 4, 7, 11),
    'm7': (0, 3, 7, 10),
    'dim7': (0, 3, 6, 9),
    'm7b5': (0, 3, 6, 10),
    'mMaj7': (0, 3, 7, 11),
    'add9': (0, 4, 7, 2),
    'madd9': (0, 3, 7, 2),
    '9': (0, 4, 7, 10, 2),
    'maj9': (0, 4, 7, 11, 2),
    'm9': (0, 3, 7, 10, 2),
    '69': (0, 4, 7, 9, 2),
    '11': (0, 4, 7, 10, 2, 5),
    '13': (0, 4, 7, 10, 2, 9),
    '7sus4': (0, 5, 7, 10),
    '7b9': (0, 4, 7, 10, 1),
    '7#9': (0, 4, 7, 10, 3),
    '7#11': (0, 4, 7, 10, 6),
    'm11': (0, 3, 7, 10, 2, 5),
    'm13': (0, 3, 7, 10, 2, 9),
    '9sus4': (0, 5, 7, 10, 2),
    'maj7#11': (0, 4, 7, 11, 6),
}

#: How a quality is written after the root letter.
QUALITY_SUFFIX: Dict[str, str] = {
    'maj': '', 'min': 'm', 'dim': 'dim', 'aug': 'aug', 'sus2': 'sus2',
    'sus4': 'sus4', '5': '5', '6': '6', 'm6': 'm6', '7': '7', 'maj7': 'maj7',
    'm7': 'm7', 'dim7': 'dim7', 'm7b5': 'm7b5', 'mMaj7': 'mMaj7',
    'add9': 'add9', 'madd9': 'madd9', '9': '9', 'maj9': 'maj9', 'm9': 'm9',
    '69': '6/9', '11': '11', '13': '13', '7sus4': '7sus4', '7b9': '7b9',
    '7#9': '7#9', '7#11': '7#11', 'm11': 'm11', 'm13': 'm13',
    '9sus4': '9sus4', 'maj7#11': 'maj7#11',
}

#: Roman-numeral suffix for the same qualities.
ROMAN_SUFFIX: Dict[str, str] = {
    'maj': '', 'min': '', 'dim': '°', 'aug': '+', 'sus2': 'sus2', 'sus4': 'sus4',
    '5': '5', '6': '6', 'm6': '6', '7': '7', 'maj7': 'maj7', 'm7': '7',
    'dim7': '°7', 'm7b5': 'ø7', 'mMaj7': 'maj7', 'add9': 'add9', 'madd9': 'add9',
    '9': '9', 'maj9': 'maj9', 'm9': '9', '69': '6/9', '11': '11', '13': '13',
    '7sus4': '7sus4', '7b9': '7b9', '7#9': '7#9', '7#11': '7#11', 'm11': '11',
    'm13': '13', '9sus4': '9sus4', 'maj7#11': 'maj7#11',
}

#: Chords whose third is minor, for roman-casing.
MINOR_THIRD = {'min', 'm6', 'm7', 'm9', 'm11', 'm13', 'mMaj7', 'madd9', 'dim',
               'dim7', 'm7b5'}

#: Chord "families" that are functionally interchangeable when suggesting a
#: substitution, e.g. a m7 and a m9 both sit on the same degree.
FAMILY: Dict[str, str] = {
    'maj': 'maj', '6': 'maj', 'maj7': 'maj', 'maj9': 'maj', 'add9': 'maj',
    '69': 'maj', 'maj7#11': 'maj', '5': 'open', 'sus2': 'sus', 'sus4': 'sus',
    '7sus4': 'sus', '9sus4': 'sus', 'min': 'min', 'm6': 'min', 'm7': 'min',
    'm9': 'min', 'm11': 'min', 'm13': 'min', 'madd9': 'min', 'mMaj7': 'min',
    'dim': 'dim', 'dim7': 'dim', 'm7b5': 'dim', 'aug': 'aug', '7': 'dom',
    '9': 'dom', '11': 'dom', '13': 'dom', '7b9': 'dom', '7#9': 'dom',
    '7#11': 'dom',
}


@dataclass(frozen=True)
class ChordShape:
    root: int
    quality: str
    pcs: Tuple[int, ...]

    @property
    def label(self) -> str:
        from .pitch import pc_name
        return f'{pc_name(self.root)}{QUALITY_SUFFIX.get(self.quality, self.quality)}'

    @property
    def family(self) -> str:
        return FAMILY.get(self.quality, 'maj')


def build_template_matrix(qualities: Sequence[str] = None) -> Tuple[List[ChordShape], List[List[float]]]:
    """All (root, quality) combinations and their 0/1 chroma templates."""
    qualities = qualities or list(CHORD_SHAPES)
    shapes: List[ChordShape] = []
    rows: List[List[float]] = []
    for root in range(12):
        for quality in qualities:
            intervals = CHORD_SHAPES[quality]
            pcs = tuple(sorted({(root + i) % 12 for i in intervals}))
            shapes.append(ChordShape(root, quality, pcs))
            row = [0.0] * 12
            for pc in pcs:
                row[pc] = 1.0
            # Normalise so a 5-note chord does not score higher than a triad
            # purely by covering more pitch classes.
            norm = sum(row) or 1.0
            rows.append([v / norm for v in row])
    return shapes, rows


def chord_pcs(root: int, quality: str) -> List[int]:
    intervals = CHORD_SHAPES.get(quality, CHORD_SHAPES['maj'])
    return sorted({(root + i) % 12 for i in intervals})
