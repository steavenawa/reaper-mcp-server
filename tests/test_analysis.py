"""Analysis pipeline, style classification, critic rules and the edit loop."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as F  # noqa: E402

from reamind.analysis.engine import analyse  # noqa: E402
from reamind.analysis.style import classify  # noqa: E402
from reamind.core.model import Note, Part, Project, TempoMap, Track  # noqa: E402
from reamind.critic import feedback  # noqa: E402
from reamind.critic.rules import critique  # noqa: E402
from reamind.critic.verify import measure, penalty  # noqa: E402


def _codes(findings):
    return {finding.code for finding in findings}


def test_analysis_reports_its_own_cost() -> None:
    analysis = analyse(F.progression_project())
    assert analysis.timing_ms['total'] > 0
    assert analysis.timing_ms['total'] < 5000
    assert analysis.project['notes'] > 0


def test_register_collision_detected_and_weighted() -> None:
    analysis = analyse(F.collision_project())
    assert analysis.arrangement.collisions
    metrics = measure(F.collision_project(), analysis)
    assert metrics['major_collisions'] > 0
    findings = critique(analysis, F.collision_project())
    assert 'MIX.REGISTER_COLLISION' in _codes(findings)


def test_register_collision_absent_in_separated_arrangement() -> None:
    project = F.collision_project()
    # Move the lead well above the pad: the collision must disappear.
    for part in project.tracks[1].parts:
        for note in part.notes:
            note.pitch += 24
    analysis = analyse(project)
    assert not analysis.arrangement.collisions


def test_static_harmony_detected() -> None:
    project = F.static_harmony_project()
    analysis = analyse(project)
    metrics = measure(project, analysis)
    assert metrics['stasis_bars'] > 8
    codes = _codes(critique(analysis, project))
    assert 'HARM.STATIC' in codes


def test_hole_detected() -> None:
    project = F.holey_project()
    analysis = analyse(project)
    assert analysis.arrangement.empty_bars
    assert 'ARR.HOLE' in _codes(critique(analysis, project))


def test_weak_closure_detected() -> None:
    project = F.unresolved_project()
    analysis = analyse(project)
    metrics = measure(project, analysis)
    assert metrics['chorus_ready_closure'] < 0.5


def test_preview_does_not_mutate() -> None:
    project = F.collision_project()
    before = project.note_count
    pitches = [note.pitch for note in project.tracks[1].notes]
    result = feedback.preview(project, [{'kind': 'octave',
                                         'params': {'track': 1, 'octaves': -1}}])
    assert result.ok
    assert project.note_count == before
    assert [note.pitch for note in project.tracks[1].notes] == pitches


def test_preview_reports_the_right_direction() -> None:
    project = F.collision_project()
    result = feedback.preview(project, [{'kind': 'octave',
                                         'params': {'track': 1, 'octaves': -1}}])
    assert result.deltas['major_collisions'] < 0


def test_preview_warns_when_an_edit_makes_things_worse() -> None:
    project = F.collision_project()
    result = feedback.preview(project, [{'kind': 'octave',
                                         'params': {'track': 1, 'octaves': 1}}])
    assert result.warnings
    assert result.improvement < 0


def test_commit_changes_the_project() -> None:
    project = F.collision_project()
    before = sorted(note.pitch for note in project.tracks[1].notes)
    feedback.commit(project, [{'kind': 'octave',
                               'params': {'track': 1, 'octaves': -1}}])
    after = sorted(note.pitch for note in project.tracks[1].notes)
    assert after == [pitch - 12 for pitch in before]
    assert not analyse(project).arrangement.collisions


def test_commit_unknown_op_raises() -> None:
    project = F.progression_project()
    try:
        feedback.commit(project, [{'kind': 'nonsense', 'params': {}}])
    except Exception as error:
        assert 'unknown op' in str(error)
    else:
        raise AssertionError('unknown op should raise')


def test_chord_substitution_is_measured() -> None:
    project = F.static_harmony_project()
    result = feedback.preview(project, [{
        'kind': 'replace_chord',
        'params': {'track': [0, 1], 'start': 48.0, 'end': 96.0,
                   'root': 2, 'quality': 'min'}}])
    assert result.ok
    assert result.deltas['stasis_bars'] < 0
    assert result.deltas['chord_variety'] > 0


def test_style_is_explainable() -> None:
    analysis = analyse(F.pentatonic_project())
    report = analysis.style
    assert report.primary.drivers
    assert report.sentence().startswith(report.primary.style)
    assert 0.0 <= report.primary.score <= 1.0


def test_classify_prefers_matching_prototype() -> None:
    techno = classify({'tempo': 132, 'four_on_floor': 1.0, 'backbeat': 0.1,
                       'note_density': 2.0, 'chord_changes_per_bar': 0.1,
                       'repetition': 0.95, 'drum_presence': 1.0,
                       'bass_presence': 1.0, 'harmonic_rhythm_static': 0.9})
    assert techno.primary.style in ('techno', 'edm')


def test_penalty_excludes_pure_taste() -> None:
    # A perfectly tidy but heavily quantised performance is not "bad".
    tidy = {'major_collisions': 0, 'holes': 0, 'stasis_bars': 2,
            'density_imbalance': 0.2, 'parallel_perfects': 9,
            'chorus_ready_closure': 1.0, 'harmonic_rhythm': 1.0}
    assert penalty(tidy, 'pop') == 0.0
    # ... but the same voice leading in a counterpoint style is.
    assert penalty(tidy, 'classical') > 0.0


def test_guofeng_needs_chinese_timbre() -> None:
    """The same 五声 notes read as folk without a Chinese instrument.

    A pentatonic melody is shared with Western folk, so the style gate is the
    timbre, not the scale - and the driver list has to show that.
    """
    project = F.pentatonic_project()
    assert analyse(project).style.primary.style != 'guofeng'

    project.tracks[1].name = 'Guzheng 古筝'
    project.invalidate_notes()
    analysis = analyse(project)
    assert analysis.style.primary.style == 'guofeng'
    drivers = [name for name, _ in analysis.style.primary.drivers]
    assert 'ethnic_presence' in drivers


def test_reaper_key_signature_wins_over_inference() -> None:
    from reamind.core.reaper_meta import KeySignature
    from reamind.analysis.engine import resolve_key

    project = F.progression_project()       # infers C major from the notes
    project.key_signature = KeySignature(time=0.0, raw=(9, 1, 0), root=9,
                                         mode='minor', source='reaper')
    key = resolve_key(project, project.notes)
    assert key.source == 'reaper'
    assert key.label == 'A minor'


def test_default_keysig_is_reported_as_unset() -> None:
    from reamind.core.reaper_meta import KeySignature, DEFAULT_KEYSIG

    signature = KeySignature(time=0.0, raw=DEFAULT_KEYSIG, is_default=True)
    assert signature.label == 'unset'
