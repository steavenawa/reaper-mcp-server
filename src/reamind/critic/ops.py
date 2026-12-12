"""Executable edit ops.

Every fix in the system - whether a built-in rule or an LLM proposal - is a list
of these ops. They are applied to a cloned project so a proposal can be measured
before it is allowed anywhere near the real one.

Op semantics are deliberately uniform: they act on a track (by index or by name
substring), optionally limited to a beat range, and they never touch anything
outside it.
"""

from __future__ import annotations

import copy
import math
from typing import Any, Dict, Iterable, List, Optional, Sequence

from ..core.model import Note, Part, Project, Track
from ..theory.scales import CHORD_SHAPES


class OpError(ValueError):
    """An op could not be applied as written."""


def clone_project(project: Project) -> Project:
    """Deep copy the musical content, sharing nothing mutable."""
    clone = Project(
        name=project.name,
        tempo_map=copy.deepcopy(project.tempo_map),
        time_signature=project.time_signature,
        path=project.path,
        reaper_version=project.reaper_version,
        key_signature=project.key_signature,
        markers=list(project.markers),
    )
    for track in project.tracks:
        new_track = Track(
            index=track.index, name=track.name, volume=track.volume, pan=track.pan,
            mute=track.mute, solo=track.solo, is_folder=track.is_folder,
            folder_depth=track.folder_depth, main_send=track.main_send,
            parent=track.parent, receives_from=list(track.receives_from),
            fx=list(track.fx), instrument=track.instrument, color=track.color,
        )
        for part in track.parts:
            new_part = Part(
                name=part.name, kind=part.kind, start_beat=part.start_beat,
                length_beats=part.length_beats,
                notes=[Note(n.start, n.duration, n.pitch, n.velocity, n.channel, n.track)
                       for n in part.notes],
                file_path=part.file_path, item_index=part.item_index,
                take_index=part.take_index, muted=part.muted,
                playrate=part.playrate, ppq=part.ppq,
            )
            new_track.parts.append(new_part)
        clone.tracks.append(new_track)
    clone.invalidate_notes()
    return clone


def _resolve_tracks(project: Project, selector: Optional[Any]) -> List[Track]:
    if selector is None:
        return [track for track in project.tracks if track.parts]
    if isinstance(selector, int):
        return [project.tracks[selector]] if 0 <= selector < len(project.tracks) else []
    if isinstance(selector, str):
        needle = selector.lower()
        return [track for track in project.tracks
                if needle in track.name.lower()
                or needle in (track.instrument or '').lower()
                or needle == track.role_guess()]
    if isinstance(selector, (list, tuple)):
        out: List[Track] = []
        for item in selector:
            out.extend(_resolve_tracks(project, item))
        return out
    raise OpError(f'cannot resolve track selector {selector!r}')


def _in_range(note: Note, start: Optional[float], end: Optional[float]) -> bool:
    if start is not None and note.start < start - 1e-9:
        return False
    if end is not None and note.start >= end - 1e-9:
        return False
    return True


# -- individual ops -------------------------------------------------------


def op_transpose(project: Project, params: Dict[str, Any]) -> int:
    semitones = int(params.get('semitones', 0))
    if semitones == 0:
        return 0
    start, end = params.get('start'), params.get('end')
    touched = 0
    for track in _resolve_tracks(project, params.get('track')):
        for part in track.parts:
            for note in part.notes:
                if _in_range(note, start, end):
                    note.pitch = max(0, min(127, note.pitch + semitones))
                    touched += 1
    return touched


def op_octave(project: Project, params: Dict[str, Any]) -> int:
    semitones = int(params.get('octaves', 1)) * 12
    return op_transpose(project, {**params, 'semitones': semitones})


def op_quantize(project: Project, params: Dict[str, Any]) -> int:
    grid = float(params.get('grid', 0.25))
    strength = float(params.get('strength', 1.0))
    if grid <= 0:
        raise OpError('grid must be positive')
    start, end = params.get('start'), params.get('end')
    preserve_duration = bool(params.get('preserve_duration', True))
    touched = 0
    for track in _resolve_tracks(project, params.get('track')):
        for part in track.parts:
            for note in part.notes:
                if not _in_range(note, start, end):
                    continue
                target = round(note.start / grid) * grid
                new_start = note.start + (target - note.start) * strength
                if preserve_duration:
                    note.start = max(0.0, new_start)
                else:
                    delta = new_start - note.start
                    note.start = max(0.0, new_start)
                    note.duration = max(1e-3, note.duration + delta)
                touched += 1
    return touched


def op_humanize(project: Project, params: Dict[str, Any]) -> int:
    """Deterministic micro-timing: a fixed pattern, not random noise.

    Randomness would make a fix unverifiable (the same fix would measure
    differently every time), so the offset is a hash of the note's position.
    """
    amount = float(params.get('amount', 0.01))
    velocity_amount = float(params.get('velocity', 4))
    start, end = params.get('start'), params.get('end')
    touched = 0
    for track in _resolve_tracks(project, params.get('track')):
        for part in track.parts:
            for note in part.notes:
                if not _in_range(note, start, end):
                    continue
                seed = (int(note.start * 96) * 7919 + note.pitch * 104729) % 1000
                offset = ((seed / 1000.0) - 0.5) * 2.0 * amount
                note.start = max(0.0, note.start + offset)
                note.velocity = int(max(1, min(127,
                                               note.velocity + (seed % 2 * 2 - 1) * velocity_amount)))
                touched += 1
    return touched


def op_velocity(project: Project, params: Dict[str, Any]) -> int:
    delta = int(params.get('delta', 0))
    scale = float(params.get('scale', 1.0))
    start, end = params.get('start'), params.get('end')
    touched = 0
    for track in _resolve_tracks(project, params.get('track')):
        for part in track.parts:
            for note in part.notes:
                if _in_range(note, start, end):
                    note.velocity = int(max(1, min(127, round(note.velocity * scale) + delta)))
                    touched += 1
    return touched


def op_delete(project: Project, params: Dict[str, Any]) -> int:
    start, end = params.get('start'), params.get('end')
    if start is None and end is None:
        raise OpError('delete needs a start or end bound')
    touched = 0
    for track in _resolve_tracks(project, params.get('track')):
        for part in track.parts:
            kept = [note for note in part.notes if not _in_range(note, start, end)]
            touched += len(part.notes) - len(kept)
            part.notes = kept
    return touched


def op_add_notes(project: Project, params: Dict[str, Any]) -> int:
    track_index = params.get('track')
    tracks = _resolve_tracks(project, track_index)
    if not tracks:
        raise OpError(f'add_notes: no track matches {track_index!r}')
    track = tracks[0]
    raw = params.get('notes') or []
    if not raw:
        raise OpError('add_notes: no notes given')
    if not track.parts:
        track.parts.append(Part(name='ReaMind', kind='midi', start_beat=0.0,
                                length_beats=0.0))
    part = track.parts[0]
    for item in raw:
        part.notes.append(Note(
            start=float(item['start']),
            duration=float(item.get('duration', 0.5)),
            pitch=int(item['pitch']),
            velocity=int(item.get('velocity', 96)),
            channel=int(item.get('channel', 0)),
        ))
    start = min(note.start for note in part.notes) if part.notes else 0.0
    end = max(note.end for note in part.notes) if part.notes else 0.0
    part.start_beat = min(part.start_beat, start) if part.start_beat else start
    part.length_beats = max(part.length_beats, end - part.start_beat)
    return len(raw)


def op_replace_chord(project: Project, params: Dict[str, Any]) -> int:
    """Rewrite one chord span on one track with a new voicing.

    Notes that *overlap* the span are clipped or split rather than left alone:
    a sustained pad chord starts before the span it is harmonically part of, and
    ignoring it left the old chord sounding underneath the new one.
    """
    start = float(params['start'])
    end = float(params['end'])
    if end <= start:
        raise OpError('replace_chord: end must be after start')
    root = int(params['root']) % 12
    quality = params.get('quality', 'maj')
    shape = CHORD_SHAPES.get(quality, CHORD_SHAPES['maj'])
    tracks = _resolve_tracks(project, params.get('track'))
    if not tracks:
        raise OpError('replace_chord: no track matched')

    touched = 0
    for track in tracks:
        overlapping = [note for part in track.parts for note in part.notes
                       if note.start < end - 1e-6 and note.end > start + 1e-6]
        occupied = [note for part in track.parts for note in part.notes]
        centre = (sum(note.pitch for note in overlapping) / len(overlapping)
                  if overlapping else
                  (sum(note.pitch for note in occupied) / len(occupied) if occupied else 60.0))
        base = int(round(centre)) - root
        base -= (base - 60) % 12
        # base is aligned to a C so the voicing keeps its register; the root has
        # to be added back or a "Dm" replacement plays a C minor chord.
        pitches = sorted({base + root + interval for interval in shape})

        for part in track.parts:
            kept: List[Note] = []
            for note in part.notes:
                if note.start >= end - 1e-6 or note.end <= start + 1e-6:
                    kept.append(note)
                    continue
                touched += 1
                if note.start < start - 1e-6:
                    kept.append(Note(note.start, start - note.start, note.pitch,
                                     note.velocity, note.channel, note.track))
                if note.end > end + 1e-6:
                    kept.append(Note(end, note.end - end, note.pitch,
                                     note.velocity, note.channel, note.track))
            part.notes = kept

        if not track.parts:
            track.parts.append(Part(name='ReaMind', kind='midi', start_beat=start,
                                    length_beats=end - start))
        part = track.parts[0]
        for pitch in pitches:
            part.notes.append(Note(start=start, duration=end - start,
                                   pitch=max(0, min(127, pitch)), velocity=96))
        touched += len(pitches)
    return touched


def op_set_tempo(project: Project, params: Dict[str, Any]) -> int:
    bpm = float(params['bpm'])
    if not 20 <= bpm <= 400:
        raise OpError(f'tempo {bpm} outside a sane range')
    from ..core.model import TempoMap

    beats = project.end_beat
    project.tempo_map = TempoMap([(0.0, bpm)])
    # Positions are in beats, so only the tempo *map* changes; nothing has to
    # be moved. Returning the beat count makes the no-op visible in the report.
    return 1 if beats >= 0 else 0


def op_set_track(project: Project, params: Dict[str, Any]) -> int:
    """Volume / pan / mute - the mixer-side levers a fix may pull."""
    tracks = _resolve_tracks(project, params.get('track'))
    touched = 0
    for track in tracks:
        if 'volume' in params:
            track.volume = float(params['volume'])
        if 'pan' in params:
            track.pan = max(-1.0, min(1.0, float(params['pan'])))
        if 'mute' in params:
            track.mute = bool(params['mute'])
        touched += 1
    return touched


HANDLERS = {
    'transpose': op_transpose,
    'octave': op_octave,
    'quantize': op_quantize,
    'humanize': op_humanize,
    'velocity': op_velocity,
    'delete': op_delete,
    'add_notes': op_add_notes,
    'replace_chord': op_replace_chord,
    'set_tempo': op_set_tempo,
    'set_track': op_set_track,
}


def apply_ops(project: Project, ops: Iterable[Any]) -> Dict[str, int]:
    """Apply ops in order, returning how many notes each one touched."""
    from .types import Op

    touched: Dict[str, int] = {}
    for raw in ops:
        op = raw if isinstance(raw, Op) else Op.from_dict(raw)
        handler = HANDLERS.get(op.kind)
        if handler is None:
            raise OpError(f'unknown op kind {op.kind!r}')
        # Each op runs against the clone, so a failure leaves the caller's
        # project untouched - the repair loop relies on that.
        count = handler(project, op.params)
        touched[op.kind] = touched.get(op.kind, 0) + count
        project.invalidate_notes()
    return touched
