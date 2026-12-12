"""The rule-based critic: what is measurably wrong, and the edit that would address it.

Every rule reports **evidence** (the number that triggered it) and a **location**
(where in beats/tracks). That is what makes the output usable as LLM context:
the model is not told "improve the mix", it is told "track 4 and track 7 share
20 semitones for 100% of their overlap".

Fixes are attached only where a mechanical edit can plausibly help. Rules whose
advice is aesthetic (add swing, write a counter-melody) still produce findings
but no executable fix: whether to act on aesthetic advice stays with the model.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence

import numpy as np

from ..analysis.engine import Analysis
from ..analysis.style import style_playbook
from ..core.model import Project
from ..theory.pitch import pc_name
from ..theory.scales import CHORD_SHAPES, scale_pcs
from .types import Finding, Fix, Op
from .verify import measure, penalty


def _diatonic_alternatives(analysis: Analysis) -> List[str]:
    """Chord labels that fit the key, used when a fix must add motion."""
    from ..theory.keys import diatonic_chords

    return diatonic_chords(analysis.key.tonic, 'major' if analysis.key.mode == 'major'
                           else 'minor')


def critique(analysis: Analysis, project: Project,
             extra: Optional[Sequence[Finding]] = None) -> List[Finding]:
    """All findings for one analysis, worst first."""
    findings: List[Finding] = []
    findings.extend(_register_collisions(analysis, project))
    findings.extend(_harmony_rules(analysis, project))
    findings.extend(_rhythm_rules(analysis, project))
    findings.extend(_arrangement_rules(analysis, project))
    findings.extend(_style_rules(analysis, project))
    findings.extend(_melody_rules(analysis, project))
    if extra:
        findings.extend(extra)
    findings.sort(key=lambda finding: -finding.rank)
    return findings


# -- mixing / space ------------------------------------------------------


def _register_collisions(analysis: Analysis, project: Project) -> List[Finding]:
    out: List[Finding] = []
    for collision in analysis.arrangement.collisions:
        # A five-semitone overlap is real masking even when it is not as severe
        # as a full-octave one; dropping those meant most projects reported
        # "no collisions" while two pads sat on top of each other.
        range_text = collision.to_dict()['register_overlap_semitones']
        fixes: List[Fix] = []
        for label, track, octaves in (
            (f'move {collision.name_b} up an octave', collision.track_b, 1),
            (f'move {collision.name_b} down an octave', collision.track_b, -1),
            (f'move {collision.name_a} up an octave', collision.track_a, 1),
            (f'move {collision.name_a} down an octave', collision.track_a, -1),
        ):
            fixes.append(Fix(
                id=f'collision_{collision.track_a}_{collision.track_b}_{track}_{octaves}',
                label=label,
                ops=[Op('octave', {'track': track, 'octaves': octaves})],
                expects={'major_collisions': 'down'},
                risk='medium',
                rationale=(f'separating {collision.name_a} and {collision.name_b} '
                           f'in register removes their masking'),))
        out.append(Finding(
            code='MIX.REGISTER_COLLISION',
            category='mix',
            severity=collision.severity,
            title=f'{collision.name_a} and {collision.name_b} share '
                  f'{range_text} semitones',
            detail=(f'{collision.name_a} and {collision.name_b} overlap for '
                    f'{collision.overlap_ratio:.0%} of their playing time in the '
                    f'same register. Two parts in one octave mask each other before '
                    f'any EQ is applied.'),
            evidence={'register_overlap_semitones': range_text,
                      'time_overlap_ratio': round(collision.overlap_ratio, 3),
                      'severity': collision.severity,
                      'tracks': [collision.name_a, collision.name_b]},
            location={'tracks': [collision.track_a, collision.track_b]},
            fixes=fixes,
        ))
    return out


# -- harmony -------------------------------------------------------------


def _harmony_rules(analysis: Analysis, project: Project) -> List[Finding]:
    out: List[Finding] = []
    readings = analysis.harmony.readings
    if not readings:
        return out

    metrics = measure(project, analysis)
    stasis = metrics.get('stasis_bars', 0.0)
    if stasis > 8 and analysis.harmony.harmonic_rhythm < 0.3:
        # Find the actual span of the repeated chord.
        start_beat, end_beat, label = _longest_static_span(analysis)
        alternative = _pick_alternative(analysis, label)
        fixes: List[Fix] = []
        if alternative and end_beat > start_beat:
            mid = (start_beat + end_beat) / 2.0
            fixes.append(Fix(
                id='stasis_insert_contrast',
                label=f'change the second half to {alternative}',
                ops=[Op('replace_chord', {
                    'track': _chord_tracks(project), 'start': mid, 'end': end_beat,
                    'root': _root_of(alternative), 'quality': _quality_of(alternative),
                })],
                expects={'stasis_bars': 'down'},
                risk='medium',
                rationale=(f'{label} holds for {stasis:.0f} bars; one chord change '
                           f'restores motion'),))
        out.append(Finding(
            code='HARM.STATIC',
            category='harmony',
            severity='major' if stasis > 12 else 'minor',
            title=f'{label} holds for {stasis:.0f} bars without a change',
            detail=(f'The harmony sits on {label} for {stasis:.0f} bars. Static harmony '
                    f'is a valid choice (vamps, techno), but with a harmonic rhythm of '
                    f'{analysis.harmony.harmonic_rhythm:.2f} chords/bar it reads as '
                    f'unintentional rather than as a drone.'),
            evidence={'stasis_bars': round(stasis, 2),
                      'harmonic_rhythm': round(analysis.harmony.harmonic_rhythm, 3),
                      'chord': label},
            location={'start_beat': round(start_beat, 2), 'end_beat': round(end_beat, 2)},
            fixes=fixes,
        ))

    closure = metrics.get('chorus_ready_closure', 1.0)
    if closure < 0.5 and analysis.harmony.harmonic_rhythm >= 0.1 and len(readings) >= 4:
        last = readings[-1]
        tonic = analysis.key.tonic
        fixes = [Fix(
            id='close_on_tonic',
            label=f'end on the tonic ({pc_name(tonic)}) instead of {last.chord.label}',
            ops=[Op('replace_chord', {
                'track': _chord_tracks(project),
                'start': round(last.chord.start, 4), 'end': round(last.chord.end, 4),
                'root': tonic,
                'quality': 'min' if 'minor' in analysis.key.mode else 'maj',
            })],
            expects={'chorus_ready_closure': 'up'},
            risk='medium',
            rationale='the arrangement never resolves; landing on the tonic gives the '
                      'listener a target',)]
        out.append(Finding(
            code='HARM.WEAK_CLOSURE',
            category='harmony',
            severity='minor',
            title=f'ends on {last.chord.label}, not the tonic',
            detail=(f'The last chord is {last.chord.label} in the key of '
                    f'{analysis.key.label}. Functional material that never lands on the '
                    f'tonic sounds like an unfinished loop rather than an ending.'),
            evidence={'last_chord': last.chord.label, 'roman': last.roman,
                      'key': analysis.key.label},
            location={'start_beat': round(last.chord.start, 2),
                      'end_beat': round(last.chord.end, 2)},
            fixes=fixes,
        ))

    if analysis.harmony.voice_leading and analysis.style.primary.style in (
            'classical', 'jazz', 'cinematic', 'rnb_neosoul', 'guofeng', 'folk_ballad'):
        first = analysis.harmony.voice_leading[0]
        out.append(Finding(
            code='HARM.PARALLEL_PERFECT',
            category='harmony',
            severity='minor',
            title=f'{len(analysis.harmony.voice_leading)} parallel perfect interval(s)',
            detail=(f'{first.detail}. In this style parallel fifths/octaves between the '
                    f'outer voices read as a mistake rather than as a texture.'),
            evidence={'count': len(analysis.harmony.voice_leading),
                      'style': analysis.style.primary.style},
            location={'start_beat': round(first.from_beat, 2),
                      'end_beat': round(first.to_beat, 2)},
            fixes=[],
        ))

    if analysis.harmony.secondary:
        out.append(Finding(
            code='HARM.SECONDARY_DOMINANT',
            category='harmony',
            severity='info',
            title=f'{len(analysis.harmony.secondary)} secondary dominant(s)',
            detail=('Secondary dominants tonicise another degree. They are a colour '
                    'device; too many of them and the key stops being audible.'),
            evidence={'chords': analysis.harmony.secondary[:8],
                      'ratio': round(len(analysis.harmony.secondary) / len(readings), 3)},
            fixes=[],
        ))
    return out


def _longest_static_span(analysis: Analysis):
    chords = analysis.chords
    best = (0.0, 0.0, '')
    index = 0
    while index < len(chords):
        span_end = index
        while span_end + 1 < len(chords) and chords[span_end + 1].label == chords[index].label:
            span_end += 1
        span = chords[span_end].end - chords[index].start
        if span > best[1] - best[0]:
            best = (chords[index].start, chords[span_end].end, chords[index].label)
        index = span_end + 1
    return best


def _chord_track(project: Project) -> int:
    """The track that most likely carries the harmony."""
    tracks = _chord_tracks(project)
    return tracks[0] if tracks else 0


def _chord_tracks(project: Project) -> List[int]:
    """Every polyphonic track, most polyphonic first.

    A chord substitution has to land on *all* the tracks that state the chord:
    rewriting only the pad left the keys track playing the old harmony under the
    new one, and the verifier correctly refused the result.
    """
    scored = []
    for track in project.tracks:
        notes = track.notes
        if not notes:
            continue
        starts: Dict[float, int] = {}
        for note in notes:
            key = round(note.start, 3)
            starts[key] = starts.get(key, 0) + 1
        polyphony = sum(1 for value in starts.values() if value >= 3)
        if polyphony:
            scored.append((polyphony, track.index))
    scored.sort(reverse=True)
    return [index for _, index in scored] or [0]


def _pick_alternative(analysis: Analysis, current_label: str) -> Optional[str]:
    options = _diatonic_alternatives(analysis)
    for option in options:
        if option != current_label:
            return option
    return None


def _root_of(label: str) -> int:
    from ..theory.pitch import name_to_pc

    return name_to_pc(label[:2] if len(label) > 1 and label[1] in '#b' else label[:1])


def _quality_of(label: str) -> str:
    head = 2 if len(label) > 1 and label[1] in '#b' else 1
    suffix = label[head:]
    mapping = {'': 'maj', 'm': 'min', 'dim': 'dim', 'aug': 'aug', '7': '7',
               'maj7': 'maj7', 'm7': 'm7', 'sus2': 'sus2', 'sus4': 'sus4'}
    return mapping.get(suffix, 'maj')


def labels(analysis: Analysis) -> List[str]:
    return [chord.label for chord in analysis.chords]


# -- rhythm --------------------------------------------------------------


def _rhythm_rules(analysis: Analysis, project: Project) -> List[Finding]:
    out: List[Finding] = []
    rhythm = analysis.rhythm
    if rhythm.onset_count < 32:
        return out

    if rhythm.quantize_error < 0.003 and rhythm.onset_count > 200:
        out.append(Finding(
            code='RHYM.MACHINE_GRID',
            category='rhythm',
            severity='info',
            title='every onset sits exactly on the grid',
            detail=(f'Mean distance from the 1/16 grid is {rhythm.quantize_error:.4f} '
                    f'beats. Perfectly locked material sounds programmed; a few ms of '
                    f'drift is what makes it breathe.'),
            evidence={'quantize_error_beats': round(rhythm.quantize_error, 5),
                      'onsets': rhythm.onset_count},
            fixes=[Fix(
                id='humanize_grid',
                label='humanise timing slightly (±10 ms)',
                ops=[Op('humanize', {'amount': 0.012, 'velocity': 4})],
                expects={'quantize_error': 'up'},
                risk='low',
                rationale='adds a small, deterministic timing spread',
            )],
        ))

    if rhythm.velocity_std < 3.0:
        out.append(Finding(
            code='RHYM.FLAT_DYNAMICS',
            category='rhythm',
            severity='minor',
            title=f'velocity is flat (σ {rhythm.velocity_std:.1f})',
            detail=('Nearly every note has the same velocity. On a MIDI part that is '
                    'the main reason it sounds stiff, and it is the cheapest thing to '
                    'fix - accents on strong beats, less on weak ones.'),
            evidence={'velocity_std': round(rhythm.velocity_std, 2),
                      'mean': round(rhythm.velocity_mean, 1)},
            fixes=[Fix(
                id='accent_velocity',
                label='vary velocity with metrical position',
                ops=[Op('humanize', {'amount': 0.0, 'velocity': 7})],
                expects={'velocity_std': 'up'},
                risk='low',
                rationale='accents follow the metrical grid instead of a constant',)],
        ))

    if 0.55 < rhythm.swing_ratio < 0.62 and rhythm.swing_confidence > 0.6:
        out.append(Finding(
            code='RHYM.AMBIGUOUS_SWING',
            category='rhythm',
            severity='minor',
            title=f'swing sits at {rhythm.swing_ratio:.2f} - neither straight nor swung',
            detail=('Off-beat eighths land between 0.5 (straight) and 0.66 (triplet '
                    'swing). That zone sounds like a timing error rather than a feel, '
                    'unless it is deliberate.'),
            evidence={'swing_ratio': round(rhythm.swing_ratio, 3),
                      'confidence': round(rhythm.swing_confidence, 3)},
            fixes=[Fix(
                id='swing_to_triplets',
                label='snap off-beats to triplet swing (0.667)',
                ops=[Op('quantize', {'grid': 1 / 3, 'strength': 0.85})],
                expects={'swing_ratio': 'up'},
                risk='low',
                rationale='commits to a swing feel instead of an ambiguous one',)],
        ))
    return out


# -- arrangement ---------------------------------------------------------


def _arrangement_rules(analysis: Analysis, project: Project) -> List[Finding]:
    out: List[Finding] = []
    arrangement = analysis.arrangement
    if arrangement.empty_bars and analysis.project['bars'] > 8:
        gaps = arrangement.empty_bars
        out.append(Finding(
            code='ARR.HOLE',
            category='arrangement',
            severity='minor',
            title=f'{len(gaps)} empty bar(s) inside the arrangement',
            detail=('Bars with no notes at all: ' +
                    ', '.join(str(bar) for bar in gaps[:12]) +
                    '. Silent bars inside a section usually mean a part was forgotten '
                    'or a copy-paste stopped short.'),
            evidence={'empty_bars': gaps[:24], 'count': len(gaps)},
            location={'bars': gaps[:12]},
            fixes=[],
        ))

    curve = arrangement.energy_curve
    if len(curve) >= 16:
        mean = float(np.mean(curve)) or 1.0
        variation = float(np.std(curve) / mean)
        if variation < 0.15:
            out.append(Finding(
                code='ARR.NO_CONTRAST',
                category='arrangement',
                severity='minor',
                title=f'energy is nearly flat across {len(curve)} bars',
                detail=(f'The per-bar energy curve varies by only {variation:.2f}. '
                        f'Listeners use dynamics and density to locate sections; '
                        f'without contrast the structure disappears.'),
                evidence={'energy_variation': round(variation, 3),
                          'bars': len(curve)},
                fixes=[],
            ))
    return out


# -- style ---------------------------------------------------------------


def _style_rules(analysis: Analysis, project: Project) -> List[Finding]:
    out: List[Finding] = []
    style = analysis.style.primary.style
    book = style_playbook(style)
    low, high = book['bpm']
    tempo = project.tempo
    if tempo < low * 0.8 or tempo > high * 1.2:
        out.append(Finding(
            code='STYLE.TEMPO_OFF',
            category='style',
            severity='minor' if analysis.style.confidence > 0.35 else 'info',
            title=f'{tempo:.0f} BPM is outside the usual {style} range ({low}-{high})',
            detail=(f'The material reads as {style} at '
                    f'{analysis.style.confidence:.0%} confidence, but the tempo sits '
                    f'outside that style\'s working range. Either the tempo or the '
                    f'style call is off.'),
            evidence={'tempo': tempo, 'style': style,
                      'style_range': [low, high],
                      'confidence': round(analysis.style.confidence, 3)},
            fixes=[Fix(
                id='tempo_to_style',
                label=f'move tempo to {low if tempo < low else high} BPM',
                ops=[Op('set_tempo', {'bpm': float(low if tempo < low else high)})],
                expects={'style_confidence': 'up'},
                risk='medium',
                rationale='aligns the tempo with the style the material already reads as',
            )],
        ))

    low_h, high_h = book['chord_changes_per_bar']
    rate = analysis.harmony.harmonic_rhythm
    if low_h > 0 and (rate < low_h * 0.5 or rate > high_h * 2.0):
        out.append(Finding(
            code='STYLE.HARMONIC_RHYTHM',
            category='style',
            severity='info',
            title=f'{rate:.2f} chords/bar is off the {style} norm '
                  f'({low_h}-{high_h})',
            detail=('Harmonic rhythm is one of the strongest style signals; the rest '
                    'of the material reads as this style, so the chord rate is the part '
                    'that does not match.'),
            evidence={'harmonic_rhythm': round(rate, 3),
                      'style_range': [low_h, high_h]},
            fixes=[],
        ))

    if analysis.harmony.borrowed:
        ratio = len(analysis.harmony.borrowed) / max(1, len(analysis.harmony.readings))
        if ratio > 0.35:
            out.append(Finding(
                code='HARM.BORROWED_HEAVY',
                category='harmony',
                severity='minor',
                title=f'{ratio:.0%} of chords are borrowed from the parallel mode',
                detail=('Mode mixture is a colour, but at this density the listener '
                        'loses the home key.'),
                evidence={'ratio': round(ratio, 3),
                          'chords': analysis.harmony.borrowed[:8]},
                fixes=[],
            ))
    return out


# -- melody --------------------------------------------------------------


def _melody_rules(analysis: Analysis, project: Project) -> List[Finding]:
    out: List[Finding] = []
    for track in project.tracks:
        notes = track.notes
        if not notes or track.role_guess() not in ('lead', 'vocal', 'melody'):
            continue
        pitches = [note.pitch for note in notes]
        span = max(pitches) - min(pitches)
        if span <= 26:
            continue
        out.append(Finding(
            code='MEL.WIDE_RANGE',
            category='melody',
            severity='minor',
            title=f'{track.name} spans {span} semitones',
            detail=(f'{track.name} covers {pc_name(min(pitches))}-{pc_name(max(pitches))}. '
                    f'A melody that wide is hard to sing and tends to lose its shape; '
                    f'the usual fix is to fold the extremes back into the octave.'),
            evidence={'span_semitones': span,
                      'low': pc_name(min(pitches)), 'high': pc_name(max(pitches))},
            location={'tracks': [track.index]},
            fixes=[Fix(
                id=f'melody_fold_{track.index}',
                label='fold notes above the 12th down an octave',
                ops=[Op('transpose', {'track': track.index, 'semitones': -12})],
                expects={'melodic_span': 'down'},
                risk='medium',
                rationale='keeps the contour but returns the extreme notes to the range',)],
        ))
    return out


