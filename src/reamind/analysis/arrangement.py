"""Arrangement analysis: density, register map, collisions, structure.

For a MIDI-first workflow the useful "mix" questions are not only about EQ on a
rendered file - they are about whether the *parts* share the same space. Two
synths whose registers overlap by 80% fight for the same octave whatever the
EQ does, and that is measurable before anything is rendered.

Sections come from REAPER regions when the project has them; auto-detection is
offered as a clearly-labelled suggestion so a producer's own region names are
never overwritten by a guess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..core.model import Note, Project, Track
from ..theory.pitch import pc_name
from ..theory.rhythm import pattern_histogram


@dataclass
class TrackProfile:
    index: int
    name: str
    role: str
    note_count: int
    low: int
    high: int
    mean: int
    start_beat: float
    end_beat: float
    active_beats: float

    @property
    def span(self) -> int:
        return self.high - self.low

    def to_dict(self) -> dict:
        return {
            'index': self.index,
            'name': self.name,
            'role': self.role,
            'note_count': self.note_count,
            'range': f'{pc_name(self.low)}-{pc_name(self.high)}',
            'mean_pitch': self.mean,
            'active_beats': round(self.active_beats, 2),
        }


@dataclass
class Collision:
    track_a: int
    track_b: int
    name_a: str
    name_b: str
    overlap_ratio: float          # share of the shorter part's active time
    register_overlap: int         # semitones of shared range
    severity: str
    suggestion: str

    def to_dict(self) -> dict:
        return {
            'tracks': [self.name_a, self.name_b],
            'track_indexes': [self.track_a, self.track_b],
            'register_overlap_semitones': self.register_overlap,
            'time_overlap_ratio': round(self.overlap_ratio, 3),
            'severity': self.severity,
            'suggestion': self.suggestion,
        }


@dataclass
class Section:
    name: str
    start_beat: float
    end_beat: float
    note_density: float
    energy: float
    source: str = 'reaper'          # reaper | inferred

    def to_dict(self) -> dict:
        return {
            'name': self.name,
            'start_beat': round(self.start_beat, 2),
            'end_beat': round(self.end_beat, 2),
            'density': round(self.note_density, 3),
            'energy': round(self.energy, 3),
            'source': self.source,
        }


@dataclass
class ArrangementReport:
    track_profiles: List[TrackProfile] = field(default_factory=list)
    collisions: List[Collision] = field(default_factory=list)
    sections: List[Section] = field(default_factory=list)
    density_curve: List[float] = field(default_factory=list)   # per bar
    energy_curve: List[float] = field(default_factory=list)    # per bar
    register_spread: int = 0
    repetition: float = 0.0
    empty_bars: List[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            'tracks': [profile.to_dict() for profile in self.track_profiles],
            'collisions': [collision.to_dict() for collision in self.collisions],
            'sections': [section.to_dict() for section in self.sections],
            'density_curve_per_bar': [round(value, 3) for value in self.density_curve],
            'energy_curve_per_bar': [round(value, 3) for value in self.energy_curve],
            'register_spread_semitones': self.register_spread,
            'repetition': round(self.repetition, 3),
            'empty_bars': self.empty_bars,
        }


def _profile(track: Track) -> Optional[TrackProfile]:
    notes = [note for part in track.parts for note in part.notes]
    if not notes:
        return None
    pitches = [note.pitch for note in notes]
    return TrackProfile(
        index=track.index,
        name=track.name,
        role=track.role_guess(),
        note_count=len(notes),
        low=min(pitches),
        high=max(pitches),
        mean=int(round(sum(pitches) / len(pitches))),
        start_beat=min(note.start for note in notes),
        end_beat=max(note.start + note.duration for note in notes),
        active_beats=float(sum(note.duration for note in notes)),
    )


def _bucket_by_bar(notes: Sequence[Note], beats_per_bar: int) -> Dict[int, List[Note]]:
    """One pass over the notes instead of one pass per bar.

    The first version asked "which notes are in bar N" for every bar, which is
    O(bars x notes) and spent 19 s on a 2000-bar transcription.
    """
    buckets: Dict[int, List[Note]] = {}
    for note in notes:
        bar = int(note.start // beats_per_bar)
        buckets.setdefault(bar, []).append(note)
    return buckets


def _collisions(profiles: Sequence[TrackProfile]) -> List[Collision]:
    out: List[Collision] = []
    for i in range(len(profiles)):
        for j in range(i + 1, len(profiles)):
            a, b = profiles[i], profiles[j]
            low = max(a.low, b.low)
            high = min(a.high, b.high)
            if high <= low:
                continue
            register_overlap = high - low
            time_overlap = max(0.0, min(a.end_beat, b.end_beat) - max(a.start_beat, b.start_beat))
            shorter = min(max(1e-6, a.end_beat - a.start_beat),
                          max(1e-6, b.end_beat - b.start_beat))
            ratio = time_overlap / shorter
            if register_overlap < 5 or ratio < 0.25:
                continue
            # Bass and drums are expected to share the low end; a lead and a pad
            # in the same octave is the case worth reporting.
            if 'kick' in (a.role, b.role) and 'bass' in (a.role, b.role):
                continue
            severity = 'major' if register_overlap >= 12 and ratio > 0.6 else 'minor'
            suggestion = (f'separate {a.name} and {b.name} by an octave, pan, or '
                          f'split their register ({pc_name(low)}-{pc_name(high)})')
            out.append(Collision(a.index, b.index, a.name, b.name, ratio,
                                 register_overlap, severity, suggestion))
    out.sort(key=lambda collision: (collision.severity != 'major',
                                    -collision.register_overlap))
    return out

def _per_bar(project: Project, notes: Sequence[Note], bars: int) -> Tuple[List[float], List[float]]:
    """Per-bar density and energy, counted by *sounding* overlap.

    Counting onsets per bar made a sustained pad look like a one-bar phrase
    followed by eleven silent bars, which in turn made every repair that split a
    long chord look like it punched holes in the arrangement. A bar is non-empty
    when something is ringing through it.
    """
    beats_per_bar = project.beats_per_bar or 4
    density = np.zeros(max(1, bars), dtype=np.float64)
    energy = np.zeros(max(1, bars), dtype=np.float64)
    for note in notes:
        first_bar = int(note.start // beats_per_bar)
        last_bar = int(max(note.start, note.end - 1e-6) // beats_per_bar)
        for bar in range(max(0, first_bar), min(len(density), last_bar + 1)):
            bar_start = bar * beats_per_bar
            overlap = min(note.end, bar_start + beats_per_bar) - max(note.start, bar_start)
            if overlap <= 0:
                continue
            density[bar] += 1.0
            energy[bar] += overlap * note.velocity / 100.0
    peak = float(energy.max()) or 1.0
    return [float(value) for value in density], [float(value / peak) for value in energy]


def _repetition(notes: Sequence[Note], beats_per_bar: int) -> float:
    """Share of bars whose 16-step fingerprint repeats an earlier bar.

    Cheap proxy for motivic economy: a track whose bars keep coming back is
    repetitive, one that never repeats is through-composed.
    """
    if not notes:
        return 0.0
    buckets = _bucket_by_bar(notes, beats_per_bar)
    seen: set = set()
    repeated = 0
    for bar, window in sorted(buckets.items()):
        shifted = [(note.start - bar * beats_per_bar, note.pitch) for note in window]
        grid = [int(round((start % beats_per_bar) * 4)) % (beats_per_bar * 4)
                for start, _ in shifted]
        counts = np.bincount(np.array(grid, dtype=np.int64),
                             minlength=beats_per_bar * 4)[:beats_per_bar * 4]
        key = tuple(np.round(counts / max(1, counts.sum()), 3).tolist())
        if key in seen:
            repeated += 1
        else:
            seen.add(key)
    return repeated / max(1, len(seen) + repeated)


def _sections_from_regions(project: Project, notes: Sequence[Note]) -> List[Section]:
    out: List[Section] = []
    beats_per_bar = project.beats_per_bar or 4
    for marker in project.markers or []:
        if not getattr(marker, 'is_region', False):
            continue
        start = project.tempo_map.beat_at(marker.position_seconds)
        end = project.tempo_map.beat_at(marker.end_seconds)
        window = [note for note in notes if start <= note.start < end]
        density = len(window) / max(1e-6, end - start)
        energy = sum(note.duration * note.velocity / 100.0 for note in window)
        out.append(Section(name=marker.label, start_beat=start, end_beat=end,
                           note_density=density, energy=energy, source='reaper'))
    del beats_per_bar
    return out


def _infer_sections(project: Project, notes: Sequence[Note],
                    bars_per_window: int = 8) -> List[Section]:
    """Very conservative structure suggestion from loudness/density changes."""
    if not notes:
        return []
    beats_per_bar = project.beats_per_bar or 4
    end_beat = max(note.start + note.duration for note in notes)
    total_bars = int(np.ceil(end_beat / beats_per_bar))
    if total_bars < bars_per_window * 2:
        return []
    windows: List[Tuple[float, float, float, float]] = []
    buckets = _bucket_by_bar(notes, beats_per_bar)
    for start_bar in range(0, total_bars, bars_per_window):
        start = start_bar * beats_per_bar
        end = min(end_beat, (start_bar + bars_per_window) * beats_per_bar)
        present = [note for bar in range(start_bar, start_bar + bars_per_window)
                   for note in buckets.get(bar, ())]
        density = len(present) / max(1e-6, end - start)
        energy = sum(note.duration * note.velocity / 100.0 for note in present)
        windows.append((start, end, density, energy))
    if len(windows) < 2:
        return []
    energies = np.array([w[3] for w in windows])
    mean, std = energies.mean(), energies.std() or 1.0
    out: List[Section] = []
    for start, end, density, energy in windows:
        label = 'high' if energy > mean + 0.5 * std else (
            'low' if energy < mean - 0.5 * std else 'mid')
        out.append(Section(name=f'{label}-energy_{len(out) + 1}', start_beat=start,
                           end_beat=end, note_density=density, energy=float(energy),
                           source='inferred'))
    return out


def analyse_arrangement(project: Project, notes: Optional[Sequence[Note]] = None,
                        sections_from_regions: bool = True) -> ArrangementReport:
    notes = list(notes if notes is not None else project.notes)
    report = ArrangementReport()

    profiles = []
    for track in project.tracks:
        profile = _profile(track)
        if profile is not None:
            profiles.append(profile)
    report.track_profiles = profiles
    report.collisions = _collisions(profiles)

    if notes:
        report.register_spread = max(note.pitch for note in notes) - min(note.pitch for note in notes)
        beats_per_bar = project.beats_per_bar or 4
        last_beat = max(note.end for note in notes)
        total_bars = int(np.ceil(last_beat / beats_per_bar))
        report.density_curve, report.energy_curve = _per_bar(project, notes, total_bars)
        report.empty_bars = [index + 1 for index, value in enumerate(report.density_curve)
                             if value <= 0]
        report.repetition = _repetition(notes, beats_per_bar)

    if sections_from_regions:
        report.sections = _sections_from_regions(project, notes)
    if not report.sections:
        report.sections = _infer_sections(project, notes)
    return report
