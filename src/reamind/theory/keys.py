"""Key detection: global, local, and pentatonic-aware.

The classic Krumhansl-Schmuckler method correlates a duration-weighted pitch
class histogram against 24 rotated key profiles. It is used here for two extra
reasons beyond accuracy:

* it is **fully explainable** (the correlation, the runner-up and the profile
  used are all reported), which is what the LLM feedback layer needs to justify
  a suggestion;
* it is **fast** - 24 dot products of 12 numbers - so re-running it after every
  edit in the verify loop costs nothing.

The pentatonic branch exists because a 五声 melody has no 4th or 7th, which makes
the major/minor correlation weak and often wrong (it tends to name the relative
minor). Detecting the scale first and then naming the rotation gives a much
more useful answer for 国风 material.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .pitch import pc_name
from .scales import KEY_PROFILES, PENTATONICS, SCALES, scale_pcs

MODE_ORDER = ('major', 'minor')


@dataclass
class KeyEstimate:
    tonic: int
    mode: str
    confidence: float               # 0..1, share of the best-vs-rest margin
    correlation: float              # raw profile correlation
    profile: str = 'krumhansl'
    pentatonic_fit: float = 0.0
    alternatives: List[Tuple[str, float]] = field(default_factory=list)
    #: beats this estimate covers, for local key segments
    start_beat: float = 0.0
    end_beat: float = 0.0
    #: 'reaper' when REAPER stored it, 'inferred' when we estimated it
    source: str = 'inferred'

    @property
    def label(self) -> str:
        tonic = pc_name(self.tonic)
        mode = {'major': 'major', 'minor': 'minor'}.get(self.mode, self.mode)
        return f'{tonic} {mode}'

    @property
    def short(self) -> str:
        return f'{pc_name(self.tonic)}{"m" if self.mode == "minor" else ""}'

    def to_dict(self) -> dict:
        return {
            'label': self.label,
            'tonic_pc': self.tonic,
            'tonic': pc_name(self.tonic),
            'mode': self.mode,
            'source': self.source,
            'confidence': round(self.confidence, 3),
            'correlation': round(self.correlation, 4),
            'pentatonic_fit': round(self.pentatonic_fit, 3),
            'alternatives': [{'label': label, 'score': round(score, 4)}
                             for label, score in self.alternatives],
        }


def chroma_from_notes(notes: Sequence, start: float = -1e9,
                      end: float = 1e9, weights: Optional[Sequence[float]] = None,
                      use_velocity: bool = False) -> np.ndarray:
    """Duration-weighted pitch class histogram over notes overlapping a window.

    Weighting by *overlap with the window* rather than by note count is what
    keeps a fast 16th-note ostinato from outvoting the harmonic pad it plays
    against.
    """
    chroma = np.zeros(12, dtype=np.float64)
    if not notes:
        return chroma
    for index, note in enumerate(notes):
        note_end = note.start + note.duration
        overlap = min(note_end, end) - max(note.start, start)
        if overlap <= 0:
            continue
        weight = overlap if weights is None else overlap * weights[index]
        if use_velocity:
            weight *= note.velocity / 100.0
        chroma[note.pitch % 12] += weight
    return chroma


def _profile_vector(mode: str, profile: str) -> np.ndarray:
    major, minor = KEY_PROFILES.get(profile, KEY_PROFILES['krumhansl'])
    return np.array(major if mode == 'major' else minor, dtype=np.float64)


def _correlate(chroma: np.ndarray, profile: np.ndarray) -> float:
    a = chroma - chroma.mean()
    b = profile - profile.mean()
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom < 1e-12:
        return 0.0
    return float(np.dot(a, b) / denom)


def detect_key(chroma: np.ndarray, profile: str = 'krumhansl',
               use_pentatonic: bool = True) -> KeyEstimate:
    """Best key for a 12-bin chroma vector, with alternatives and confidence."""
    total = float(chroma.sum())
    if total <= 0:
        return KeyEstimate(0, 'major', 0.0, 0.0, profile=profile)

    normalised = chroma / total
    scores: List[Tuple[float, int, str]] = []
    for tonic in range(12):
        rotated = np.roll(normalised, -tonic)
        for mode in MODE_ORDER:
            scores.append((_correlate(rotated, _profile_vector(mode, profile)),
                           tonic, mode))
    scores.sort(key=lambda item: item[0], reverse=True)

    best_corr, best_tonic, best_mode = scores[0]
    second_corr = scores[1][0] if len(scores) > 1 else 0.0

    # Confidence is the normalised margin over the runner-up; a flat profile
    # with no tonal centre lands near 0 instead of claiming 90% certainty.
    margin = max(0.0, best_corr - second_corr)
    confidence = float(min(1.0, margin / 0.25)) if best_corr > 0 else 0.0
    if best_corr <= 0:
        confidence = 0.0

    pent_fit, pent_mode, pent_tonic = _pentatonic_fit(normalised)
    estimate = KeyEstimate(
        tonic=best_tonic,
        mode=best_mode,
        confidence=confidence,
        correlation=best_corr,
        profile=profile,
        pentatonic_fit=pent_fit,
        alternatives=[(f'{pc_name(t)} {m}', round(c, 4)) for c, t, m in scores[1:6]],
    )

    # A pentatonic reading wins when it is essentially *complete*: a 五声 melody
    # fills its five degrees and never touches the other two. The bar is high on
    # purpose - a diatonic piece that merely leans pentatonic still carries its
    # 4th and 7th and lands around 0.85-0.9 here, while a true 五声 line sits at
    # 0.97+.
    distinct = int((normalised > 0).sum())
    if use_pentatonic and pent_fit > 0.96 and best_corr < 0.92 and distinct >= 5:
        estimate.tonic = pent_tonic
        estimate.mode = pent_mode
        estimate.confidence = float(min(1.0, 0.45 + (pent_fit - 0.94) * 4.0))
        estimate.correlation = max(best_corr, pent_fit)
        estimate.alternatives.insert(0, (f'{pc_name(best_tonic)} {best_mode}',
                                         round(best_corr, 4)))
    return estimate


def _pentatonic_fit(normalised: np.ndarray) -> Tuple[float, str, int]:
    """How much of the chroma a single pentatonic scale explains."""
    best = (0.0, 'major_pentatonic', 0)
    for tonic in range(12):
        for mode in ('major_pentatonic', 'minor_pentatonic', 'blues'):
            pcs = scale_pcs(tonic, mode)
            fit = float(normalised[pcs].sum())
            if fit > best[0]:
                best = (fit, mode, tonic)
    return best


def detect_local_keys(notes: Sequence, window_beats: float = 16.0,
                      hop_beats: Optional[float] = None,
                      profile: str = 'krumhansl') -> List[KeyEstimate]:
    """Sliding-window key analysis, for spotting a modulation.

    A window of 16 beats is long enough for the profiles to stabilise and short
    enough that a single chorus is not averaged with its verse.
    """
    if not notes:
        return []
    hop = hop_beats or window_beats / 2
    start = min(n.start for n in notes)
    end = max(n.end for n in notes)
    estimates: List[KeyEstimate] = []
    position = start
    while position < end:
        window_end = position + window_beats
        chroma = chroma_from_notes(notes, position, window_end)
        if chroma.sum() <= 0:
            position += hop
            continue
        estimate = detect_key(chroma, profile=profile)
        estimate.start_beat = position
        estimate.end_beat = min(window_end, end)
        estimates.append(estimate)
        position += hop
    return estimates


def detect_modulations(local: Sequence[KeyEstimate], min_confidence: float = 0.45
                       ) -> List[Tuple[float, KeyEstimate]]:
    """Collapse a local key track into change points.

    Consecutive windows are only reported as a modulation when they disagree on
    the tonic *and* the later window is reasonably confident, so a chromatic
    passing chord does not register as a key change.
    """
    changes: List[Tuple[float, KeyEstimate]] = []
    previous: Optional[KeyEstimate] = None
    for estimate in local:
        if estimate.confidence < min_confidence:
            continue
        if previous is None or (estimate.tonic != previous.tonic
                                or estimate.mode != previous.mode):
            changes.append((estimate.start_beat, estimate))
        previous = estimate
    return changes


def chinese_mode_label(tonic: int, mode: str) -> str:
    """Human label for a pentatonic reading, in Chinese naming.

    ``major_pentatonic`` on X is 宫 of X; ``minor_pentatonic`` on X is 羽 of X.
    """
    if mode == 'major_pentatonic':
        return f'{pc_name(tonic)} 宫调 (gong)'
    if mode == 'minor_pentatonic':
        return f'{pc_name(tonic)} 羽调 (yu)'
    if mode == 'blues':
        return f'{pc_name(tonic)} blues'
    return f'{pc_name(tonic)} {mode}'


def diatonic_chords(tonic: int, mode: str = 'major') -> List[str]:
    """The canonical triads/sevenths of a key, for chord suggestions."""
    if mode not in ('major', 'minor'):
        mode = 'major'
    steps = SCALES[mode]
    out: List[str] = []
    for degree in range(len(steps)):
        root_pc = (tonic + steps[degree]) % 12
        third = (tonic + steps[(degree + 2) % len(steps)]) % 12
        fifth = (tonic + steps[(degree + 4) % len(steps)]) % 12
        interval_third = (third - root_pc) % 12
        interval_fifth = (fifth - root_pc) % 12
        if interval_third == 3 and interval_fifth == 7:
            quality = 'min'
        elif interval_third == 4 and interval_fifth == 7:
            quality = 'maj'
        elif interval_third == 3 and interval_fifth == 6:
            quality = 'dim'
        elif interval_third == 4 and interval_fifth == 8:
            quality = 'aug'
        else:
            quality = 'maj'
        out.append(f'{pc_name(root_pc)}{"m" if quality == "min" else ("dim" if quality == "dim" else "")}')
    return out


def in_scale(pc: int, tonic: int, mode: str) -> bool:
    if mode in PENTATONICS or mode not in SCALES:
        return (pc - tonic) % 12 in SCALES.get(mode, SCALES['major_pentatonic'])
    return (pc - tonic) % 12 in SCALES[mode]
