"""Chord detection over a note list.

Pipeline: slice the timeline into a fine grid, build one chroma vector per
slice from *overlap-weighted* note durations, score every (root, quality)
template against it, then merge and smooth the winning labels.

Three decisions carry most of the quality:

1. **Overlap weighting.** A chord is not "the notes that start in this beat";
   it is the notes that are *sounding*. Long notes therefore dominate their
   slice, and a 16th-note arpeggio does not get mistaken for eight chords.
2. **Template scoring with a wrong-note penalty.** Cosine similarity between a
   chroma vector and a 0/1 template rewards dense chords for merely covering
   more pitch classes. The score here is ``+1`` per chord tone, ``-lambda`` per
   non-chord tone, minus a complexity cost, which keeps the detector honest on
   triads.
3. **Key prior.** When a key is known, diatonic chords get a small bonus. This
   is what separates C major from A minor on the same set of pitch classes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .pitch import pc_name
from .scales import (CHORD_SHAPES, FAMILY, MINOR_THIRD, QUALITY_SUFFIX,
                     build_template_matrix, chord_pcs)
from .keys import KeyEstimate, in_scale

NON_CHORD_PENALTY = 0.55
#: Cost per tone beyond a triad. This is the single tuning value that decides
#: whether the detector hears Cmaj7 or "C plus a passing D": too low and every
#: chromatic melody note promotes the chord to 7b9/7#9, too high and real
#: sevenths nag. 0.12 keeps a genuine 7th winning while a weakly-supported
#: extension loses to the plain triad.
COMPLEXITY_PENALTY = 0.12
BASS_ROOT_BONUS = 0.16
KEY_PRIOR_BONUS = 0.10


def register_weight(pitch: int) -> float:
    """How much a note contributes to the *harmony*.

    Chord detection on a full arrangement has to survive a melody sitting on top
    of the accompaniment: a passing D above a C major triad is not Cadd9. The
    bass and mid register carry the harmony and the upper register carries the
    tune, so the tune is attenuated rather than ignored (an actual add9 voiced
    in the pad still gets through).
    """
    if pitch <= 59:
        return 1.0
    if pitch <= 71:
        return 0.85
    if pitch <= 83:
        return 0.55
    return 0.35


@dataclass
class Chord:
    start: float                     # beats
    duration: float
    root: int                        # pitch class
    quality: str
    bass: int = -1                   # pitch class of the lowest sounding note
    confidence: float = 0.0
    #: competing interpretations, best first, excluding this one
    alternatives: List[Tuple[str, float]] = field(default_factory=list)

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def pcs(self) -> List[int]:
        return chord_pcs(self.root, self.quality)

    @property
    def label(self) -> str:
        return f'{pc_name(self.root)}{QUALITY_SUFFIX.get(self.quality, self.quality)}'

    @property
    def bass_label(self) -> str:
        return f'{self.label}/{pc_name(self.bass)}' if self.bass >= 0 and self.bass != self.root else self.label

    @property
    def family(self) -> str:
        return FAMILY.get(self.quality, 'maj')

    @property
    def is_minor(self) -> bool:
        return self.quality in MINOR_THIRD

    def to_dict(self) -> dict:
        return {
            'start': round(self.start, 3),
            'duration': round(self.duration, 3),
            'label': self.label,
            'bass_label': self.bass_label,
            'root': pc_name(self.root),
            'quality': self.quality,
            'bass': pc_name(self.bass) if self.bass >= 0 else None,
            'confidence': round(self.confidence, 3),
            'alternatives': [{'label': label, 'score': round(score, 3)}
                             for label, score in self.alternatives],
        }


class ChordDetector:
    """Template-matching chord detector with a key prior."""

    def __init__(self, resolution: float = 0.5, qualities: Optional[Sequence[str]] = None):
        self.resolution = resolution
        self.shapes, rows = build_template_matrix(qualities)
        matrix = np.array(rows, dtype=np.float64)
        sizes = np.array([len(shape.pcs) for shape in self.shapes], dtype=np.float64)
        # Rows were normalised to sum to 1, so scaling by the chord size first
        # recovers the 0/1 indicator. Weights are then +1 per chord tone and
        # -NON_CHORD_PENALTY per non-chord tone, which is what makes a triad
        # beat a power chord on actual triad material (a normalised dot product
        # alone made every chord read as "C5").
        self.weights = matrix * (sizes[:, None] * (1.0 + NON_CHORD_PENALTY)) - NON_CHORD_PENALTY
        self.complexity = np.array(
            [max(0, len(shape.pcs) - 3) for shape in self.shapes], dtype=np.float64)
        self.roots = np.array([shape.root for shape in self.shapes], dtype=np.int64)

    # -- chroma --------------------------------------------------------

    def chroma_matrix(self, notes: Sequence, start: float, end: float,
                      resolution: Optional[float] = None) -> Tuple[np.ndarray, np.ndarray]:
        """Chroma per slice plus the lowest sounding pitch class per slice."""
        res = resolution or self.resolution
        slots = max(1, int(np.ceil((end - start) / res)))
        chroma = np.zeros((slots, 12), dtype=np.float64)
        bass = np.full(slots, -1, dtype=np.int64)
        bass_pitch = np.full(slots, 127, dtype=np.int64)

        for note in notes:
            note_end = note.start + note.duration
            first = max(0, int((note.start - start) // res))
            last = min(slots - 1, int((note_end - start) // res))
            if last < 0 or first >= slots:
                continue
            pc = note.pitch % 12
            weight_scale = register_weight(note.pitch) * (note.velocity / 100.0)
            for slot in range(max(0, first), last + 1):
                slot_start = start + slot * res
                overlap = min(note_end, slot_start + res) - max(note.start, slot_start)
                if overlap <= 0:
                    continue
                chroma[slot, pc] += overlap * weight_scale
                if note.pitch < bass_pitch[slot]:
                    bass_pitch[slot] = note.pitch
                    bass[slot] = pc
        return chroma, bass

    # -- scoring -------------------------------------------------------

    def score_slots(self, chroma: np.ndarray, bass: np.ndarray,
                    key: Optional[KeyEstimate] = None) -> np.ndarray:
        totals = chroma.sum(axis=1, keepdims=True)
        totals[totals <= 0] = 1.0
        normalised = chroma / totals
        scores = normalised @ self.weights.T
        scores -= COMPLEXITY_PENALTY * self.complexity[None, :]

        # Root position matters: the ear hears the bass note as the root.
        bass_scores = np.where(self.roots[None, :] == bass[:, None], BASS_ROOT_BONUS, 0.0)
        scores += bass_scores

        if key is not None:
            for index, shape in enumerate(self.shapes):
                diatonic = all(in_scale(pc, key.tonic, key.mode) for pc in shape.pcs)
                if diatonic:
                    scores[:, index] += KEY_PRIOR_BONUS
        return scores

    # -- detection -----------------------------------------------------

    def detect(self, notes: Sequence, start: Optional[float] = None,
               end: Optional[float] = None, key: Optional[KeyEstimate] = None,
               min_duration: float = 0.5, smooth: bool = True) -> List[Chord]:
        if not notes:
            return []
        lo = start if start is not None else min(n.start for n in notes)
        hi = end if end is not None else max(n.end for n in notes)
        if hi <= lo:
            return []

        chroma, bass = self.chroma_matrix(notes, lo, hi)
        silent = chroma.sum(axis=1) <= 1e-9
        if silent.all():
            return []

        scores = self.score_slots(chroma, bass, key)
        if key is not None:
            scores = scores.copy()
        best = np.argmax(scores, axis=1)

        # Score the winner against the runner-up so every chord carries its own
        # confidence instead of inheriting the detector's optimism.
        top2 = np.partition(scores, -2, axis=1)[:, -2:] if scores.shape[1] > 1 else scores
        margin = top2[:, -1] - top2[:, 0]

        labels = self._merge(best, silent, lo, hi)
        chords = self._build(labels, scores, margin, best, lo, min_duration)
        if smooth and len(chords) > 2:
            chords = self._smooth(chords)
        return chords

    def _merge(self, best: np.ndarray, silent: np.ndarray,
               lo: float, hi: float) -> List[Tuple[int, float, float]]:
        """Collapse consecutive identical labels into spans of beats."""
        out: List[Tuple[int, float, float]] = []
        run_label = -1
        run_start = 0.0
        for slot, label in enumerate(best):
            label = -1 if silent[slot] else int(label)
            slot_start = lo + slot * self.resolution
            if label == run_label:
                continue
            if run_label != -1:
                out.append((run_label, run_start, slot_start))
            run_label = label
            run_start = slot_start
        if run_label != -1:
            out.append((run_label, run_start, hi))
        return out

    def _build(self, spans: List[Tuple[int, float, float]], scores: np.ndarray,
               margin: np.ndarray, best: np.ndarray, lo: float,
               min_duration: float) -> List[Chord]:
        chords: List[Chord] = []
        for label, start_beat, end_beat in spans:
            if label < 0:
                continue
            shape = self.shapes[label]
            confidence = float(np.clip(0.5 + margin[min(int((start_beat - lo)
                                                          / self.resolution), len(margin) - 1)]
                                       * 2.5, 0.05, 0.99))
            chord = Chord(start=start_beat, duration=max(min_duration,
                                                         end_beat - start_beat),
                          root=shape.root, quality=shape.quality,
                          confidence=confidence)
            chords.append(chord)
        return chords

    def _smooth(self, chords: List[Chord]) -> List[Chord]:
        """Fold flickers and ornamentation into the underlying chord.

        Two passes: collapse a short segment into a neighbour that shares its
        root *and* family (C - Cadd9 - C is one chord), then absorb anything
        still shorter than a beat into the longer neighbour. Both passes only
        touch segments that are too short to be a deliberate change.
        """
        if not chords:
            return chords

        short = self.resolution * 2.0
        merged: List[Chord] = []
        for chord in chords:
            target = None
            if merged and merged[-1].root == chord.root and merged[-1].family == chord.family:
                target = merged[-1]
            if target is not None and (chord.duration <= short or target.duration <= short):
                if chord.duration > target.duration:
                    target.quality = chord.quality
                target.duration = chord.end - target.start
                continue
            merged.append(chord)

        out: List[Chord] = []
        for index, chord in enumerate(merged):
            if chord.duration < short and out and index + 1 < len(merged):
                following = merged[index + 1]
                if following.start <= chord.end + 1e-6:
                    out[-1].duration = following.start - out[-1].start
                    continue
            out.append(chord)

        # Join segments the detector split but agreed on, so a held chord is one
        # segment and not three.
        joined: List[Chord] = []
        for chord in out:
            if joined and joined[-1].root == chord.root \
                    and joined[-1].quality == chord.quality:
                joined[-1].duration = chord.end - joined[-1].start
                joined[-1].confidence = max(joined[-1].confidence, chord.confidence)
                continue
            joined.append(chord)

        for index in range(len(joined) - 1):
            joined[index].duration = max(joined[index].duration,
                                         joined[index + 1].start - joined[index].start)
        return joined


def chord_at(chords: Sequence[Chord], beat: float) -> Optional[Chord]:
    for chord in chords:
        if chord.start <= beat < chord.end:
            return chord
    return None


def progression(chords: Sequence[Chord]) -> List[str]:
    """Collapse a chord list into its distinct successive labels."""
    out: List[str] = []
    for chord in chords:
        if not out or out[-1] != chord.label:
            out.append(chord.label)
    return out


def chord_histogram(chords: Sequence[Chord]) -> Dict[str, float]:
    """Total beats per chord label - the harmonic centre of gravity."""
    hist: Dict[str, float] = {}
    for chord in chords:
        hist[chord.label] = hist.get(chord.label, 0.0) + chord.duration
    return dict(sorted(hist.items(), key=lambda kv: kv[1], reverse=True))
