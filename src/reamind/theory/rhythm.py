"""Rhythm, groove and micro-timing.

The three numbers that matter for creative feedback are swing, syncopation and
quantisation error, because they are the ones a producer actually changes:

* **swing** - where the off-beat eighths sit. 0.5 is straight, ~0.66 is a
  classic shuffle, >0.7 is a hard dotted feel.
* **syncopation** - energy that lands off the strong beats. Computed with
  metrical weights rather than "notes not on the beat", so a note on the "and"
  of 2 counts less than one on the "a" of 4.
* **quantisation drift** - how far onsets sit from the grid. This is the
  difference between "programmed" and "played", and it is also how the critic
  notices that a MIDI part was recorded (or humanised) rather than clicked in.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

#: Metrical weight of each 16th position in a 4/4 bar. Downbeat 1.0, beat 3
#: 0.5, beats 2 and 4 0.5, "and"s 0.25, the rest 0.125 - a common
#: Longuet-Higgins-style hierarchy.
STRENGTH_16 = np.array(
    [1.0, 0.125, 0.25, 0.125, 0.5, 0.125, 0.25, 0.125,
     0.75, 0.125, 0.25, 0.125, 0.5, 0.125, 0.25, 0.125])


@dataclass
class RhythmStats:
    onset_count: int = 0
    density_per_beat: float = 0.0
    mean_duration: float = 0.0
    duration_std: float = 0.0
    swing_ratio: float = 0.5
    swing_confidence: float = 0.0
    syncopation: float = 0.0
    quantize_error: float = 0.0           # beats, at a 1/16 grid
    grid_steps: List[int] = field(default_factory=list)
    velocity_mean: float = 100.0
    velocity_std: float = 0.0
    #: 16-step onset histogram inside the bar, normalised to sum 1
    pattern_16: List[float] = field(default_factory=list)
    legato_ratio: float = 0.0

    def to_dict(self) -> dict:
        return {
            'onset_count': self.onset_count,
            'density_per_beat': round(self.density_per_beat, 3),
            'mean_duration_beats': round(self.mean_duration, 3),
            'duration_std': round(self.duration_std, 3),
            'swing_ratio': round(self.swing_ratio, 3),
            'swing_confidence': round(self.swing_confidence, 3),
            'syncopation': round(self.syncopation, 3),
            'quantize_error_beats': round(self.quantize_error, 4),
            'velocity_mean': round(self.velocity_mean, 1),
            'velocity_std': round(self.velocity_std, 1),
            'legato_ratio': round(self.legato_ratio, 3),
        }


def _grid_16(notes: Sequence, beats_per_bar: int = 4) -> np.ndarray:
    """16th-note position of every onset inside the bar (0..15)."""
    if not notes:
        return np.zeros(0, dtype=np.int64)
    positions = np.array([note.start for note in notes], dtype=np.float64)
    bar_beat = np.mod(positions, beats_per_bar)
    return np.mod(np.round(bar_beat * 4).astype(np.int64), beats_per_bar * 4)


def swing_ratio(notes: Sequence) -> Tuple[float, float]:
    """Where off-beat eighths actually sit, relative to the beat.

    Only short notes are considered: a whole-note pad that starts on an off-beat
    says nothing about the feel. Confidence is the share of onsets that landed
    in the off-beat eighth window at all.
    """
    if not notes:
        return 0.5, 0.0
    offsets = []
    for note in notes:
        if note.duration > 1.0:
            continue
        fraction = note.start - math.floor(note.start)
        if 0.35 <= fraction <= 0.85:
            offsets.append(fraction)
    if len(offsets) < 4:
        return 0.5, 0.0
    median = float(np.median(offsets))
    spread = float(np.std(offsets))
    confidence = float(np.clip(1.0 - spread / 0.25, 0.0, 1.0)) * min(1.0, len(offsets) / 16.0)
    return median, confidence


def syncopation_index(notes: Sequence, beats_per_bar: int = 4) -> float:
    """Weighted share of onset energy that falls off the strong grid.

    A note on a strong position contributes 0; a note in the weakest 16th
    position contributes almost 1. The result is normalised by note count, so
    a busy straight part and a sparse off-beat part can be compared.
    """
    if not notes:
        return 0.0
    grid = _grid_16(notes, beats_per_bar)
    if grid.size == 0:
        return 0.0
    strength = STRENGTH_16[grid % len(STRENGTH_16)]
    return float(np.clip(1.0 - strength.mean(), 0.0, 1.0))


def quantize_error(notes: Sequence, grid: float = 0.25) -> float:
    """Mean distance (in beats) from the nearest grid division."""
    if not notes:
        return 0.0
    positions = np.array([note.start for note in notes], dtype=np.float64)
    nearest = np.round(positions / grid) * grid
    return float(np.mean(np.abs(positions - nearest)))


def pattern_histogram(notes: Sequence, beats_per_bar: int = 4) -> List[float]:
    """16-step onset histogram, normalised. The drum-pattern fingerprint."""
    grid = _grid_16(notes, beats_per_bar)
    if grid.size == 0:
        return []
    steps = beats_per_bar * 4
    counts = np.bincount(grid, minlength=steps)[:steps].astype(np.float64)
    total = counts.sum()
    if total <= 0:
        return [0.0] * steps
    return [round(float(value / total), 4) for value in counts]


def analyse_rhythm(notes: Sequence, beats_per_bar: int = 4) -> RhythmStats:
    if not notes:
        return RhythmStats()
    durations = np.array([note.duration for note in notes], dtype=np.float64)
    velocities = np.array([note.velocity for note in notes], dtype=np.float64)
    positions = np.array([note.start for note in notes], dtype=np.float64)
    span = max(1e-6, float(positions.max() - positions.min()) + float(durations.max()))
    swing, swing_conf = swing_ratio(notes)
    legato = float(np.mean(durations >= 0.9)) if durations.size else 0.0
    return RhythmStats(
        onset_count=len(notes),
        density_per_beat=float(len(notes) / span),
        mean_duration=float(durations.mean()),
        duration_std=float(durations.std()),
        swing_ratio=swing,
        swing_confidence=swing_conf,
        syncopation=syncopation_index(notes, beats_per_bar),
        quantize_error=quantize_error(notes),
        velocity_mean=float(velocities.mean()),
        velocity_std=float(velocities.std()),
        pattern_16=pattern_histogram(notes, beats_per_bar),
        legato_ratio=legato,
    )


# -- drums ---------------------------------------------------------------


DRUM_ROLES = ('kick', 'snare', 'hat', 'perc', 'tom')


def split_drum_roles(tracks: Sequence) -> Dict[str, List]:
    """Group note-bearing tracks by drum role, using track names first.

    Naming beats inference: a track called "Kick" is a kick whatever its
    register, and most REAPER drum projects name their lanes.
    """
    buckets: Dict[str, List] = {role: [] for role in DRUM_ROLES}
    for track in tracks:
        role = track.role_guess()
        if role in buckets:
            buckets[role].extend(track.notes)
        elif role == 'drums':
            # A single drum track: split by pitch bands the way GM maps work.
            for note in track.notes:
                if note.pitch <= 37:
                    buckets['kick'].append(note)
                elif note.pitch <= 41:
                    buckets['snare'].append(note)
                elif note.pitch <= 44:
                    buckets['hat'].append(note)
                else:
                    buckets['perc'].append(note)
    return buckets


def detect_four_on_floor(kick_notes: Sequence, beats_per_bar: int = 4) -> float:
    """How close the kick is to one hit per beat. 1.0 = perfect 4-on-the-floor."""
    if not kick_notes:
        return 0.0
    grid = _grid_16(kick_notes, beats_per_bar)
    if grid.size == 0:
        return 0.0
    on_beats = np.isin(grid, [0, 4, 8, 12])
    return float(on_beats.mean())


def detect_backbeat(snare_notes: Sequence, beats_per_bar: int = 4) -> float:
    """Share of snare hits landing on 2 and 4 - the backbone of most pop."""
    if not snare_notes:
        return 0.0
    grid = _grid_16(snare_notes, beats_per_bar)
    if grid.size == 0:
        return 0.0
    return float(np.isin(grid, [4, 12]).mean())


def groove_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity between two 16-step patterns."""
    if not a or not b or len(a) != len(b):
        return 0.0
    va = np.array(a, dtype=np.float64)
    vb = np.array(b, dtype=np.float64)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom <= 0:
        return 0.0
    return float(np.dot(va, vb) / denom)


#: Reference grooves a producer recognises, as 16-step kick/snare shapes.
GROOVE_TEMPLATES: Dict[str, Dict[str, List[float]]] = {
    'four_on_floor': {
        'kick': [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0],
        'snare': [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0],
    },
    'boom_bap': {
        'kick': [1, 0, 0, 0.4, 0, 0, 0.9, 0, 0, 0, 0.7, 0, 0, 0, 0.3, 0],
        'snare': [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0],
    },
    'trap': {
        'kick': [1, 0, 0, 0, 0, 0, 0.8, 0, 1, 0, 0, 0, 0, 0, 0.6, 0],
        'snare': [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0.5, 0, 1, 0, 0, 0.4],
    },
    'rock': {
        'kick': [1, 0, 0, 0.5, 0.8, 0, 0, 0, 1, 0, 0, 0.5, 0, 0, 0.6, 0],
        'snare': [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0],
    },
    'reggaeton': {
        'kick': [1, 0, 0, 1, 0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0],
        'snare': [0, 0, 0, 0, 1, 0, 0, 0.5, 0, 0, 0, 0, 1, 0, 0, 0.5],
    },
}
