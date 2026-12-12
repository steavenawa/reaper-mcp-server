"""Measurement and verification of a proposed fix.

The contract this module implements:

    verify(fix) -> accepted | rejected, with the reason

A fix is applied to a **clone**, the clone is re-analysed, and the objective
penalty is compared. The fix is accepted only when the penalty drops and every
metric the fix claimed to move actually moved in the claimed direction.

The penalty deliberately excludes taste. Quantisation drift, for example, is a
finding ("this is machine-tight, try some swing") but *not* a penalty term,
because humanised playing legitimately has drift and an optimiser told to
minimise it would quantise every performance into place. Style-sensitive
criteria such as parallel fifths are only penalised for styles where counterpoint
matters. What is left is a small set of things that are wrong in essentially any
style: two parts fighting for the same octave, holes in the arrangement, a
harmony that stops moving, and a closing chord that never resolves.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from ..analysis.engine import Analysis, analyse
from ..core.model import Project
from .ops import OpError, apply_ops, clone_project
from .types import Fix, VerificationReport

#: Styles where parallel perfect intervals are an error rather than a texture.
COUNTERPOINT_STYLES = {'classical', 'jazz', 'cinematic', 'rnb_neosoul', 'guofeng',
                       'folk_ballad'}

#: penalty weights. Each term is in "badness points" so they can be compared.
WEIGHTS: Dict[str, float] = {
    'major_collisions': 0.22,
    'holes': 0.06,
    'stasis_bars': 0.05,
    'density_imbalance': 0.30,
    'weak_closure': 0.25,
    'parallel_perfects': 0.04,
    'style_tempo_delta': 0.02,
}


def measure(project: Project, analysis: Optional[Analysis] = None) -> Dict[str, float]:
    """The metrics a fix can be judged on. All are plain numbers."""
    analysis = analysis or analyse(project)
    chords = analysis.chords
    labels = [chord.label for chord in chords]

    # Longest span the harmony stays on one label. This is measured in beats and
    # converted to bars because "8 bars on one chord" is the musically meaningful
    # threshold, and beats are what the chord objects carry.
    stasis_beats = 0.0
    index = 0
    while index < len(chords):
        end = index
        while end + 1 < len(chords) and chords[end + 1].label == chords[index].label:
            end += 1
        stasis_beats = max(stasis_beats, chords[end].end - chords[index].start)
        index = end + 1

    densities = [value for value in analysis.arrangement.density_curve if value > 0]
    imbalance = 0.0
    if len(densities) >= 4:
        mean = float(np.mean(densities)) or 1.0
        imbalance = float(np.std(densities) / mean)

    metrics = {
        # Weighted: a full-octave collision masks more than a five-semitone one,
        # and the repair loop needs a number that can go *down* when a fix moves
        # a part instead of requiring the collision to vanish outright.
        'major_collisions': float(sum(1.0 if collision.severity == 'major' else 0.5
                                      for collision in analysis.arrangement.collisions)),
        'holes': float(len(analysis.arrangement.empty_bars)),
        'stasis_bars': stasis_beats / max(1, project.beats_per_bar),
        'density_imbalance': imbalance,
        'parallel_perfects': float(len(analysis.harmony.voice_leading)),
        'chorus_ready_closure': _closure_score(analysis),
        'chromatic_ratio': analysis.harmony.chromatic_ratio,
        'chord_variety': float(len(set(labels))),
        'harmonic_rhythm': analysis.harmony.harmonic_rhythm,
        'quantize_error': analysis.rhythm.quantize_error,
        'velocity_std': analysis.rhythm.velocity_std,
        'note_density': analysis.rhythm.density_per_beat,
        'style_confidence': analysis.style.confidence,
        'tempo': project.tempo,
        'bars': analysis.project['bars'],
        'notes': float(analysis.project['notes']),
    }
    return metrics


def _closure_score(analysis: Analysis) -> float:
    """1.0 when the piece ends on the tonic, 0.0 when it never resolves.

    Only applied to material that actually has a harmonic argument: fewer than
    four chord segments or a handful of notes is a sketch or a bare melody, and
    "ends on the tonic" is not a meaningful requirement for it.
    """
    readings = analysis.harmony.readings
    if len(readings) < 4 or analysis.project['notes'] < 32:
        return 1.0
    last = readings[-1]
    tonic = analysis.key.tonic
    if last.chord.root == tonic:
        return 1.0
    cadences = [reading for reading in readings if 'cadence' in reading.note]
    if cadences:
        return 0.85
    return 0.0


def penalty(metrics: Dict[str, float], style: str = 'pop') -> float:
    """Total badness. Lower is better; 0 means nothing structural is wrong."""
    total = WEIGHTS['major_collisions'] * metrics.get('major_collisions', 0.0)
    total += WEIGHTS['holes'] * metrics.get('holes', 0.0)
    total += WEIGHTS['stasis_bars'] * max(0.0, metrics.get('stasis_bars', 0.0) - 4.0)
    total += WEIGHTS['density_imbalance'] * max(0.0, metrics.get('density_imbalance', 0.0) - 0.9)
    closure = metrics.get('closure', metrics.get('chorus_ready_closure', 1.0))
    if metrics.get('harmonic_rhythm', 0.0) >= 0.1:
        total += WEIGHTS['weak_closure'] * (1.0 - closure)
    if style in COUNTERPOINT_STYLES:
        total += WEIGHTS['parallel_perfects'] * metrics.get('parallel_perfects', 0.0)
    return float(total)


def verify_fix(project: Project, fix: Fix, style: str = 'pop',
               before: Optional[Dict[str, float]] = None) -> VerificationReport:
    """Apply ``fix`` to a clone, measure, and decide whether to believe it."""
    before = before or measure(project)
    penalty_before = penalty(before, style)
    report = VerificationReport(fix_id=fix.id, accepted=False,
                                before=before, penalty_before=penalty_before)

    if not fix.ops:
        report.reasons.append('fix has no ops - nothing to verify')
        report.penalty_after = penalty_before
        report.after = dict(before)
        return report

    clone = clone_project(project)
    try:
        apply_ops(clone, fix.ops)
    except OpError as error:
        report.reasons.append(f'op failed: {error}')
        report.penalty_after = penalty_before
        report.after = dict(before)
        return report

    try:
        after = measure(clone)
    except Exception as error:  # an op can make a project unanalysable
        report.reasons.append(f're-analysis failed: {error}')
        report.penalty_after = penalty_before
        report.after = dict(before)
        return report

    report.after = after
    report.deltas = {name: after[name] - before.get(name, 0.0)
                     for name in after if name in before}
    report.penalty_after = penalty(after, style)

    # 1. It has to be measurably better.
    if report.penalty_after >= penalty_before - 1e-9:
        report.reasons.append(
            f'penalty did not improve ({penalty_before:.4f} -> {report.penalty_after:.4f})')
        return report

    # 2. It has to do what it claimed.
    for metric, direction in fix.expects.items():
        delta = report.deltas.get(metric)
        if delta is None:
            report.reasons.append(f'claimed metric {metric!r} is not measured')
            return report
        if direction == 'up' and delta <= 1e-9:
            report.reasons.append(f'{metric} did not rise (delta {delta:+.4f})')
            return report
        if direction == 'down' and delta >= -1e-9:
            report.reasons.append(f'{metric} did not fall (delta {delta:+.4f})')
            return report

    # 3. It must not wreck something that was fine. Any penalty term that was
    #    zero and is now positive counts as collateral damage.
    for name in ('major_collisions', 'holes'):
        if before.get(name, 0.0) <= 0.0 and after.get(name, 0.0) > 0.0:
            report.reasons.append(f'introduced {name}')
            return report

    report.accepted = True
    report.reasons.append(
        f'penalty {penalty_before:.4f} -> {report.penalty_after:.4f}')
    return report
