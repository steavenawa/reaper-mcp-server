"""MIDI: REAPER's embedded source format, Standard MIDI Files, and note maths.

REAPER stores an embedded MIDI take like this::

    <SOURCE MIDI
      HASDATA 1 96 QN
      POOLEDEVTS {GUID}          # optionally
      <X 0 0 0 0 3 "name">       # ignored, base64 junk
      E 0 90 39 64               # delta ticks, status hex, data1, data2
      E 48 80 39 40
      IGNTEMPO 0 120 4 4
    >

The deltas are *cumulative in ticks at the declared PPQ*, the status byte is hex
(``90`` note-on, ``80`` note-off, ``b0`` CC, ``ff`` meta). That is the whole
format; the hard part is that a take may also be a linked ``.mid`` file, that
notes can overlap on the same pitch, and that a truncated take leaves notes
open. All three are handled by :func:`events_to_notes`.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Iterator, List, Optional, Sequence, Tuple

from .model import Note, pitch_name
from .rpp import RppChunk

DEFAULT_PPQ = 960

#: ``E <delta_ticks> <status> <d1> <d2>``; the data bytes are optional so a
#: program change or a one-byte meta event still matches.
_EVENT_RE = re.compile(
    r'^[ \t]*E[ \t]+(\d+)[ \t]+([0-9a-fA-F]{1,2})'
    r'(?:[ \t]+([0-9a-fA-F]{1,2}))?(?:[ \t]+([0-9a-fA-F]{1,2}))?',
    re.MULTILINE,
)


@dataclass
class MidiEvent:
    tick: int
    status: int
    data1: int
    data2: int

    @property
    def kind(self) -> int:
        return self.status & 0xF0

    @property
    def channel(self) -> int:
        return self.status & 0x0F


@dataclass
class MidiData:
    ppq: int = DEFAULT_PPQ
    events: List[MidiEvent] = field(default_factory=list)
    ign_tempo: bool = False
    #: set when the take points at an external .mid file instead of embedding
    file_path: str = ''
    error: str = ''

    @property
    def event_count(self) -> int:
        return len(self.events)


def _is_event_line(text: str) -> bool:
    stripped = text.lstrip(' \t')
    return stripped[:1] == 'E' and (len(stripped) == 1 or stripped[1] in ' \t')


def _source_header(chunk: RppChunk) -> Tuple[int, bool, str]:
    """Read ``HASDATA`` / ``IGNTEMPO`` / ``FILE`` without indexing the events.

    The event block is contiguous and sits in the middle of the chunk, so the
    settings can be found by scanning in from both ends and stopping at the
    first ``E`` line. Indexing the whole chunk instead walked ~2000 event lines
    per take just to find three numbers.
    """
    doc = chunk.doc
    lines = doc.lines if doc else []
    ppq = DEFAULT_PPQ
    ign_tempo = False
    file_path = ''

    count = len(chunk.lines)
    for i in range(count):
        text = lines[chunk.lines[i]]
        if _is_event_line(text):
            break
        parts = text.split()
        if not parts:
            continue
        if parts[0] == 'HASDATA' and len(parts) >= 3:
            # HASDATA <has_data> <ppq> <QN|SEC>
            try:
                ppq = int(float(parts[2])) or DEFAULT_PPQ
            except ValueError:
                pass
        elif parts[0] == 'FILE' and len(parts) >= 2:
            file_path = parts[1].strip('"') if parts[1].startswith('"') else ' '.join(
                parts[1:]).strip('"')

    for i in range(count - 1, -1, -1):
        text = lines[chunk.lines[i]]
        if _is_event_line(text):
            break
        parts = text.split()
        if not parts:
            continue
        if parts[0] == 'IGNTEMPO':
            ign_tempo = parts[1] not in ('0', '0.0') if len(parts) > 1 else False
        elif parts[0] == 'FILE' and not file_path and len(parts) >= 2:
            file_path = ' '.join(parts[1:]).strip('"')

    if file_path and not os.path.isabs(file_path) and getattr(doc, 'path', ''):
        file_path = os.path.normpath(os.path.join(os.path.dirname(doc.path), file_path))
    return ppq, ign_tempo, file_path


def iter_events(lines: Sequence[str]) -> Iterator[Tuple[int, int, int, int]]:
    """Yield ``(tick, status, d1, d2)`` from a block of RPP lines, in order."""
    for match in _EVENT_RE.finditer('\n'.join(lines)):
        tick = int(match.group(1))
        status = int(match.group(2), 16)
        d1 = int(match.group(3) or '0', 16)
        d2 = int(match.group(4) or '0', 16)
        yield tick, status, d1, d2


def parse_midi_chunk(chunk: RppChunk) -> MidiData:
    """Read one ``<SOURCE MIDI`` chunk into a flat event list."""
    doc = chunk.doc
    if doc is None:
        return MidiData()
    ppq, ign_tempo, file_path = _source_header(chunk)
    data = MidiData(ppq=ppq, ign_tempo=ign_tempo, file_path=file_path)
    tick = 0
    for delta, status, d1, d2 in iter_events([doc.lines[i] for i in chunk.lines]):
        tick += delta
        data.events.append(MidiEvent(tick, status, d1, d2))
    return data


def chunk_notes(chunk: RppChunk, limit_ticks: Optional[int] = None) -> Tuple[int, bool, str, List[Note]]:
    """Fast path: parse a MIDI source chunk straight to notes.

    Building a :class:`MidiEvent` per event doubles the work for data that the
    analysis and critic never look at, so the hot path pairs note-ons with
    note-offs as the regex stream comes in.
    """
    doc = chunk.doc
    if doc is None:
        return DEFAULT_PPQ, False, '', []
    ppq, ign_tempo, file_path = _source_header(chunk)
    scale = 1.0 / ppq
    open_notes: dict = {}
    notes: List[Note] = []
    tick = 0
    last_tick = 0
    text = '\n'.join(doc.lines[i] for i in chunk.lines)

    # findall() hands back plain tuples from C and skips the Match-object
    # overhead that finditer() pays per event; on a 100k-event take that is
    # the single biggest difference in this hot loop.
    for delta_s, status_s, d1_s, d2_s in _EVENT_RE.findall(text):
        tick += int(delta_s)
        status = int(status_s, 16)
        d1 = int(d1_s, 16) if d1_s else 0
        d2 = int(d2_s, 16) if d2_s else 0
        last_tick = tick
        kind = status & 0xF0
        if kind == 0x90 and d2 > 0:
            open_notes.setdefault((status & 0x0F, d1), []).append((tick, d2))
        elif kind == 0x80 or (kind == 0x90 and d2 == 0):
            stack = open_notes.get((status & 0x0F, d1))
            if stack:
                start, velocity = stack.pop()
                notes.append(Note(start * scale, max(1, tick - start) * scale,
                                  d1, velocity, status & 0x0F))

    end_tick = limit_ticks if limit_ticks is not None else last_tick + 1
    for (channel, pitch), stack in open_notes.items():
        for start, velocity in stack:
            notes.append(Note(start * scale, max(1, end_tick - start) * scale,
                              pitch, velocity, channel))

    notes.sort(key=lambda n: (n.start, n.pitch))
    return ppq, ign_tempo, file_path, notes


def events_to_notes(
    events: Sequence[MidiEvent],
    ppq: int,
    limit_ticks: Optional[int] = None,
) -> List[Note]:
    """Pair note-ons with note-offs into ``Note`` objects (positions in beats).

    Overlapping notes of the same pitch are matched LIFO (a stack), which is
    what a synth does, and an unclosed note is closed at ``limit_ticks`` (or the
    last event) instead of being dropped - a truncated take otherwise silently
    loses its final chord.
    """
    ppq = ppq or DEFAULT_PPQ
    scale = 1.0 / ppq
    open_notes: dict[Tuple[int, int], List[Tuple[int, int]]] = {}
    notes: List[Note] = []
    last_tick = 0

    for ev in events:
        kind = ev.kind
        last_tick = ev.tick
        if kind == 0x90 and ev.data2 > 0:
            open_notes.setdefault((ev.channel, ev.data1), []).append((ev.tick, ev.data2))
        elif kind == 0x80 or (kind == 0x90 and ev.data2 == 0):
            stack = open_notes.get((ev.channel, ev.data1))
            if stack:
                start, vel = stack.pop()
                length = max(1, ev.tick - start) * scale
                notes.append(Note(start * scale, length, ev.data1, vel, ev.channel))
        # program change / CC / meta carry no note content

    end_tick = limit_ticks if limit_ticks is not None else last_tick + 1
    for (channel, pitch), stack in open_notes.items():
        for start, vel in stack:
            length = max(1, end_tick - start) * scale
            notes.append(Note(start * scale, length, pitch, vel, channel))

    notes.sort(key=lambda n: (n.start, n.pitch))
    return notes


def read_mid_file(path: str) -> Tuple[int, List[Note]]:
    """Read a Standard MIDI File into (ppq, notes in beats)."""
    import mido  # imported lazily: only projects with linked .mid need it

    midi = mido.MidiFile(path)
    ppq = midi.ticks_per_beat or DEFAULT_PPQ
    notes: List[Note] = []
    tempo = 500000  # microseconds per quarter, 120 BPM
    seconds = 0.0

    for track in midi.tracks:
        now = 0
        open_notes: dict[Tuple[int, int], List[Tuple[int, int]]] = {}
        for msg in track:
            now += msg.time
            if msg.type == 'set_tempo':
                tempo = msg.tempo
                continue
            if msg.type == 'note_on' and msg.velocity > 0:
                open_notes.setdefault((msg.channel, msg.note), []).append((now, msg.velocity))
            elif msg.type in ('note_off', 'note_on'):
                stack = open_notes.get((msg.channel, msg.note))
                if stack:
                    start, vel = stack.pop()
                    notes.append(Note(start / ppq, max(1, now - start) / ppq,
                                      msg.note, vel, msg.channel))
        for (channel, pitch), stack in open_notes.items():
            for start, vel in stack:
                notes.append(Note(start / ppq, max(1, now - start) / ppq,
                                  pitch, vel, channel))
        del seconds

    notes.sort(key=lambda n: (n.start, n.pitch))
    return ppq, notes


# -- writing -------------------------------------------------------------


def write_mid_file(notes: Sequence[Note], path: str, ppq: int = DEFAULT_PPQ,
                   offset_beats: float = 0.0,
                   control_changes: Optional[Sequence[tuple]] = None) -> str:
    """Write notes to a Standard MIDI File.

    This is the fast path into REAPER: ``MIDI_InsertNote`` costs ~150 microseconds
    per note (measured on 7.86: 2000 notes = 294 ms of blocked main thread),
    while handing REAPER a .mid file is one native parse and does not stall the
    UI. Everything that writes a whole part goes through here.

    ``control_changes`` are ``(beat, channel, controller, value)`` tuples. A
    sampled piano only sounds like a piano when CC64 travels with the notes, so
    the pedal is written into the same file rather than bolted on afterwards.
    """
    import mido

    midi = mido.MidiFile(ticks_per_beat=ppq)
    track = mido.MidiTrack()
    midi.tracks.append(track)

    events = []
    for note in notes:
        start = int(round((note.start + offset_beats) * ppq))
        end = int(round((note.start + note.duration + offset_beats) * ppq))
        if end <= start:
            end = start + 1
        channel = note.channel & 0x0F
        events.append((start, 0x90 | channel, note.pitch & 0x7F, note.velocity & 0x7F))
        events.append((end, 0x80 | channel, note.pitch & 0x7F, 0))
    for beat, channel, controller, value in (control_changes or ()):
        tick = int(round((beat + offset_beats) * ppq))
        events.append((tick, 0xB0 | (channel & 0x0F),
                       int(controller) & 0x7F, int(value) & 0x7F))
    events.sort(key=lambda item: (item[0], 0 if item[1] < 0x90 else 1))

    previous = 0
    for tick, status, d1, d2 in events:
        kind = status & 0xF0
        if kind == 0xB0:
            track.append(mido.Message('control_change', control=d1, value=d2,
                                      channel=status & 0x0F, time=tick - previous))
        else:
            track.append(mido.Message(
                'note_on' if kind == 0x90 else 'note_off',
                note=d1, velocity=d2, channel=status & 0x0F, time=tick - previous))
        previous = tick
    midi.save(path)
    return path


def note_event_lines(notes: Sequence[Note], ppq: int = DEFAULT_PPQ,
                     offset_beats: float = 0.0) -> List[str]:
    """Render notes as REAPER ``E`` lines with cumulative deltas.

    Note-offs are emitted before note-ons at the same tick so that a legato
    repeat of the same pitch does not become a single longer note.
    """
    ppq = ppq or DEFAULT_PPQ
    events: List[Tuple[int, int, int, int]] = []
    for note in notes:
        start = int(round((note.start + offset_beats) * ppq))
        end = int(round((note.start + note.duration + offset_beats) * ppq))
        if end <= start:
            end = start + 1
        channel = note.channel & 0x0F
        events.append((start, 0x90 | channel, note.pitch & 0x7F, note.velocity & 0x7F))
        events.append((end, 0x80 | channel, note.pitch & 0x7F, 0))
    events.sort(key=lambda e: (e[0], 0 if e[1] < 0x90 else 1))

    lines: List[str] = []
    previous = 0
    for tick, status, d1, d2 in events:
        lines.append(f'E {tick - previous} {status:02x} {d1:02x} {d2:02x}')
        previous = tick
    return lines


def build_midi_source(notes: Sequence[Note], ppq: int = DEFAULT_PPQ,
                      bpm: float = 120.0, time_signature: Tuple[int, int] = (4, 4)) -> List[str]:
    """A complete ``<SOURCE MIDI`` chunk body, ready to splice into an RPP."""
    lines = ['<SOURCE MIDI', f'  HASDATA 1 {ppq} QN']
    lines.extend('  ' + line for line in note_event_lines(notes, ppq))
    lines.append(f'  IGNTEMPO 0 {bpm:g} {time_signature[0]} {time_signature[1]}')
    lines.append('>')
    return lines


def summarise_notes(notes: Sequence[Note]) -> dict:
    if not notes:
        return {'count': 0}
    pitches = [n.pitch for n in notes]
    return {
        'count': len(notes),
        'range': f'{pitch_name(min(pitches))}-{pitch_name(max(pitches))}',
        'mean_pitch': round(sum(pitches) / len(pitches), 2),
        'mean_velocity': round(sum(n.velocity for n in notes) / len(notes), 1),
        'mean_duration_beats': round(sum(n.duration for n in notes) / len(notes), 3),
    }
