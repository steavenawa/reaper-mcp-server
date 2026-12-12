"""Create a new ``.RPP`` from the model.

Needed for two things that come up constantly: starting an idea from nothing
instead of from an existing project, and writing a self-contained test fixture
that REAPER itself will load (which is how the writer is verified - REAPER is
the judge of whether our output is valid).

The emitted file is minimal on purpose. REAPER fills in every tag it does not
find, and a short file is one a human can read and diff.
"""

from __future__ import annotations

import uuid
from typing import List

from .midi import DEFAULT_PPQ, note_event_lines
from .model import Project, Track


def _guid() -> str:
    return '{' + str(uuid.uuid4()).upper() + '}'


HEADER = '<REAPER_PROJECT 0.1 "7.86/win64" 0 0'


def _track_block(track: Track, tempo: float, ppq: int,
                 beats_per_bar: int) -> List[str]:
    lines = [
        f'  <TRACK {_guid()}',
        f'    NAME {_quote(track.name)}',
        f'    VOLPAN {track.volume:.6f} {track.pan:.6f} -1 -1 1',
        f'    MUTESOLO {1 if track.mute else 0} {1 if track.solo else 0} 0',
        f'    ISBUS 0 0',
        f'    MAINSEND {1 if track.main_send else 0} 0',
    ]
    for part in track.parts:
        if part.kind != 'midi' or not part.notes:
            continue
        length = max(1e-3, part.length_beats)
        lines.extend([
            '    <ITEM',
            f'      POSITION {part.start_beat * 60.0 / tempo:.12f}',
            f'      LENGTH {length * 60.0 / tempo:.12f}',
            '      SOFFS 0',
            '      PLAYRATE 1 1 0 -1 0 0.0025',
            f'      NAME {_quote(part.name or track.name)}',
            '      <SOURCE MIDI',
            f'        HASDATA 1 {ppq} QN',
        ])
        lines.extend('        ' + line
                     for line in note_event_lines(part.notes, ppq,
                                                  offset_beats=-part.start_beat))
        lines.extend([
            f'        IGNTEMPO 0 {tempo:g} {beats_per_bar} 4',
            '      >',
            '    >',
        ])
    lines.append('  >')
    return lines


def _quote(text: str) -> str:
    return '"' + (text or '').replace('"', "'") + '"'


def build_rpp(project: Project, ppq: int = DEFAULT_PPQ) -> str:
    tempo = project.tempo
    beats_per_bar = project.beats_per_bar or 4
    lines = [HEADER, '  <NOTES 0 2', '  >',
             f'  TEMPO {tempo:g} {project.time_signature[0]} {project.time_signature[1]}']
    for track in project.tracks:
        lines.extend(_track_block(track, tempo, ppq, beats_per_bar))
    lines.append('>')
    return '\n'.join(lines) + '\n'


def save_new_project(project: Project, path: str, ppq: int = DEFAULT_PPQ) -> str:
    with open(path, 'w', encoding='utf-8', newline='\n') as handle:
        handle.write(build_rpp(project, ppq))
    return path
