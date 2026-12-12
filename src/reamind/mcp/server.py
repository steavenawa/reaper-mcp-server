"""The MCP tool surface: what the model gets to work with.

Design rule: **tools, not opinions.** Nothing here decides what a piece should
sound like. The server exposes

* reads (project structure, notes, analysis, measurements, diagnostics),
* edit primitives (transpose, quantise, add/delete notes, chords, tempo, mixer),
* a preview/commit/undo pair that lets the model measure an edit before and
  after it lands,
* the REAPER bridge (live read, live write, any raw op).

The model composes those. The rule engine in ``critic.rules`` is offered as one
more read - its findings include the ops that would address them - so a model
can start from a measurement-based hint or ignore it entirely.
"""

from __future__ import annotations

import argparse
import json
import math
from typing import Any, Dict, List, Optional, Sequence

from mcp.server.fastmcp import FastMCP

from ..analysis.engine import analyse
from ..core.model import Note, Project
from ..critic import feedback
from ..critic.ops import apply_ops as apply_ops_impl
from ..critic.types import Op
from ..critic.verify import measure as measure_metrics
from ..critic.verify import penalty as penalty_metric
from ..session import get_session


def _clean(value: Any) -> Any:
    """JSON-safe: non-finite floats become null instead of Infinity."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    return value


def _json(payload: Any) -> str:
    return json.dumps(_clean(payload), ensure_ascii=False)


def _error(message: str, **extra) -> str:
    return _json({'ok': False, 'error': message, **extra})


def _ops_from(raw: Any) -> List[Op]:
    """Accept the several shapes a model naturally produces for an op list."""
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        raw = json.loads(text)
    if isinstance(raw, dict):
        raw = raw.get('ops', [raw])
    out: List[Op] = []
    for item in raw:
        if isinstance(item, Op):
            out.append(item)
        elif isinstance(item, str):
            out.append(Op.from_dict(json.loads(item)))
        elif isinstance(item, dict):
            # Tolerate {"kind": ...} and {"op": ...} and bare {"transpose": {...}}.
            if 'kind' not in item and 'op' in item:
                item = {'kind': item['op'], 'params': item.get('params', {})}
            elif 'kind' not in item and len(item) == 1:
                key, value = next(iter(item.items()))
                item = {'kind': key, 'params': value if isinstance(value, dict) else {}}
            out.append(Op.from_dict(item))
        else:
            raise ValueError(f'unsupported op {item!r}')
    return out


def create_server() -> FastMCP:
    server = FastMCP('reamind')

    # ------------------------------------------------------------------
    # project / read
    # ------------------------------------------------------------------

    @server.tool()
    def open_project(path: str) -> str:
        """Open a REAPER .rpp project. All other tools act on this project.

        Args:
            path: absolute path to a .RPP file.
        """
        try:
            session = get_session()
            project = session.open(path)
            return _json({'ok': True, 'session': session.describe(),
                          'project': project.summary()})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def session_info() -> str:
        """What is open right now, how deep the undo stack is, and labels."""
        return _json({'ok': True, 'session': get_session().describe()})

    @server.tool()
    def project_summary() -> str:
        """Tempo, time signature, track count, note count, bars, and REAPER key
        signature if the project carries one."""
        try:
            session = get_session()
            project = session.require()
            payload = project.summary()
            signature = project.key_signature
            payload['key_signature'] = signature.to_dict() if signature else None
            payload['markers'] = [marker.to_dict() for marker in project.markers[:32]]
            payload['source'] = session.path or 'live'
            return _json({'ok': True, 'project': payload})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def tracks() -> str:
        """Every track with its inferred role, register and note count.

        Roles are inferred from the track name, the instrument plugin and the
        register, because most sketches do not label their parts.
        """
        try:
            project = get_session().require()
            out = []
            for track in project.tracks:
                notes = track.notes
                entry = {
                    'index': track.index,
                    'name': track.name,
                    'role': track.role_guess(),
                    'instrument': track.instrument,
                    'fx': track.fx[:8],
                    'volume': round(track.volume, 4),
                    'pan': round(track.pan, 4),
                    'mute': track.mute,
                    'solo': track.solo,
                    'notes': len(notes),
                    'parts': len(track.parts),
                }
                if notes:
                    pitches = [note.pitch for note in notes]
                    entry['range'] = [min(pitches), max(pitches)]
                    entry['mean_pitch'] = round(sum(pitches) / len(pitches), 1)
                out.append(entry)
            return _json({'ok': True, 'tracks': out})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def notes(track: Optional[int] = None, start: Optional[float] = None,
              end: Optional[float] = None, limit: int = 400) -> str:
        """Notes in project beats. Filter by track index or beat range.

        Args:
            track: track index, or omit for all tracks.
            start: first beat to include.
            end: beat to stop at.
            limit: maximum notes returned (default 400).
        """
        try:
            project = get_session().require()
            selected = []
            for entry in project.tracks:
                if track is not None and entry.index != track:
                    continue
                for note in entry.notes:
                    if start is not None and note.start < start - 1e-9:
                        continue
                    if end is not None and note.start >= end - 1e-9:
                        continue
                    selected.append(note)
            selected.sort(key=lambda note: (note.start, note.pitch))
            truncated = len(selected) > limit
            payload = [{'start': round(note.start, 4),
                        'duration': round(note.duration, 4),
                        'pitch': note.pitch,
                        'velocity': note.velocity,
                        'channel': note.channel,
                        'track': note.track} for note in selected[:limit]]
            return _json({'ok': True, 'count': len(selected),
                          'truncated': truncated, 'notes': payload})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def analyze(include_chords: bool = True, max_chords: int = 64) -> str:
        """Full analysis: key, chords, roman numerals, rhythm, style, arrangement.

        This is the main read. Everything in it is measured from the notes; the
        ``key`` block reports whether it came from REAPER or was inferred.

        Args:
            include_chords: include the chord timeline.
            max_chords: cap the chord list (the full list is available through
                harmony_report).
        """
        try:
            project = get_session().require()
            analysis = analyse(project)
            payload = analysis.to_dict(include_chords=False)
            payload['brief'] = analysis.brief()
            if include_chords:
                payload['chords'] = [
                    {'start': round(chord.start, 3),
                     'duration': round(chord.duration, 3),
                     'label': chord.label,
                     'roman': reading.roman,
                     'function': reading.function,
                     'confidence': round(chord.confidence, 2)}
                    for chord, reading in zip(analysis.chords,
                                              analysis.harmony.readings)][:max_chords]
                payload['chords_total'] = len(analysis.chords)
            payload['ok'] = True
            return _json(payload)
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def harmony_report() -> str:
        """Chords as roman numerals, functions, cadences, borrowed chords and
        parallel-perfect pairs."""
        try:
            project = get_session().require()
            analysis = analyse(project)
            return _json({'ok': True, 'key': analysis.key.to_dict(),
                          'harmony': analysis.harmony.to_dict()})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def style_report() -> str:
        """Style / genre estimate with the features that drove it, plus runners-up.

        Deliberately explainable: ``drivers`` lists which measured features pushed
        the answer, so a suggestion can cite the reason instead of the label.
        """
        try:
            project = get_session().require()
            analysis = analyse(project)
            return _json({'ok': True, 'style': analysis.style.to_dict(),
                          'sentence': analysis.style.sentence()})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def rhythm_report() -> str:
        """Swing, syncopation, density, quantisation drift and velocity spread."""
        try:
            project = get_session().require()
            analysis = analyse(project)
            return _json({'ok': True, 'rhythm': analysis.rhythm.to_dict()})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def measure() -> str:
        """The objective metrics an edit can be judged on, plus the penalty score.

        Metrics: major_collisions, holes, stasis_bars, density_imbalance,
        parallel_perfects, chorus_ready_closure, chromatic_ratio, chord_variety,
        harmonic_rhythm, quantize_error, velocity_std, note_density,
        style_confidence, tempo, bars, notes. ``penalty`` weights only things that
        are wrong in essentially any style (collisions, holes, static harmony,
        unresolved endings), so it is safe to use as a score.
        """
        try:
            project = get_session().require()
            analysis = analyse(project)
            metrics = measure_metrics(project, analysis)
            style = analysis.style.primary.style
            return _json({'ok': True, 'style': style,
                          'penalty': round(penalty_metric(metrics, style), 4),
                          'metrics': {name: round(value, 4)
                                      for name, value in metrics.items()}})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def critique(limit: int = 12) -> str:
        """Measured diagnostics, each with evidence and *suggested* edits.

        Suggestions are options, not instructions: preview any of them (or your
        own ops) with preview_edits before applying. Aesthetic advice carries no
        ops at all on purpose - that call is yours.
        """
        try:
            project = get_session().require()
            analysis = analyse(project)
            findings = feedback.suggest(analysis, project, limit=limit)
            return _json({'ok': True, 'count': len(findings),
                          'findings': findings,
                          'hint': 'Findings include suggested ops. Pass them to '
                                  'preview_edits to measure the effect, then '
                                  'apply_edits to commit.'})
        except Exception as error:
            return _error(str(error))

    # ------------------------------------------------------------------
    # editing
    # ------------------------------------------------------------------

    @server.tool()
    def preview_edits(ops: Any) -> str:
        """Measure what a list of edits would do, WITHOUT touching the project.

        Args:
            ops: list of {"kind": ..., "params": {...}}. Kinds: transpose,
                octave, quantize, humanize, velocity, delete, add_notes,
                replace_chord, set_tempo, set_track.

        Returns changed metrics, the penalty before/after, and warnings about
        side effects. Use this before every non-trivial edit.
        """
        try:
            project = get_session().require()
            parsed = _ops_from(ops)
            result = feedback.preview(project, [op.to_dict() for op in parsed])
            return _json({'ok': True, 'preview': result.to_dict()})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def apply_edits(ops: Any) -> str:
        """Apply edits to the open project. Reversible with undo().

        Args:
            ops: same shape as preview_edits.
        """
        try:
            session = get_session()
            project = session.require()
            parsed = _ops_from(ops)
            session.push_undo('apply_edits')
            result = apply_ops_impl(project, [op.to_dict() for op in parsed])
            project.invalidate_notes()
            return _json({'ok': True, 'touched': result, 'ops': len(parsed),
                          'undo_depth': len(session.history)})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def undo() -> str:
        """Undo the last apply_edits (or any other mutation)."""
        try:
            session = get_session()
            label = session.undo()
            if label is None:
                return _json({'ok': False, 'error': 'nothing to undo'})
            return _json({'ok': True, 'undone': label,
                          'undo_depth': len(session.history)})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def save_project(path: Optional[str] = None) -> str:
        """Write the project back to its .rpp (or to ``path``).

        Only the MIDI event blocks of tracks that have parts are rewritten;
        plugin state, routing and envelopes are preserved byte for byte.
        """
        try:
            session = get_session()
            return _json({'ok': True, **session.save(path)})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def export_midi(path: str, track: Optional[int] = None) -> str:
        """Export the project (or one track) as a Standard MIDI File."""
        try:
            session = get_session()
            return _json({'ok': True, **session.export_midi(path, track)})
        except Exception as error:
            return _error(str(error))

    # -- primitives ----------------------------------------------------

    def _quick(op: str, **params) -> str:
        try:
            session = get_session()
            project = session.require()
            session.push_undo(op)
            touched = apply_ops_impl(project, [{'kind': op, 'params': params}])
            project.invalidate_notes()
            return _json({'ok': True, 'op': op, 'touched': touched,
                          'undo_depth': len(session.history)})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def transpose(track: Optional[Any] = None, semitones: int = 0,
                  start: Optional[float] = None, end: Optional[float] = None) -> str:
        """Shift pitches by semitones. ``track`` accepts an index, a name
        substring, a role ("bass"), or null for every track."""
        return _quick('transpose', track=track, semitones=semitones,
                      start=start, end=end)

    @server.tool()
    def octave_shift(track: Optional[Any] = None, octaves: int = 1) -> str:
        """Move a part up or down by whole octaves (the usual fix for two parts
        fighting over the same register)."""
        return _quick('octave', track=track, octaves=octaves)

    @server.tool()
    def quantize(track: Optional[Any] = None, grid: float = 0.25,
                 strength: float = 1.0) -> str:
        """Snap onsets to a grid. ``grid`` is in beats (0.25 = 1/16); strength
        0..1 moves only part of the way."""
        return _quick('quantize', track=track, grid=grid, strength=strength)

    @server.tool()
    def humanize(track: Optional[Any] = None, amount: float = 0.012,
                 velocity: int = 4) -> str:
        """Add deterministic micro-timing and velocity spread.

        Deterministic on purpose: the same edit always measures the same, so a
        preview is meaningful.
        """
        return _quick('humanize', track=track, amount=amount, velocity=velocity)

    @server.tool()
    def set_velocity(track: Optional[Any] = None, delta: int = 0,
                     scale: float = 1.0) -> str:
        """Adjust velocities: scale then offset, clamped to 1..127."""
        return _quick('velocity', track=track, delta=delta, scale=scale,
                      start=None, end=None)

    @server.tool()
    def delete_notes(track: Optional[Any] = None, start: float = 0.0,
                     end: float = 0.0) -> str:
        """Remove notes that start in [start, end) beats."""
        return _quick('delete', track=track, start=start, end=end)

    @server.tool()
    def insert_notes(track: int = 0, notes: Any = None) -> str:
        """Insert notes: [{"start","duration","pitch","velocity"}] in beats.

        Args:
            track: target track index.
            notes: JSON list or JSON string.
        """
        try:
            payload = json.loads(notes) if isinstance(notes, str) else notes
            return _quick('add_notes', track=track, notes=payload)
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def replace_chord(track: Any = None, start: float = 0.0, end: float = 0.0,
                      root: int = 0, quality: str = 'maj') -> str:
        """Rewrite one span with a new chord voicing.

        Args:
            root: pitch class 0-11 (0 = C).
            quality: maj, min, dim, aug, sus2, sus4, 5, 6, 7, maj7, m7, dim7,
                m7b5, add9, 9, maj9, m9, 11, 13, 7sus4 ...
        """
        return _quick('replace_chord', track=track, start=start, end=end,
                      root=root, quality=quality)

    @server.tool()
    def set_tempo(bpm: float) -> str:
        """Set the project tempo (single constant tempo)."""
        return _quick('set_tempo', bpm=bpm)

    @server.tool()
    def set_track(track: Any = None, volume: Optional[float] = None,
                  pan: Optional[float] = None, mute: Optional[bool] = None) -> str:
        """Mixer-side edit: volume (linear), pan (-1..1), mute."""
        return _quick('set_track', track=track, volume=volume, pan=pan, mute=mute)

    # ------------------------------------------------------------------
    # REAPER bridge
    # ------------------------------------------------------------------

    @server.tool()
    def reaper_start(project: Optional[str] = None, inject: bool = False) -> str:
        """Install the ReaScript bridge into REAPER and start (or attach to) it.

        Args:
            project: optional .rpp to open in REAPER.
            inject: attach to an already running REAPER instead of starting one.
        """
        try:
            from ..reaper import live

            info = live.start_bridge(project=project, inject=inject)
            if info.get('ok'):
                from ..reaper.bridge import Bridge

                get_session().bridge = Bridge()
            return _json(info)
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def reaper_status() -> str:
        """Is REAPER answering, what is playing, and what is the round-trip cost."""
        try:
            from ..reaper.bridge import Bridge

            bridge = Bridge()
            status = bridge.status
            return _json({'ok': status.alive,
                          'alive': status.alive,
                          'project': status.project,
                          'tracks': status.tracks,
                          'tempo': status.tempo,
                          'playing': status.playing,
                          'cursor': status.cursor,
                          'version': status.version,
                          'latency': bridge.latency_stats()})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def reaper_sync() -> str:
        """Read the live REAPER project into the session (authoritative).

        Use this after editing in REAPER so the analysis sees what is really
        there, including changes no .rpp on disk knows yet.
        """
        try:
            from ..reaper import live
            from ..reaper.bridge import Bridge

            bridge = Bridge()
            if not bridge.status.alive:
                return _error('REAPER bridge is not running; call reaper_start()')
            snap = live.snapshot(bridge)
            session = get_session()
            session.adopt(snap.project, 'reaper sync')
            session.bridge = bridge
            return _json({'ok': True, 'snapshot': snap.to_dict(),
                          'project': snap.project.summary()})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def reaper_push(tracks: Optional[Any] = None) -> str:
        """Write the session's MIDI into REAPER, one consolidated item per track.

        This replaces the MIDI items on the tracks it touches (inside a single
        undo block in REAPER). ``tracks`` accepts indexes, names, or null for all.
        """
        try:
            from ..reaper import live
            from ..reaper.bridge import Bridge

            session = get_session()
            project = session.require()
            bridge = Bridge()
            if not bridge.status.alive:
                return _error('REAPER bridge is not running; call reaper_start()')
            if tracks is None:
                indexes = [track.index for track in project.tracks if track.parts]
            elif isinstance(tracks, (int, str)):
                indexes = _resolve_track_indexes(project, tracks)
            else:
                indexes = []
                for selector in tracks:
                    indexes.extend(_resolve_track_indexes(project, selector))
            result = live.push_tracks(bridge, project, indexes)
            return _json({'ok': result.get('ok', False), **result})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def reaper_transport(action: str = 'play', beat: Optional[float] = None) -> str:
        """Transport control: play, stop, pause, record, or seek with ``beat``."""
        try:
            from ..reaper import live
            from ..reaper.bridge import Bridge

            bridge = Bridge()
            if not bridge.status.alive:
                return _error('REAPER bridge is not running; call reaper_start()')
            return _json({'ok': True,
                          **live.transport(bridge, action, beat)})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def reaper_call(op: str, params: Optional[Any] = None) -> str:
        """Escape hatch: send a raw bridge op and get its rows back.

        Ops: ping, state, tracks, items, notes, write_midi, transport,
        set_track, add_track, set_tempo, markers, add_marker, midi_scale,
        set_midi_scale, render, undo, run_action, quit.
        """
        try:
            from ..reaper.bridge import Bridge

            bridge = Bridge()
            if not bridge.status.alive:
                return _error('REAPER bridge is not running; call reaper_start()')
            payload = json.loads(params) if isinstance(params, str) else (params or {})
            result = bridge.call(op, **payload)
            return _json({'ok': result.get('ok', False),
                          'columns': result.get('columns', []),
                          'rows': result.get('rows', [])[:2000],
                          'latency_ms': round(result.get('latency_ms', 0.0), 1),
                          'error': result.get('error')})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def reaper_scale() -> str:
        """REAPER's own MIDI editor scale (its native notion of mode).

        Returns scale_root / scale_type, or available=0 when the MIDI editor is
        closed. This is the closest thing REAPER exposes to a mode; there is no
        API for the notation key signature in 7.86, which is why an .rpp's
        <KEYSIG chunk is read instead when a project file is open.
        """
        try:
            from ..reaper.bridge import Bridge

            bridge = Bridge()
            if not bridge.status.alive:
                return _error('REAPER bridge is not running; call reaper_start()')
            result = bridge.call('midi_scale')
            return _json({'ok': True, 'scale': result.get('flat', {})})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def samples(directory: str, pattern: str = '', limit: int = 40) -> str:
        """Measure the audio files in a folder: duration, level, centroid, pitch.

        A measured listing is how you choose a one-shot instead of guessing from
        its filename - and the estimated fundamental tells you whether a kick is
        going to fight the bass.

        Args:
            directory: folder to scan (recursive).
            pattern: optional filename substring.
            limit: maximum entries.
        """
        try:
            from ..analysis.preview import list_samples

            rows = list_samples(directory, pattern, limit)
            return _json({'ok': True, 'count': len(rows), 'samples': rows})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def sample_preview(path: str, play: bool = False, png: Optional[str] = None,
                       seconds: float = 4.0) -> str:
        """Measure one sample, optionally draw it and audition it.

        Args:
            path: audio file.
            play: drop it on a scratch track in REAPER, play it, clean up.
            png: write a waveform + log-frequency spectrum image here.
            seconds: audition length.
        """
        try:
            from ..analysis.preview import audition, describe, render_preview

            report = describe(path)
            payload = {'ok': report.facts.ok, **report.to_dict()}
            if not report.facts.ok:
                return _json(payload)
            if png:
                payload['preview_png'] = render_preview(path, png)
            if play:
                from ..reaper.bridge import Bridge

                bridge = Bridge()
                if not bridge.status.alive:
                    payload['audition'] = {'ok': False,
                                           'error': 'REAPER bridge is not running'}
                else:
                    payload['audition'] = audition(bridge, path, seconds)
            return _json(payload)
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def library_find(name: Optional[str] = None, pack: Optional[str] = None,
                     min_duration: Optional[float] = None,
                     max_duration: Optional[float] = None,
                     note: Optional[str] = None,
                     min_centroid: Optional[float] = None,
                     max_centroid: Optional[float] = None,
                     onsets: Optional[str] = None,
                     deep_only: bool = False,
                     order: str = 'duration', limit: int = 30) -> str:
        """Query the indexed sample library.

        Index a folder once with library_scan, then ask for material by what it
        is: "one-shots under a second with a bright centre of mass", "loops
        between 4 and 9 seconds", "samples whose fundamental is F#1".

        Args:
            name / pack: filename or top-level folder substring.
            min_duration / max_duration: seconds.
            note: exact note name from the pitch estimate, e.g. "F#1".
            min_centroid / max_centroid: spectral centroid in Hz.
            onsets: "one" for one-shots, "many" for loops and phrases.
            deep_only: only files already measured (tier 2).
            order: duration | size | centroid_hz | rms_db | name.
        """
        try:
            from ..library import Library

            library = Library()
            rows = library.search(name=name, pack=pack, min_duration=min_duration,
                                  max_duration=max_duration, note=note,
                                  min_centroid=min_centroid,
                                  max_centroid=max_centroid, onsets=onsets,
                                  deep_only=deep_only, limit=limit, order=order)
            return _json({'ok': True, 'count': len(rows), 'samples': rows})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def library_scan(root: str = 'F:/packs', limit: Optional[int] = None) -> str:
        """Index a folder tree (tier 1: duration, rate, channels, size).

        Incremental - files whose size and mtime are unchanged are skipped - so
        re-running after adding packs is cheap. A six-figure library takes a few
        minutes the first time.
        """
        try:
            from ..library import Library

            library = Library()
            result = library.scan(root, limit=limit)
            return _json({'ok': True, **result.to_dict(),
                          'stats': library.stats()})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def library_stats() -> str:
        """What the index currently holds: file count, packs, longest files."""
        try:
            from ..library import Library

            return _json({'ok': True, **Library().stats()})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def library_measure(name: Optional[str] = None, pack: Optional[str] = None,
                        limit: int = 20) -> str:
        """Deep-measure matching files (tier 2: level, centroid, pitch, tempo).

        Measuring is per-file work, so it is a separate step from searching:
        search first, measure only what you intend to use.
        """
        try:
            from ..library import Library

            library = Library()
            rows = library.search(name=name, pack=pack, limit=limit)
            paths = [row['path'] for row in rows]
            count = library.measure(paths)
            return _json({'ok': True, 'measured': count, 'paths': paths})
        except Exception as error:
            return _error(str(error))

    # ------------------------------------------------------------------
    # plugins: read and drive any instrument or effect
    # ------------------------------------------------------------------

    def _bridge():
        from ..reaper.bridge import Bridge

        bridge = Bridge()
        if not bridge.status.alive:
            raise RuntimeError('REAPER bridge is not running; call reaper_start()')
        return bridge

    @server.tool()
    def plugins(track: int) -> str:
        """List the FX chain of a track: index, name, bypass, preset, param count.

        This is the entry point for programming an instrument or an effect that
        has no project-level settings of its own.
        """
        try:
            rows = _bridge().call('fx_list', track=track)['rows']
            return _json({'ok': True, 'track': track, 'plugins': rows})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def plugin_params(track: int, fx: int, search: Optional[str] = None,
                      limit: int = 200) -> str:
        """Read a plugin's parameters: name, normalised value, formatted value.

        Args:
            track: track index.
            fx: FX slot index (see plugins()).
            search: optional substring filter, e.g. "Filter" or "Envelope".
            limit: how many to return (default 200).

        A synth like Vital exposes ~3000 parameters; filtering by name is how you
        find the dozen that matter.
        """
        try:
            result = _bridge().call('fx_params', track=track, fx=fx, limit=4000)
            rows = result['rows']
            if search:
                needle = search.lower()
                rows = [row for row in rows if needle in row.get('name', '').lower()]
            return _json({'ok': True, 'track': track, 'fx': fx,
                          'total': len(result['rows']), 'matched': len(rows),
                          'params': rows[:limit]})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def plugin_set_param(track: int, fx: int, param: Any, value: float) -> str:
        """Set a parameter by normalised value (0..1) or by name substring.

        Args:
            param: parameter index or a name substring such as "Filter 1 Cutoff".
            value: normalised 0..1.
        """
        try:
            result = _bridge().call('fx_set_param', track=track, fx=fx,
                                    param=param, value=value)
            return _json({'ok': result.get('ok', False),
                          'value': result.get('flat', {}).get('value'),
                          'error': result.get('error')})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def plugin_set_text(track: int, fx: int, param: str, value: float) -> str:
        """Set a parameter by its *displayed* value: 250 (ms), -6 (dB), 35 (%).

        The plugin's own formatting is binary-searched, so this works without
        knowing how the host maps the parameter internally.
        """
        try:
            from ..reaper.live import set_param_by_text

            result = set_param_by_text(_bridge(), track, fx, param, value)
            return _json({'ok': result.get('ok', False), **result})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def plugin_set_label(track: int, fx: int, param: str, label: str) -> str:
        """Set a choice parameter by the text it displays, e.g. "On", "24dB", "Aux".

        Args:
            param: parameter name substring.
            label: the visible option text.
        """
        try:
            result = _bridge().call('fx_set_param_label', track=track, fx=fx,
                                    param=param, label=label)
            return _json({'ok': result.get('ok', False),
                          'value': result.get('flat', {}).get('value'),
                          'error': result.get('error')})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def plugin_add(track: int, name: str) -> str:
        """Add a plugin to a track's chain. ``name`` is what REAPER shows, e.g.
        "Vital", "OTT", "Kontakt 8 (Native Instruments)"."""
        try:
            result = _bridge().call('fx_add', track=track, name=name)
            return _json({'ok': result.get('ok', False), **result.get('flat', {}),
                          'error': result.get('error')})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def plugin_show(track: int, fx: int) -> str:
        """Open a plugin's floating window (needed for editors that only accept
        drag-and-drop, such as loading a Kontakt library)."""
        try:
            result = _bridge().call('fx_show', track=track, fx=fx, flag=3)
            return _json({'ok': result.get('ok', False)})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def plugin_named_parm(track: int, fx: int, name: str,
                          value: Optional[str] = None) -> str:
        """Read (or write) a plugin's *named* configuration value.

        This is how plugin-specific state that is not an automatable parameter is
        set - for example ReaSamplOmatic5000's sample path is "FILE0".
        """
        try:
            params = {'track': track, 'fx': fx, 'name': name}
            if value is not None:
                params['value'] = value
            result = _bridge().call('fx_named_parm', **params)
            return _json({'ok': result.get('ok', False), **result.get('flat', {})})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def master_plugins() -> str:
        """List the master track's FX chain."""
        try:
            return _json({'ok': True,
                          'plugins': _bridge().call('master_fx_list')['rows']})
        except Exception as error:
            return _error(str(error))

    @server.tool()
    def master_set_text(fx: int, param: str, value: float) -> str:
        """Set a master-chain parameter by displayed value (e.g. limiter -1.0 dB)."""
        try:
            from ..reaper.live import _first_number

            bridge = _bridge()
            low, high = 0.0, 1.0
            landed = None
            for _ in range(14):
                middle = (low + high) / 2
                result = bridge.call('master_fx_set_param', fx=fx,
                                     param=param, value=middle)
                current = _first_number(result.get('flat', {}).get('value', ''))
                if current is None:
                    return _error('parameter is not numeric')
                landed = current
                if abs(current - value) <= max(0.01, abs(value) * 0.002):
                    break
                if current < value:
                    low = middle
                else:
                    high = middle
            return _json({'ok': True, 'param': param, 'value': landed})
        except Exception as error:
            return _error(str(error))

    return server


def _resolve_track_indexes(project: Project, selector: Any) -> List[int]:
    if isinstance(selector, int):
        return [selector]
    needle = str(selector).lower()
    out = []
    for track in project.tracks:
        if (needle in track.name.lower() or needle in track.instrument.lower()
                or needle == track.role_guess()):
            out.append(track.index)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--open', help='project to open at startup')
    args = parser.parse_args()

    if args.open:
        try:
            get_session().open(args.open)
        except Exception as error:  # keep the server up; the model can retry
            print(f'could not open {args.open}: {error}')

    create_server().run(transport='stdio')


if __name__ == '__main__':
    main()
