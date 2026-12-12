"""Turn an ``.RPP`` document into the musical :class:`~reamind.core.model.Project`.

This is the only place that knows REAPER's tag names. Everything above it reads
``Project`` / ``Track`` / ``Part`` / ``Note`` and nothing else, so the analysis
and the critic stay testable on synthetic projects.
"""

from __future__ import annotations

import os
from typing import List, Optional, Tuple

from .midi import (DEFAULT_PPQ, chunk_notes, events_to_notes, parse_midi_chunk,
                   read_mid_file)
from .model import Note, Part, Project, TempoMap, Track
from .reaper_meta import parse_key_signatures, parse_markers
from .rpp import RppChunk, RppDoc

PLUGIN_CHUNKS = {'VST', 'AU', 'AUDIOUNIT', 'CLAP', 'DX', 'LV2', 'JS'}
AUDIO_SOURCE_ARGS = {'WAVE', 'SECTION', 'MP3', 'FLAC', 'OGG', 'WAV'}


def _tempo_map(project_chunk: RppChunk) -> Tuple[TempoMap, Tuple[int, int]]:
    tokens = project_chunk.tokens('TEMPO') or []
    bpm = _f(tokens, 0, 120.0) or 120.0
    numerator = int(_f(tokens, 1, 4)) or 4
    denominator = int(_f(tokens, 2, 4)) or 4

    env = project_chunk.find('TEMPOENVEX')
    points: List[Tuple[float, float]] = []
    if env is not None:
        for toks in env.tokens_all('PT'):
            if len(toks) >= 2:
                value = _f(toks, 1, 0.0)
                # A tempo envelope stores BPM; a value like 0.0 is used by
                # REAPER for "no point here" and is skipped rather than
                # collapsing the map to silence.
                if value > 0:
                    points.append((_f(toks, 0, 0.0), value))
    if len(points) >= 2:
        points.sort(key=lambda p: p[0])
        if points[0][0] > 0:
            points.insert(0, (0.0, points[0][1]))
        return TempoMap(points), (numerator, denominator)
    return TempoMap([(0.0, bpm)]), (numerator, denominator)


def _fx_names(track_chunk: RppChunk) -> Tuple[List[str], str]:
    """Collect the FX chain in order and name the first *enabled* plugin.

    Bypass lives on a ``BYPASS 1`` line that sits before the plugin chunk that
    follows it, which is why the ordered body is walked instead of two separate
    passes over children and lines.
    """
    chain = track_chunk.find('FXCHAIN')
    if chain is None:
        return [], ''
    names: List[str] = []
    enabled: List[str] = []
    pending_bypass = False
    for entry in chain.body:
        if isinstance(entry, RppChunk):
            if entry.name not in PLUGIN_CHUNKS:
                continue
            name = entry.args[0] if entry.args else 'unknown'
            names.append(name)
            if not pending_bypass:
                enabled.append(name)
            pending_bypass = False
        else:
            text = chain.doc.lines[entry].strip()
            if text.startswith('BYPASS'):
                parts = text.split()
                pending_bypass = bool(parts) and parts[-1] not in ('0', '0.0')
    instrument = _clean_fx_name(enabled[0]) if enabled else ''
    return names, instrument


def _clean_fx_name(name: str) -> str:
    for suffix in (' (Cockos)', '(Cockos)', '(x64)', '(64)', '(VST3)', '(VST)'):
        name = name.replace(suffix, '')
    return name.strip()


def _f(tokens: Optional[List[str]], index: int, default: float = 0.0) -> float:
    if not tokens or index >= len(tokens):
        return default
    try:
        return float(tokens[index])
    except ValueError:
        return default


def _i(tokens: Optional[List[str]], index: int, default: int = 0) -> int:
    return int(_f(tokens, index, default))


def _b(tokens: Optional[List[str]], index: int, default: bool = False) -> bool:
    return bool(_i(tokens, index, 1 if default else 0))


def _active_take(item: RppChunk) -> int:
    """Which take plays.

    Takes are not nested chunks: a bare ``TAKE`` line starts the *next* take and
    the first take is implicit and unmarked, so the k-th marker means take
    ``k + 1``. ``TAKE SEL`` marks the active take.
    """
    take = 0
    for idx in item.lines:
        text = item.doc.lines[idx].strip()
        if text == 'TAKE' or text.startswith('TAKE '):
            take += 1
            if 'SEL' in text.split()[1:]:
                return take
    return 0


def _parse_item(
    item: RppChunk,
    track_index: int,
    tempo: TempoMap,
    bpm: float,
    item_index: int,
) -> List[Part]:
    """One ITEM may hold several takes; only the active take plays, but every
    MIDI take is parsed so an alternate take is still visible to the critic."""
    position = item.value('POSITION', 0, 0.0)
    length = item.value('LENGTH', 0, 0.0)
    muted = _b(item.tokens('MUTE'), 0)
    name = item.value_str('NAME', 0, '')
    soffs_seconds = item.value('SOFFS', 0, 0.0)
    playrate = item.value('PLAYRATE', 0, 1.0) or 1.0

    sources: List[RppChunk] = []
    for child in item.children:
        if child.name == 'SOURCE':
            sources.append(child)
    if not sources:
        return []

    active = _active_take(item)
    start_beat = tempo.beat_at(position)
    end_beat = tempo.beat_at(position + length)
    length_beats = max(0.0, end_beat - start_beat)
    # SOFFS is in source seconds; converting through the project tempo is exact
    # for a constant-tempo project and close enough on a ramp.
    soffs_beats = soffs_seconds * bpm / 60.0

    parts: List[Part] = []
    for source_index, source in enumerate(sources):
        kind_arg = source.args[0] if source.args else ''
        is_midi = kind_arg == 'MIDI'
        part = Part(
            name=name,
            kind='midi' if is_midi else 'audio',
            start_beat=start_beat,
            length_beats=length_beats,
            item_index=item_index,
            take_index=source_index,
            muted=muted or source_index != active,
            playrate=playrate,
        )

        if is_midi:
            notes: List[Note] = []
            hasdata = source.tokens('HASDATA')
            ppq = DEFAULT_PPQ
            if hasdata and len(hasdata) >= 2:
                try:
                    ppq = int(float(hasdata[1])) or DEFAULT_PPQ
                except ValueError:
                    ppq = DEFAULT_PPQ
            limit = int(round(max(1.0, (length_beats + soffs_beats) * ppq)))
            ppq, _ign, file_path, notes = chunk_notes(source, limit_ticks=limit)
            part.ppq = ppq
            if file_path and os.path.exists(file_path):
                try:
                    ppq, notes = read_mid_file(file_path)
                    part.ppq = ppq
                except Exception:
                    notes = []
            part.notes = _to_timeline(notes, start_beat, soffs_beats, playrate)
        else:
            part.file_path = _audio_file_of(source, item)
            part.notes = []
        parts.append(part)
    return parts


def _audio_file_of(source: RppChunk, item: RppChunk) -> str:
    """Resolve a take's audio file, unwrapping a ``<SOURCE SECTION`` nest."""
    node: Optional[RppChunk] = source
    depth = 0
    while node is not None and depth < 4:
        tokens = node.tokens('FILE')
        if tokens and tokens[0]:
            path = tokens[0]
            if not os.path.isabs(path) and item.doc.path:
                path = os.path.normpath(os.path.join(os.path.dirname(item.doc.path), path))
            return path
        node = node.find('SOURCE')
        depth += 1
    return ''


def _to_timeline(notes: List[Note], start_beat: float,
                 soffs_beats: float, playrate: float) -> List[Note]:
    """Shift source-relative beats onto the project timeline, in place.

    A MIDI take's events are in the source's own time; the item shows a window
    of that source starting at SOFFS, so both the offset and the playrate have
    to be applied or an item that starts mid-phrase is analysed wrong.
    """
    for note in notes:
        note.start = start_beat + (note.start - soffs_beats) / playrate
        note.duration = max(1e-4, note.duration / playrate)
    return notes


def build_project(doc: RppDoc, path: str = '') -> Project:
    project_chunk = doc.project
    if project_chunk is None:
        raise ValueError('Not a REAPER project: missing REAPER_PROJECT chunk')

    tempo_map, time_signature = _tempo_map(project_chunk)
    bpm = tempo_map.initial_bpm
    name = os.path.basename(path or doc.path or 'untitled')
    name = name.rsplit('.', 1)[0]

    project = Project(
        name=name,
        tempo_map=tempo_map,
        time_signature=time_signature,
        path=path or doc.path,
        reaper_version=(project_chunk.args[1] if len(project_chunk.args) > 1 else ''),
    )

    # REAPER's own metadata first: a key signature someone set in the notation
    # editor outranks anything we could infer, and regions are the authoritative
    # section map when they exist.
    keysigs = parse_key_signatures(doc)
    project.key_signature = keysigs[0] if keysigs else None
    project.markers = parse_markers(doc)

    folder_stack: List[int] = []
    for track_index, track_chunk in enumerate(project_chunk.find_all('TRACK')):
        fx_names, instrument = _fx_names(track_chunk)
        isbus_tokens = track_chunk.tokens('ISBUS')
        isbus = _i(isbus_tokens, 0)
        volpan = track_chunk.tokens('VOLPAN')
        mutesolo = track_chunk.tokens('MUTESOLO')

        parent = folder_stack[-1] if folder_stack else None
        if isbus == 1:
            folder_stack.append(track_index)
            parent = folder_stack[-2] if len(folder_stack) > 1 else None
        elif isbus == 2:
            parent = folder_stack[-1] if folder_stack else None
            if folder_stack:
                folder_stack.pop()

        track = Track(
            index=track_index,
            name=track_chunk.value_str('NAME', 0, '') or f'Track {track_index + 1}',
            volume=_f(volpan, 0, 1.0),
            pan=_f(volpan, 1, 0.0),
            mute=_b(mutesolo, 0),
            solo=_b(mutesolo, 1),
            is_folder=isbus == 1,
            folder_depth=_i(isbus_tokens, 1, 0),
            main_send=_b(track_chunk.tokens('MAINSEND'), 0, True),
            parent=parent,
            receives_from=[_i(t, 0, -1) for t in track_chunk.tokens_all('AUXRECV')],
            fx=fx_names,
            instrument=instrument,
        )

        for item_index, item in enumerate(track_chunk.find_all('ITEM')):
            track.parts.extend(_parse_item(item, track_index, tempo_map, bpm, item_index))

        for part in track.parts:
            for note in part.notes:
                note.track = track_index
        project.tracks.append(track)

    return project


def load_project(path: str) -> Tuple[Project, RppDoc]:
    doc = RppDoc.load(path)
    return build_project(doc, path), doc
