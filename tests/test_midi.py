"""MIDI: REAPER's embedded format, note pairing, and file round-trips."""

from __future__ import annotations

from reamind.core.midi import (chunk_notes, events_to_notes, note_event_lines,
                               parse_midi_chunk, read_mid_file, write_mid_file)
from reamind.core.model import Note
from reamind.core.rpp import RppDoc

MIDI_ITEM = """<REAPER_PROJECT 0.1 "7.86/win64" 0 0
  TEMPO 120 4 4
  <TRACK {G}
    NAME "keys"
    <ITEM
      POSITION 0
      LENGTH 4
      <SOURCE MIDI
        HASDATA 1 96 QN
        E 0 90 3c 64
        E 48 80 3c 40
        E 0 90 40 50
        E 48 80 40 40
        E 0 90 43 60
        E 96 80 43 40
        IGNTEMPO 0 120 4 4
      >
    >
  >
>
"""


def _source_chunk(text: str):
    doc = RppDoc.from_text(text)
    item = doc.project.find('TRACK').find('ITEM')
    return item.find('SOURCE')


def test_chunk_notes_pairs_on_and_off() -> None:
    source = _source_chunk(MIDI_ITEM)
    ppq, _ign, _file, notes = chunk_notes(source)
    assert ppq == 96
    assert len(notes) == 3
    starts = sorted(round(note.start, 4) for note in notes)
    assert starts == [0.0, 0.5, 1.0]
    # 48 ticks at 96 PPQ is half a beat; the last note is held for a whole bar.
    by_pitch = {note.pitch: note for note in notes}
    assert abs(by_pitch[0x3c].duration - 0.5) < 1e-6
    assert abs(by_pitch[0x43].duration - 1.0) < 1e-6


def test_parse_midi_chunk_gives_events() -> None:
    data = parse_midi_chunk(_source_chunk(MIDI_ITEM))
    assert data.ppq == 96
    assert data.event_count == 6
    assert data.events[0].tick == 0
    assert data.events[1].tick == 48


def test_unclosed_note_is_closed_at_limit() -> None:
    text = MIDI_ITEM.replace('        E 96 80 43 40\n', '')
    source = _source_chunk(text)
    _ppq, _ign, _file, notes = chunk_notes(source, limit_ticks=192)
    last = max(notes, key=lambda note: note.pitch)
    assert last.pitch == 0x43
    # The note starts at tick 96 (= 1 beat) and is closed at the limit of 192.
    assert abs(last.duration - 1.0) < 1e-6


def test_overlapping_same_pitch_matches_lifo() -> None:
    from reamind.core.midi import MidiEvent

    events = [MidiEvent(0, 0x90, 60, 100), MidiEvent(10, 0x90, 60, 90),
              MidiEvent(20, 0x80, 60, 0), MidiEvent(30, 0x80, 60, 0)]
    notes = events_to_notes(events, 100)
    assert len(notes) == 2
    # Sorted by start: the outer note (opened first, closed last) comes first.
    assert notes[0].velocity == 100 and abs(notes[0].duration - 0.3) < 1e-9
    assert notes[1].velocity == 90 and abs(notes[1].duration - 0.1) < 1e-9


def test_note_off_before_note_on_at_same_tick() -> None:
    notes = [Note(0.0, 1.0, 60, 100), Note(1.0, 1.0, 60, 100)]
    lines = note_event_lines(notes, ppq=96)
    # 2 notes -> 4 events; the off at 96 ticks must precede the on at 96.
    assert lines[0].startswith('E 0 ')
    assert lines[1].startswith('E 96 80 ')
    assert lines[2].startswith('E 0 90 ')
    assert lines[3].startswith('E 96 80 ')


def test_mid_file_roundtrip(tmp_path) -> None:
    notes = [Note(0.0, 0.5, 60, 100), Note(0.5, 0.25, 64, 80),
             Note(1.0, 1.0, 67, 90)]
    path = tmp_path / 'roundtrip.mid'
    write_mid_file(notes, str(path), ppq=960)
    ppq, loaded = read_mid_file(str(path))
    assert ppq == 960
    assert len(loaded) == 3
    for original, recovered in zip(notes, loaded):
        assert recovered.pitch == original.pitch
        assert abs(recovered.start - original.start) < 1e-6
        assert abs(recovered.duration - original.duration) < 1e-6
        assert recovered.velocity == original.velocity


def test_mid_file_offset(tmp_path) -> None:
    notes = [Note(4.0, 1.0, 60, 100)]
    path = tmp_path / 'offset.mid'
    write_mid_file(notes, str(path), ppq=480, offset_beats=-4.0)
    _ppq, loaded = read_mid_file(str(path))
    assert abs(loaded[0].start) < 1e-6
