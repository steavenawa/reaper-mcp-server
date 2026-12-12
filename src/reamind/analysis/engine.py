"""The analysis pipeline: one pass over a project, everything a critic needs.

Order matters and is deliberate - the key first (because chords use it as a
prior and the critic needs a key to speak in roman numerals), then chords, then
harmony, then rhythm/style/arrangement, which all consume note arrays.

Every stage is timed. Those timings are not decoration: "fast enough to sit in a
feedback loop" is a product requirement here, so the report carries its own
cost and the benchmark asserts on it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from ..core.model import Note, Project
from ..theory.chords import Chord, ChordDetector, chord_histogram, progression
from ..theory.harmony import HarmonyReport, analyse_harmony
from ..theory.keys import KeyEstimate, chroma_from_notes, detect_key
from ..theory.rhythm import (RhythmStats, analyse_rhythm, detect_backbeat,
                             detect_four_on_floor, split_drum_roles)
from .arrangement import ArrangementReport, analyse_arrangement
from .style import StyleReport, classify

#: Chord qualities that count as "extended" harmony for the style features.
EXTENDED = {'7', 'maj7', 'm7', 'dim7', 'm7b5', 'mMaj7', '9', 'maj9', 'm9',
            '11', '13', 'm11', 'm13', '7b9', '7#9', '7#11', '69', 'maj7#11'}


@dataclass
class Analysis:
    project: dict
    key: KeyEstimate
    chords: List[Chord]
    harmony: HarmonyReport
    rhythm: RhythmStats
    style: StyleReport
    arrangement: ArrangementReport
    track_roles: Dict[int, str] = field(default_factory=dict)
    chord_histogram: Dict[str, float] = field(default_factory=dict)
    timing_ms: Dict[str, float] = field(default_factory=dict)

    # -- presentation ---------------------------------------------------

    def to_dict(self, include_chords: bool = True) -> dict:
        payload = {
            'project': self.project,
            'key': self.key.to_dict(),
            'harmony': self.harmony.to_dict(),
            'rhythm': self.rhythm.to_dict(),
            'style': self.style.to_dict(),
            'arrangement': self.arrangement.to_dict(),
            'chord_histogram': {name: round(value, 2)
                                for name, value in self.chord_histogram.items()},
            'timing_ms': {name: round(value, 2) for name, value in self.timing_ms.items()},
        }
        if not include_chords:
            payload['harmony'].pop('chords', None)
        return payload

    def brief(self) -> str:
        """Compact text for an LLM prompt - no JSON, no noise."""
        key = self.key
        source = 'REAPER' if key.source == 'reaper' else 'inferred'
        lines = [
            f'project: {self.project["name"]} | {self.project["tempo"]} BPM | '
            f'{self.project["time_signature"]} | {self.project["bars"]} bars | '
            f'{self.project["midi_tracks"]} MIDI tracks, {self.project["notes"]} notes',
            f'key: {key.label} (source: {source}, confidence {key.confidence:.2f})',
            f'progression: {" - ".join(self.harmony.progression[:16]) or "(no chords)"}',
            f'harmony: harmonic rhythm {self.harmony.harmonic_rhythm:.2f} chords/bar, '
            f'chromatic {self.harmony.chromatic_ratio:.0%}',
        ]
        if self.harmony.cadences:
            lines.append('cadences: ' + '; '.join(self.harmony.cadences[:4]))
        if self.harmony.borrowed:
            lines.append('borrowed: ' + ', '.join(self.harmony.borrowed[:6]))
        if self.harmony.voice_leading:
            lines.append(f'voice-leading issues: {len(self.harmony.voice_leading)}')
        lines.append(
            f'rhythm: {self.rhythm.density_per_beat:.2f} notes/beat, '
            f'syncopation {self.rhythm.syncopation:.2f}, '
            f'swing {self.rhythm.swing_ratio:.2f} (conf {self.rhythm.swing_confidence:.2f}), '
            f'quantise drift {self.rhythm.quantize_error:.3f} beats')
        lines.append(f'style: {self.style.sentence()}')
        if self.style.alternatives:
            lines.append('style runners-up: ' + ', '.join(
                f'{alt.style} {alt.score:.2f}' for alt in self.style.alternatives[:2]))
        if self.arrangement.collisions:
            worst = self.arrangement.collisions[0]
            lines.append(f'register collision: {worst.name_a} vs {worst.name_b} '
                         f'({worst.register_overlap} semitones, '
                         f'{worst.overlap_ratio:.0%} overlap, {worst.severity})')
        return '\n'.join(lines)


def resolve_key(project: Project, notes: Sequence[Note],
                override: Optional[KeyEstimate] = None) -> KeyEstimate:
    """REAPER first, then an explicit override, then inference."""
    signature = project.key_signature
    if signature is not None and not getattr(signature, 'is_default', False):
        root = getattr(signature, 'root', -1)
        mode = getattr(signature, 'mode', '')
        if root >= 0 and mode:
            return KeyEstimate(tonic=root, mode=mode, confidence=1.0,
                               correlation=1.0, source='reaper')
    if override is not None:
        override.source = 'reaper' if getattr(override, 'source', '') else 'inferred'
        return override
    chroma = chroma_from_notes(notes)
    estimate = detect_key(chroma)
    estimate.source = 'inferred'
    return estimate


def analyse(project: Project, key_override: Optional[KeyEstimate] = None,
            detector: Optional[ChordDetector] = None,
            notes: Optional[Sequence[Note]] = None) -> Analysis:
    timings: Dict[str, float] = {}
    notes = list(notes if notes is not None else project.notes)

    started = time.perf_counter()
    key = resolve_key(project, notes, key_override)
    timings['key'] = (time.perf_counter() - started) * 1000.0

    started = time.perf_counter()
    detector = detector or ChordDetector()
    chords = detector.detect(notes, key=key)
    timings['chords'] = (time.perf_counter() - started) * 1000.0

    started = time.perf_counter()
    harmony = analyse_harmony(chords, key, notes, project.beats_per_bar or 4)
    timings['harmony'] = (time.perf_counter() - started) * 1000.0

    started = time.perf_counter()
    rhythm = analyse_rhythm(notes, project.beats_per_bar or 4)
    timings['rhythm'] = (time.perf_counter() - started) * 1000.0

    started = time.perf_counter()
    arrangement = analyse_arrangement(project, notes)
    timings['arrangement'] = (time.perf_counter() - started) * 1000.0

    started = time.perf_counter()
    features = style_features(project, notes, chords, harmony, rhythm, arrangement)
    style = classify(features)
    timings['style'] = (time.perf_counter() - started) * 1000.0

    roles = {track.index: track.role_guess() for track in project.tracks if track.parts}
    timings['total'] = sum(value for name, value in timings.items() if name != 'total')

    return Analysis(
        project=project.summary(),
        key=key,
        chords=chords,
        harmony=harmony,
        rhythm=rhythm,
        style=style,
        arrangement=arrangement,
        track_roles=roles,
        chord_histogram=chord_histogram(chords),
        timing_ms=timings,
    )


def style_features(project: Project, notes: Sequence[Note], chords: Sequence[Chord],
                   harmony: HarmonyReport, rhythm: RhythmStats,
                   arrangement: ArrangementReport) -> Dict[str, float]:
    """The named feature vector the style prototypes are scored against."""
    beats_per_bar = project.beats_per_bar or 4
    drums = split_drum_roles(project.tracks)
    kick = drums.get('kick', [])
    snare = drums.get('snare', [])
    drum_tracks = sum(1 for track in project.tracks
                      if track.role_guess() in ('kick', 'snare', 'hat', 'drums', 'perc'))
    bass_tracks = sum(1 for track in project.tracks if track.role_guess() == 'bass')

    total_beats = sum(chord.duration for chord in chords) or 1.0
    extended = sum(chord.duration for chord in chords if chord.quality in EXTENDED)
    from .style import ETHNIC_INSTRUMENTS

    ethnic = 0.0
    for track in project.tracks:
        haystack = f'{track.name} {track.instrument} {" ".join(track.fx)}'.lower()
        if any(needle in haystack for needle in ETHNIC_INSTRUMENTS):
            ethnic = 1.0
            break
    return {
        'tempo': project.tempo,
        'note_density': rhythm.density_per_beat,
        'chord_changes_per_bar': harmony.harmonic_rhythm,
        'chromatic_ratio': harmony.chromatic_ratio,
        'syncopation': rhythm.syncopation,
        'swing': rhythm.swing_ratio,
        'seven_plus_ratio': extended / total_beats,
        'pentatonic_ratio': _pentatonic_share(notes, project),
        'legato_ratio': rhythm.legato_ratio,
        'velocity_dynamics': rhythm.velocity_std,
        'register_spread': float(arrangement.register_spread or 0),
        'four_on_floor': detect_four_on_floor(kick, beats_per_bar),
        'backbeat': detect_backbeat(snare, beats_per_bar),
        'repetition': arrangement.repetition,
        'drum_presence': 1.0 if drum_tracks else 0.0,
        'bass_presence': 1.0 if bass_tracks else 0.0,
        'harmonic_rhythm_static': max(0.0, 1.0 - min(1.0, harmony.harmonic_rhythm / 2.0)),
        'ethnic_presence': ethnic,
    }


def _pentatonic_share(notes: Sequence[Note], project: Project) -> float:
    """Share of sounding time on a pentatonic collection.

    Scored against whichever pentatonic best fits, then attenuated by how many
    distinct pitch classes the material actually uses. Without that gate a plain
    major triad scores 1.0 (every triad tone is in the pentatonic) and every
    three-note pad gets labelled 国风.
    """
    if not notes:
        return 0.0
    from ..theory.scales import scale_pcs

    chroma = chroma_from_notes(notes)
    total = float(chroma.sum()) or 1.0
    best = 0.0
    for tonic in range(12):
        for mode in ('major_pentatonic', 'minor_pentatonic'):
            best = max(best, float(chroma[scale_pcs(tonic, mode)].sum()) / total)
    distinct = int((chroma > 0).sum())
    coverage = min(1.0, distinct / 5.0)
    return best * coverage
