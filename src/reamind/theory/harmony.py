"""Harmonic function: roman numerals, cadences, borrowed chords, voice leading.

A chord label ("Fmaj7") is a spelling; what a composer reacts to is function
("IVmaj7, predominant, moving to V"). This module produces the functional
reading that the critic and the LLM layer reason over, and it deliberately
reports *why* each label was chosen so a suggestion can cite it.

Roman numerals are derived by semitone offset from the tonic rather than by
"find the note in the scale", because that is how borrowed chords are named:
bVI in a major key is a semitone offset of 8, and it stays bVI whether or not
the scale happens to contain it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .chords import Chord
from .keys import KeyEstimate, in_scale
from .pitch import pc_name
from .scales import MINOR_THIRD, ROMAN_SUFFIX, SCALES, scale_pcs

#: Semitone offset above the tonic -> roman numeral, by mode.
ROMAN_MAJOR = {
    0: 'I', 1: 'bII', 2: 'II', 3: 'bIII', 4: 'III', 5: 'IV', 6: '#IV',
    7: 'V', 8: 'bVI', 9: 'VI', 10: 'bVII', 11: 'VII',
}
ROMAN_MINOR = {
    0: 'I', 1: 'bII', 2: 'II', 3: 'III', 4: '#III', 5: 'IV', 6: '#IV',
    7: 'V', 8: 'VI', 9: '#VI', 10: 'VII', 11: '#VII',
}

#: degree number -> function, per mode. Anything not listed is chromatic.
FUNCTIONS_MAJOR = {1: 'tonic', 3: 'tonic', 6: 'tonic',
                   2: 'predominant', 4: 'predominant',
                   5: 'dominant', 7: 'dominant'}
FUNCTIONS_MINOR = {1: 'tonic', 3: 'tonic', 6: 'tonic',
                   2: 'predominant', 4: 'predominant',
                   5: 'dominant', 7: 'dominant'}

CADENCE_NAMES = {
    ('V', 'I'): 'authentic cadence (V-I)',
    ('V', 'i'): 'authentic cadence (V-i)',
    ('IV', 'I'): 'plagal cadence (IV-I)',
    ('iv', 'i'): 'plagal cadence (iv-i)',
    ('V', 'vi'): 'deceptive cadence (V-vi)',
    ('V', 'VI'): 'deceptive cadence (V-VI)',
    ('ii', 'V'): 'predominant to dominant (ii-V)',
    ('V', 'V'): 'half cadence',
}


@dataclass
class HarmonicReading:
    """One chord, read functionally inside a key."""

    chord: Chord
    roman: str
    degree: int                    # 1-7, or 0 when chromatic
    function: str                  # tonic | predominant | dominant | chromatic
    secondary_dominant: bool = False
    borrowed: bool = False
    diatonic: bool = True
    note: str = ''

    @property
    def start(self) -> float:
        return self.chord.start

    @property
    def duration(self) -> float:
        return self.chord.duration

    def to_dict(self) -> dict:
        return {
            'start': round(self.chord.start, 3),
            'duration': round(self.chord.duration, 3),
            'chord': self.chord.label,
            'roman': self.roman,
            'degree': self.degree,
            'function': self.function,
            'diatonic': self.diatonic,
            'borrowed': self.borrowed,
            'secondary_dominant': self.secondary_dominant,
            'note': self.note,
        }


def _degree_of(tonic: int, root: int, mode: str) -> int:
    steps = SCALES.get(mode, SCALES['major'])
    interval = (root - tonic) % 12
    for index, step in enumerate(steps):
        if step == interval:
            return index + 1
    return 0


def _roman_symbol(chord: Chord, tonic: int, mode: str) -> Tuple[str, int]:
    interval = (chord.root - tonic) % 12
    table = ROMAN_MINOR if mode in ('minor', 'aeolian', 'harmonic_minor',
                                    'melodic_minor') else ROMAN_MAJOR
    base = table.get(interval, '?')
    degree = _degree_of(tonic, chord.root, mode)

    symbol = base
    if chord.quality in ('dim', 'dim7'):
        symbol = symbol.lower() + '°'
    elif chord.quality == 'm7b5':
        symbol = symbol.lower() + 'ø'
    elif chord.quality in MINOR_THIRD:
        symbol = symbol.lower()
    elif chord.quality == 'aug':
        symbol = symbol + '+'
    suffix = ROMAN_SUFFIX.get(chord.quality, '')
    if chord.quality in ('dim', 'dim7'):
        suffix = suffix.replace('°', '')
    return symbol + suffix, degree


def secondary_dominant_target(chord: Chord, tonic: int, mode: str) -> Optional[int]:
    """If the chord is V/x, return the degree x it tonicises.

    A dominant seventh (or a major triad) whose root sits a fifth above a
    diatonic degree is the classic V/V, V/ii, ... A dominant seventh that does
    *not* resolve that way is just a chromatic chord, so the interval alone is
    not sufficient - the caller checks resolution.
    """
    if chord.family not in ('dom', 'maj'):
        return None
    target_pc = (chord.root + 5) % 12
    degree = _degree_of(tonic, target_pc, mode)
    if degree == 0 or degree == 1:
        return None
    return degree


def read_chord(chord: Chord, key: KeyEstimate) -> HarmonicReading:
    symbol, degree = _roman_symbol(chord, key.tonic, key.mode)
    # Modal keys (dorian, mixolydian, 五声 ...) are read against the major/minor
    # function tables: their degrees still behave as tonic/predominant/dominant,
    # and inventing a separate table per mode would only add error surface.
    mode = 'minor' if key.mode in ('minor', 'aeolian', 'harmonic_minor',
                                   'melodic_minor') else 'major'
    table = FUNCTIONS_MINOR if mode == 'minor' else FUNCTIONS_MAJOR
    function = table.get(degree, 'chromatic')

    diatonic = all(in_scale(pc, key.tonic, key.mode) for pc in chord.pcs)
    borrowed = False
    note = ''
    if not diatonic:
        # A chord outside the key that does belong to the parallel mode is
        # mode mixture (bVI, bVII, iv ...), which is a colour choice rather
        # than a mistake - the distinction matters a lot for feedback tone.
        parallel = 'minor' if mode == 'major' else 'major'
        if all(in_scale(pc, key.tonic, parallel) for pc in chord.pcs):
            borrowed = True
            function = 'chromatic'
            note = f'borrowed from parallel {parallel}'
        else:
            note = 'outside the key'

    target = secondary_dominant_target(chord, key.tonic, key.mode)
    secondary = False
    if target and not diatonic:
        roman_target = (ROMAN_MAJOR if mode == 'major' else ROMAN_MINOR).get(
            (scale_pcs(key.tonic, key.mode)[target - 1] - key.tonic) % 12, '?')
        symbol = f'V/{roman_target}'
        function = 'dominant'
        secondary = True
        note = f'secondary dominant of degree {target}'

    return HarmonicReading(chord=chord, roman=symbol, degree=degree,
                           function=function, secondary_dominant=secondary,
                           borrowed=borrowed, diatonic=diatonic, note=note)


def analyse_progression(chords: Sequence[Chord], key: KeyEstimate,
                        section_ends: Optional[Sequence[float]] = None
                        ) -> List[HarmonicReading]:
    readings = [read_chord(chord, key) for chord in chords]
    _mark_cadences(readings, section_ends)
    return readings


def _mark_cadences(readings: List[HarmonicReading],
                   section_ends: Optional[Sequence[float]]) -> None:
    for index in range(len(readings) - 1):
        current = readings[index]
        following = readings[index + 1]
        pair = (current.roman, following.roman)
        name = CADENCE_NAMES.get(pair)
        if name is None:
            continue
        at_end = False
        if section_ends:
            at_end = any(abs(following.start - end) < 1.0 for end in section_ends)
        if not at_end:
            # An authentic cadence is still worth reporting mid-phrase, but the
            # label says so, because "V-I in the middle" is often a tonicisation
            # rather than the end of a phrase.
            name = name + ', mid-phrase'
        current.note = (current.note + '; ' if current.note else '') + name


@dataclass
class VoiceLeadingIssue:
    kind: str                 # parallel_fifth | parallel_octave | crossing | overlap
    from_beat: float
    to_beat: float
    detail: str
    severity: str = 'minor'

    def to_dict(self) -> dict:
        return {
            'kind': self.kind,
            'from_beat': round(self.from_beat, 3),
            'to_beat': round(self.to_beat, 3),
            'detail': self.detail,
            'severity': self.severity,
        }


def voice_leading_issues(chords: Sequence[Chord], notes: Sequence,
                         max_issues: int = 20) -> List[VoiceLeadingIssue]:
    """Parallel perfect intervals between adjacent chord voicings.

    Only consecutive chord pairs are compared, and only voices that actually
    sound in both, because that is the case a listener hears: two voices moving
    in the same direction keeping a fifth or an octave.

    Notes are bucketed into chord segments in one pass. Filtering the whole note
    list per chord is O(chords x notes), which took 12 s on a 2000-bar piano
    transcription - the bucket is the same answer in O(notes).
    """
    if len(chords) < 2 or not notes:
        return []

    boundaries = [chord.start for chord in chords]
    import bisect

    segments: List[List[int]] = [[] for _ in chords]
    for note in notes:
        index = bisect.bisect_right(boundaries, note.start) - 1
        if index < 0:
            continue
        if note.start < chords[index].end:
            segments[index].append(note.pitch)

    issues: List[VoiceLeadingIssue] = []
    for index in range(len(chords) - 1):
        first = sorted(segments[index])
        second = sorted(segments[index + 1])
        if len(first) < 2 or len(second) < 2:
            continue
        low_first, high_first = first[0], first[-1]
        low_second, high_second = second[0], second[-1]
        motion_low = low_second - low_first
        motion_high = high_second - high_first
        if motion_low == 0 or motion_high == 0:
            continue
        same_direction = (motion_low > 0) == (motion_high > 0)
        if not same_direction:
            continue
        interval_before = (high_first - low_first) % 12
        interval_after = (high_second - low_second) % 12
        if interval_before == 7 and interval_after == 7:
            issues.append(VoiceLeadingIssue(
                'parallel_fifth', chords[index].start, chords[index + 1].start,
                f'{pc_name(low_first)}-{pc_name(high_first)} -> '
                f'{pc_name(low_second)}-{pc_name(high_second)} move in parallel fifths'))
        elif interval_before == 0 and interval_after == 0 and low_first != high_first:
            issues.append(VoiceLeadingIssue(
                'parallel_octave', chords[index].start, chords[index + 1].start,
                f'outer voices move in parallel octaves on {pc_name(low_second)}'))
        if len(issues) >= max_issues:
            break
    return issues


@dataclass
class HarmonyReport:
    key: KeyEstimate
    readings: List[HarmonicReading] = field(default_factory=list)
    cadences: List[str] = field(default_factory=list)
    borrowed: List[str] = field(default_factory=list)
    secondary: List[str] = field(default_factory=list)
    harmonic_rhythm: float = 0.0        # chord changes per bar
    chromatic_ratio: float = 0.0
    voice_leading: List[VoiceLeadingIssue] = field(default_factory=list)
    progression: List[str] = field(default_factory=list)
    function_profile: Dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            'key': self.key.to_dict(),
            'progression': self.progression,
            'harmonic_rhythm_chords_per_bar': round(self.harmonic_rhythm, 3),
            'chromatic_ratio': round(self.chromatic_ratio, 3),
            'function_profile': {k: round(v, 3) for k, v in self.function_profile.items()},
            'cadences': self.cadences,
            'borrowed_chords': self.borrowed,
            'secondary_dominants': self.secondary,
            'voice_leading': [issue.to_dict() for issue in self.voice_leading],
            'chords': [reading.to_dict() for reading in self.readings],
        }


def analyse_harmony(chords: Sequence[Chord], key: KeyEstimate,
                    notes: Sequence = (), beats_per_bar: int = 4) -> HarmonyReport:
    readings = analyse_progression(chords, key)
    report = HarmonyReport(key=key, readings=readings)

    total = sum(chord.duration for chord in chords) or 1.0
    bars = 0.0
    if chords:
        bars = (chords[-1].end - chords[0].start) / beats_per_bar
    report.harmonic_rhythm = len(chords) / bars if bars > 0 else 0.0

    profile: Dict[str, float] = {}
    for reading in readings:
        profile[reading.function] = profile.get(reading.function, 0.0) + reading.duration
    report.function_profile = {name: value / total for name, value in profile.items()}

    report.chromatic_ratio = sum(
        reading.duration for reading in readings if not reading.diatonic) / total
    report.cadences = [reading.note for reading in readings
                       if 'cadence' in reading.note or 'ii-V' in reading.note]
    report.borrowed = [reading.chord.label for reading in readings if reading.borrowed]
    report.secondary = [reading.roman for reading in readings
                        if reading.secondary_dominant]

    progression: List[str] = []
    for reading in readings:
        if not progression or progression[-1] != reading.roman:
            progression.append(reading.roman)
    report.progression = progression

    if notes:
        report.voice_leading = voice_leading_issues(chords, notes)
    return report
