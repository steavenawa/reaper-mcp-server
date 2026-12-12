"""Round-trips through the writers: create, patch, reload."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as F  # noqa: E402

from reamind.core.create import build_rpp, save_new_project  # noqa: E402
from reamind.core.load import load_project  # noqa: E402
from reamind.core.model import Note  # noqa: E402
from reamind.core.rpp import RppDoc  # noqa: E402
from reamind.core.writer import export_midi, save_project  # noqa: E402


def test_created_rpp_loads_back_identically(tmp_path) -> None:
    project = F.progression_project()
    path = tmp_path / 'created.rpp'
    save_new_project(project, str(path))
    assert path.exists()

    loaded, _doc = load_project(str(path))
    assert len(loaded.tracks) == len(project.tracks)
    assert loaded.tempo == project.tempo
    assert loaded.time_signature == project.time_signature
    assert loaded.note_count == project.note_count

    original = sorted((round(n.start, 4), round(n.duration, 4), n.pitch, n.velocity)
                      for n in project.notes)
    recovered = sorted((round(n.start, 4), round(n.duration, 4), n.pitch, n.velocity)
                       for n in loaded.notes)
    assert recovered == original


def test_header_is_reaper_shaped() -> None:
    text = build_rpp(F.progression_project())
    assert text.startswith('<REAPER_PROJECT 0.1')
    assert text.rstrip().endswith('>')
    assert '<SOURCE MIDI' in text
    assert 'HASDATA 1 960 QN' in text


def test_patch_then_reload_preserves_outside_bytes(tmp_path) -> None:
    project, doc = F.progression_project(), None
    path = tmp_path / 'patched.rpp'
    save_new_project(project, str(path))

    loaded, doc = load_project(str(path))
    before_text = doc.to_text()

    # Transpose one track, then write it back through the patcher.
    from reamind.critic import feedback

    feedback.commit(loaded, [{'kind': 'transpose',
                              'params': {'track': 1, 'semitones': 5}}])
    save_project(loaded, doc, str(path))

    reloaded, _ = load_project(str(path))
    original_pitches = sorted(n.pitch for n in project.tracks[1].notes)
    patched_pitches = sorted(n.pitch for n in reloaded.tracks[1].notes)
    assert patched_pitches == [p + 5 for p in original_pitches]
    # The untouched track must be byte-identical in pitch terms.
    assert sorted(n.pitch for n in reloaded.tracks[0].notes) == \
           sorted(n.pitch for n in project.tracks[0].notes)
    # Non-MIDI structure survives: same number of chunks before and after.
    assert len(list(RppDoc.from_text(before_text).root.iter())) == \
           len(list(RppDoc.from_text(doc.to_text()).root.iter()))


def test_export_midi_roundtrip(tmp_path) -> None:
    project = F.progression_project()
    path = tmp_path / 'export.mid'
    info = export_midi(project, str(path))
    assert info['notes'] == project.note_count

    from reamind.core.midi import read_mid_file

    _ppq, notes = read_mid_file(str(path))
    assert len(notes) == project.note_count


def test_create_handles_item_offset(tmp_path) -> None:
    project = F.progression_project(chords=((0, 'maj'),), bars_each=4, melody=False)
    # Move the whole item to bar 5 and make sure the offset survives a trip.
    for part in project.tracks[0].parts:
        part.start_beat += 16.0
        for note in part.notes:
            note.start += 16.0
    path = tmp_path / 'offset.rpp'
    save_new_project(project, str(path))
    loaded, _ = load_project(str(path))
    assert min(note.start for note in loaded.notes) >= 15.9
