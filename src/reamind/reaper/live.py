"""Live link: read a running REAPER project into the model, and write it back.

Two directions, both through the bridge:

* ``snapshot`` builds a :class:`~reamind.core.model.Project` from what REAPER
  currently has - including edits made in the GUI that no ``.rpp`` on disk knows
  about yet. This is the authoritative read.
* ``push_tracks`` sends the model's notes back as ``.mid`` files, one per track.
  That is the fast path: REAPER parses a ``.mid`` natively, where inserting 2000
  notes one at a time costs ~300 ms of blocked main thread (measured).

``push_tracks`` replaces the MIDI items on the tracks it touches with a single
consolidated item per track. That is a blunt operation, and it is why the bridge
wraps every write in an undo block: the model can always take it back.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..core.midi import write_mid_file
from ..core.model import Note, Part, Project, TempoMap, Track
from ..core.reaper_meta import Marker
from .bridge import Bridge, BridgeError


@dataclass
class LiveSnapshot:
    project: Project
    state: Dict[str, str] = field(default_factory=dict)
    midi_scale: Dict[str, str] = field(default_factory=dict)
    raw_tracks: List[Dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            'project': self.project.summary(),
            'state': self.state,
            'midi_scale': self.midi_scale,
            'tracks': [{'index': t.index, 'name': t.name, 'role': t.role_guess(),
                        'notes': len(t.notes), 'parts': len(t.parts)}
                       for t in self.project.tracks],
        }


def _float(row: Dict[str, str], key: str, default: float = 0.0) -> float:
    try:
        return float(row.get(key, default) or default)
    except (TypeError, ValueError):
        return default


def snapshot(bridge: Bridge) -> LiveSnapshot:
    """Read the whole live project: tempo, tracks, notes and markers."""
    state = bridge.state()
    flat = dict(state.get('flat', {}))
    tempo = _float(flat, 'tempo', 120.0) or 120.0
    numerator = int(_float(flat, 'time_sig_num', 4) or 4) or 4
    denominator = int(_float(flat, 'time_sig_den', 4) or 4) or 4

    project = Project(
        name=flat.get('name', 'live') or 'live',
        tempo_map=TempoMap([(0.0, tempo)]),
        time_signature=(numerator, denominator),
        path='',
    )

    raw_tracks = bridge.tracks()
    for row in raw_tracks:
        try:
            index = int(row.get('index', 0))
        except ValueError:
            continue
        project.tracks.append(Track(
            index=index,
            name=row.get('name', '') or f'Track {index + 1}',
            volume=_float(row, 'volume', 1.0),
            pan=_float(row, 'pan', 0.0),
            mute=_float(row, 'mute', 0) > 0.5,
            solo=_float(row, 'solo', 0) > 0.5,
            folder_depth=int(_float(row, 'folder_depth', 0)),
            color=int(_float(row, 'color', 0)) or None,
        ))

    # Group notes by (track, item) so each item stays a Part, which keeps the
    # item boundaries REAPER drew intact for anything that reasons about them.
    by_part: Dict[tuple, List[Note]] = {}
    for row in bridge.notes():
        try:
            track_index = int(row.get('track', 0))
            item_index = int(row.get('item', 0))
            start = float(row.get('start', 0))
            duration = float(row.get('duration', 0))
            pitch = int(row.get('pitch', 60))
        except (TypeError, ValueError):
            continue
        note = Note(start, max(1e-4, duration), pitch,
                    int(_float(row, 'velocity', 100)),
                    int(_float(row, 'channel', 0)), track_index)
        by_part.setdefault((track_index, item_index), []).append(note)

    for (track_index, item_index), notes in sorted(by_part.items()):
        if track_index >= len(project.tracks):
            continue
        notes.sort(key=lambda n: (n.start, n.pitch))
        start_beat = min(n.start for n in notes)
        end_beat = max(n.end for n in notes)
        project.tracks[track_index].parts.append(Part(
            name=f'item {item_index}', kind='midi',
            start_beat=start_beat, length_beats=max(1e-4, end_beat - start_beat),
            notes=notes, item_index=item_index,
        ))

    for row in bridge.markers():
        try:
            position = float(row.get('position', 0))
        except (TypeError, ValueError):
            continue
        is_region = _float(row, 'is_region', 0) > 0.5
        project.markers.append(Marker(
            index=int(_float(row, 'index', 0)),
            position_seconds=position,
            name=row.get('name', ''),
            is_region=is_region,
            end_seconds=float(row.get('end', 0) or 0),
            color=int(_float(row, 'color', 0)),
        ))

    scale: Dict[str, str] = {}
    try:
        scale_result = bridge.call('midi_scale')
        scale = dict(scale_result.get('flat', {}))
    except BridgeError:
        pass

    project.invalidate_notes()
    return LiveSnapshot(project=project, state=flat, midi_scale=scale,
                        raw_tracks=raw_tracks)


def push_tracks(bridge: Bridge, project: Project, tracks: Sequence[int],
                workdir: Optional[str] = None) -> Dict[str, Any]:
    """Write the model's MIDI for ``tracks`` back into REAPER.

    One consolidated item per track, at the track's earliest note. Every write is
    inside a single undo block (the bridge does that per op), so one Ctrl+Z puts
    the project back the way it was.
    """
    workdir = workdir or tempfile.mkdtemp(prefix='reamind-push-')
    Path(workdir).mkdir(parents=True, exist_ok=True)
    ops: List[Dict[str, Any]] = []
    report: List[Dict[str, Any]] = []

    for track_index in tracks:
        if not 0 <= track_index < len(project.tracks):
            continue
        track = project.tracks[track_index]
        notes = [note for part in track.parts if not part.muted
                 for note in part.notes]
        if not notes:
            continue
        start_beat = min(note.start for note in notes)
        end_beat = max(note.end for note in notes)
        path = str(Path(workdir) / f'track_{track_index:02d}.mid')
        write_mid_file(notes, path, offset_beats=-start_beat)
        # Remove the track's existing items first so the push is idempotent.
        existing = len(track.parts)
        for item_index in range(existing - 1, -1, -1):
            ops.append({'op': 'write_midi', 'params': {
                'track': track_index, 'path': path,
                'position': start_beat, 'length': max(1e-3, end_beat - start_beat),
                'remove_item': item_index, 'name': track.name,
            }})
        if existing == 0:
            ops.append({'op': 'write_midi', 'params': {
                'track': track_index, 'path': path,
                'position': start_beat, 'length': max(1e-3, end_beat - start_beat),
                'name': track.name,
            }})
        report.append({'track': track_index, 'name': track.name,
                       'notes': len(notes), 'mid': path})

    if not ops:
        return {'ok': True, 'pushed': [], 'message': 'nothing to write'}
    result = bridge.send(ops, timeout=8.0)
    return {'ok': result.get('ok', False), 'pushed': report,
            'latency_ms': round(result.get('latency_ms', 0.0), 1)}


def ensure_track(bridge: Bridge, name: str) -> int:
    """Find a track by name, or add one. Returns its index."""
    for row in bridge.tracks():
        if row.get('name', '').strip().lower() == name.strip().lower():
            return int(row.get('index', 0))
    result = bridge.call('add_track', name=name)
    return int(result['flat'].get('track', 0))


def transport(bridge: Bridge, action: str = 'play',
              beat: Optional[float] = None) -> Dict[str, str]:
    params: Dict[str, Any] = {'action': action}
    if beat is not None:
        params['beat'] = beat
    return dict(bridge.call('transport', **params).get('flat', {}))


def start_bridge(project: Optional[str] = None, inject: bool = False,
                 root: Optional[Path] = None) -> Dict[str, Any]:
    """Install the Lua script and start (or inject) REAPER. One call."""
    from .bridge import Bridge as _Bridge
    from .bridge import find_reaper, install_script, launch_reaper

    exe = find_reaper()
    if exe is None:
        return {'ok': False,
                'error': 'REAPER not found. Set REAPER_PATH or pass --reaper.'}
    script = install_script(Path(__file__).with_name('ra_bridge.lua'), root=root)
    status = launch_reaper(script, project=project, inject=inject, exe=exe)
    return {'ok': True, 'script': str(script), 'reaper': exe,
            'project': status.project, 'tracks': status.tracks,
            'version': status.version}


# -- parameter setting ----------------------------------------------------


def _first_number(text: str) -> Optional[float]:
    import re

    match = re.search(r'-?\d+(?:\.\d+)?', text or '')
    return float(match.group()) if match else None


def set_param_by_text(bridge: Bridge, track: int, fx: int, name: str,
                      target: float, iterations: int = 14) -> Dict[str, Any]:
    """Set a plugin parameter by its *displayed* value ("150", "-1.5", "35").

    Hosts expose parameters only as a 0..1 normalised value, and every plugin
    maps that differently - REaEQ's "freq" is neither linear nor a plain log
    over 20 Hz..20 kHz, so a hand-derived formula lands on 181 Hz when you asked
    for 90. Binary-searching the normalised value against the formatted string
    the plugin itself reports is exact, needs no per-plugin knowledge, and costs
    about a dozen bridge calls.
    """
    low, high = 0.0, 1.0
    best = None
    for _ in range(iterations):
        middle = (low + high) / 2.0
        result = bridge.call('fx_set_param', track=track, fx=fx,
                             param=name, value=middle)
        if not result.get('ok'):
            return {'ok': False, 'error': result.get('error')}
        current = _first_number(result.get('flat', {}).get('value', ''))
        if current is None:
            return {'ok': False, 'error': 'parameter is not numeric'}
        best = current
        if abs(current - target) <= max(0.01, abs(target) * 0.002):
            break
        if current < target:
            low = middle
        else:
            high = middle
    return {'ok': True, 'value': best, 'target': target}
