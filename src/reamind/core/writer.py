"""Write edits back into an ``.RPP`` file.

The rule is the same one that governs the reader: touch as little as possible.
REAPER writes far more state than this project understands (plugin blobs,
envelopes, ReaImGui state), so a save patches the *MIDI event blocks* of the
tracks that changed and leaves every other byte alone.

The only structure this needs to understand is that a take's MIDI lives between
``<SOURCE MIDI`` and its closing ``>``, with the events as ``E`` lines. Those
lines are replaced wholesale; everything around them - POOLEDEVTS, SRCCOLOR,
IGNTEMPO, unknown future tags - survives.

Note positions are written relative to the take's own source. The model works in
project beats, so the item's start beat (and SOFFS) are subtracted again here.
"""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Sequence, Tuple

from .midi import DEFAULT_PPQ, note_event_lines
from .model import Project
from .rpp import RppChunk, RppDoc

EVENT_PREFIX = 'E '


def _is_event_line(text: str) -> bool:
    stripped = text.lstrip(' \t')
    return stripped[:1] == 'E' and (len(stripped) == 1 or stripped[1] in ' \t')


def _midi_sources(item: RppChunk) -> List[RppChunk]:
    return [child for child in item.children
            if child.name == 'SOURCE' and child.args and child.args[0] == 'MIDI']


def _indent_of(doc: RppDoc, chunk: RppChunk) -> str:
    line = doc.lines[chunk.start]
    return line[:len(line) - len(line.lstrip(' \t'))]


def _build_edit(doc: RppDoc, source: RppChunk, notes: Sequence,
                indent: str, offset_beats: float = 0.0) -> Tuple[int, int, List[str]]:
    """Where to splice and what to put there, for one MIDI take."""
    event_lines = [index for index in source.lines
                   if _is_event_line(doc.lines[index])]
    if event_lines:
        start, stop = event_lines[0], event_lines[-1] + 1
    else:
        hasdata = source.line_of('HASDATA')
        start = stop = (hasdata if hasdata is not None else source.start) + 1
    body = [indent + line
            for line in note_event_lines(notes, offset_beats=offset_beats)]
    return start, stop, body


def patch_document(doc: RppDoc, project: Project,
                   tracks: Optional[Sequence[int]] = None) -> Dict[str, int]:
    """Rewrite the MIDI of ``tracks`` inside ``doc`` in place."""
    project_chunk = doc.project
    if project_chunk is None:
        raise ValueError('document has no REAPER_PROJECT chunk')

    track_chunks = project_chunk.find_all('TRACK')
    targets = list(range(len(track_chunks))) if tracks is None else list(tracks)

    edits: List[Tuple[int, int, List[str]]] = []
    summary: Dict[str, int] = {}
    for track_index in targets:
        if not 0 <= track_index < len(track_chunks):
            continue
        track = project.tracks[track_index] if track_index < len(project.tracks) else None
        if track is None or not track.parts:
            continue
        item_chunks = track_chunks[track_index].find_all('ITEM')
        written = 0
        for part in track.parts:
            if part.item_index < 0 or part.item_index >= len(item_chunks):
                continue
            sources = _midi_sources(item_chunks[part.item_index])
            if not sources:
                continue
            take_index = min(part.take_index, len(sources) - 1)
            source = sources[take_index]
            indent = _indent_of(doc, source) + '  '
            # Events are written relative to the take, so the item's timeline
            # position has to come back off before serialising.
            start, stop, body = _build_edit(doc, source, part.notes, indent,
                                            -part.start_beat)
            edits.append((start, stop, body))
            written += len(body)
        summary[track.name] = written

    # Apply from the bottom up: earlier indices stay valid while we splice.
    for start, stop, body in sorted(edits, key=lambda edit: edit[0], reverse=True):
        doc.splice(start, stop, body)
    return summary


def save_project(project: Project, doc: RppDoc, path: Optional[str] = None,
                 tracks: Optional[Sequence[int]] = None) -> Dict[str, object]:
    """Patch ``doc`` and write it to ``path`` (default: the project's own path)."""
    target = path or project.path
    if not target:
        raise ValueError('no path to save to')
    summary = patch_document(doc, project, tracks)
    doc.save(target)
    return {'saved': target, 'bytes': os.path.getsize(target),
            'tracks_written': summary}


def export_midi(project: Project, path: str, track: Optional[int] = None,
                ppq: int = DEFAULT_PPQ) -> Dict[str, object]:
    """Write the project (or one track) as a Standard MIDI File."""
    from .midi import write_mid_file

    notes = []
    for entry in project.tracks:
        if track is not None and entry.index != track:
            continue
        for part in entry.parts:
            notes.extend(part.notes)
    if not notes:
        raise ValueError('nothing to export')
    start = min(note.start for note in notes)
    write_mid_file(notes, path, ppq=ppq, offset_beats=-start)
    return {'exported': path, 'notes': len(notes), 'ppq': ppq}
