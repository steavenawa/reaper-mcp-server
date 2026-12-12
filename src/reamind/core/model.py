"""The musical model: tempo map, notes, parts, tracks, project.

Everything downstream (theory, analysis, critic) works in **beats**, never
seconds, because beats are what stays meaningful under a tempo change. Seconds
are only used at the two boundaries: reading REAPER item positions and writing
them back.

``TempoMap`` handles constant tempo exactly and linear ramps approximately
(piecewise-linear BPM integrates to a trapezoid), which matches how REAPER
stores ``PT`` envelope points closely enough that bar lines do not drift on any
real project.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple


@dataclass(slots=True)
class Note:
    """One sounding note, positioned in project beats.

    Mutable on purpose: the critic's fixes (transpose, quantise, nudge) edit
    notes in place on a *copy* of the score, which is how a patch is verified
    before it is allowed to touch the real project.
    """

    start: float
    duration: float
    pitch: int
    velocity: int = 100
    channel: int = 0
    #: index into Project.tracks, filled in when a part is attached
    track: int = -1

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def name(self) -> str:
        return pitch_name(self.pitch)

    def transposed(self, semitones: int) -> 'Note':
        return Note(self.start, self.duration, self.pitch + semitones,
                    self.velocity, self.channel, self.track)


PITCH_NAMES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')
FLAT_NAMES = ('C', 'Db', 'D', 'Eb', 'E', 'F', 'Gb', 'G', 'Ab', 'A', 'Bb', 'B')


def pitch_name(pitch: int, flats: bool = False) -> str:
    return f'{(FLAT_NAMES if flats else PITCH_NAMES)[pitch % 12]}{pitch // 12 - 1}'


def pitch_class(pitch: int) -> int:
    return pitch % 12


class TempoMap:
    """Piecewise-linear tempo map in seconds <-> quarter notes.

    ``points`` is ``[(time_seconds, bpm), ...]`` sorted by time and starting at
    or before the first musical event. A single point means constant tempo.
    """

    def __init__(self, points: Optional[Sequence[Tuple[float, float]]] = None):
        pts = sorted((float(t), float(b)) for t, b in (points or [(0.0, 120.0)]))
        if not pts:
            pts = [(0.0, 120.0)]
        self.points: List[Tuple[float, float]] = pts
        # cumulative beats at each point, so both directions are a bisect away
        self._times = [t for t, _ in pts]
        self._bpms = [b for _, b in pts]
        self._beats: List[float] = [0.0]
        for i in range(1, len(pts)):
            t0, b0 = pts[i - 1]
            t1, b1 = pts[i]
            self._beats.append(self._beats[-1] + 0.5 * (b0 + b1) / 60.0 * (t1 - t0))

    # -- queries -----------------------------------------------------------

    @property
    def initial_bpm(self) -> float:
        return self._bpms[0]

    @property
    def is_constant(self) -> bool:
        return len(self.points) == 1 or all(
            abs(b - self._bpms[0]) < 1e-6 for b in self._bpms
        )

    def bpm_at(self, seconds: float) -> float:
        if len(self.points) == 1:
            return self._bpms[0]
        i = bisect.bisect_right(self._times, seconds) - 1
        i = max(0, min(i, len(self.points) - 1))
        if i >= len(self.points) - 1:
            return self._bpms[-1]
        t0, b0 = self.points[i]
        t1, b1 = self.points[i + 1]
        if t1 <= t0:
            return b1
        frac = (seconds - t0) / (t1 - t0)
        return b0 + (b1 - b0) * max(0.0, min(1.0, frac))

    def beat_at(self, seconds: float) -> float:
        if len(self.points) == 1:
            return seconds * self._bpms[0] / 60.0
        if seconds <= self._times[0]:
            return (seconds - self._times[0]) * self._bpms[0] / 60.0 + self._beats[0]
        i = bisect.bisect_right(self._times, seconds) - 1
        i = max(0, min(i, len(self.points) - 1))
        if i >= len(self.points) - 1:
            tail_t, tail_b = self.points[-1]
            return self._beats[-1] + (seconds - tail_t) * self._bpms[-1] / 60.0
        t0, b0 = self.points[i]
        t1, b1 = self.points[i + 1]
        dt = seconds - t0
        span = t1 - t0
        slope = (b1 - b0) / span if span > 0 else 0.0
        return self._beats[i] + (b0 * dt + 0.5 * slope * dt * dt) / 60.0

    def time_at(self, beat: float) -> float:
        if len(self.points) == 1:
            return beat * 60.0 / self._bpms[0]
        i = bisect.bisect_right(self._beats, beat) - 1
        i = max(0, min(i, len(self._beats) - 1))
        target = beat - self._beats[i]
        b0 = self._bpms[i]
        if i >= len(self.points) - 1:
            return self.points[-1][0] + target * 60.0 / b0
        t0, _ = self.points[i]
        b1 = self._bpms[i + 1]
        span = self.points[i + 1][0] - t0
        if span <= 0:
            return t0
        slope = (b1 - b0) / span
        # target_beats = (b0*dt + 0.5*slope*dt^2)/60  ->  solve for dt
        if abs(slope) < 1e-9:
            return t0 + target * 60.0 / b0
        a = 0.5 * slope / 60.0
        b = b0 / 60.0
        c = -target
        disc = b * b - 4 * a * c
        if disc < 0:
            return t0
        dt = (-b + math.sqrt(disc)) / (2 * a)
        return t0 + dt

    def describe(self) -> str:
        if self.is_constant:
            return f'{self._bpms[0]:g} BPM (constant)'
        return f'{self._bpms[0]:g} BPM -> {self._bpms[-1]:g} BPM ({len(self.points)} points)'


@dataclass
class Part:
    """One media item's musical content (usually a single MIDI take)."""

    name: str
    kind: str                       # 'midi' | 'audio' | 'empty'
    start_beat: float
    length_beats: float
    notes: List[Note] = field(default_factory=list)
    #: source file for audio parts, absolute path when known
    file_path: str = ''
    item_index: int = -1
    take_index: int = 0
    muted: bool = False
    playrate: float = 1.0
    #: for MIDI: ticks per quarter note in the source
    ppq: int = 960

    @property
    def note_count(self) -> int:
        return len(self.notes)

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.length_beats

    def __bool__(self) -> bool:
        return bool(self.notes) or self.kind == 'audio'


@dataclass
class Track:
    index: int                          # 0-based position in the project
    name: str
    volume: float = 1.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    is_folder: bool = False
    folder_depth: int = 0
    main_send: bool = True
    parent: Optional[int] = None        # index of the enclosing folder track
    receives_from: List[int] = field(default_factory=list)
    fx: List[str] = field(default_factory=list)
    instrument: str = ''
    parts: List[Part] = field(default_factory=list)
    color: Optional[int] = None

    @property
    def notes(self) -> List[Note]:
        return [n for part in self.parts for n in part.notes]

    @property
    def is_midi(self) -> bool:
        return any(p.kind == 'midi' for p in self.parts)

    @property
    def is_audio(self) -> bool:
        return any(p.kind == 'audio' for p in self.parts)

    def role_guess(self) -> str:
        """Instrument/role inferred from name, FX and register.

        Used by the style and arrangement analysis when a project has no
        metadata - which is the normal case for a project someone sketched.
        """
        low = self.name.lower()
        for needle, role in NAME_ROLES:
            if needle in low:
                return role
        if self.instrument:
            ins = self.instrument.lower()
            for needle, role in NAME_ROLES:
                if needle in ins:
                    return role
        notes = self.notes
        if notes:
            mean = sum(n.pitch for n in notes) / len(notes)
            if mean < 48:
                return 'bass'
            if mean > 72:
                return 'lead'
            return 'pad'
        return 'audio' if self.is_audio else 'unknown'


NAME_ROLES: Tuple[Tuple[str, str], ...] = (
    ('kick', 'kick'), ('sub', 'bass'), ('808', 'bass'), ('bass', 'bass'),
    ('basso', 'bass'), ('snare', 'snare'), ('clap', 'snare'), ('rim', 'snare'),
    ('hat', 'hat'), ('hihat', 'hat'), ('hi-hat', 'hat'), ('cymbal', 'hat'),
    ('crash', 'hat'), ('ride', 'hat'), ('perc', 'perc'), ('drum', 'drums'),
    ('kit', 'drums'), ('beat', 'drums'), ('鼓', 'drums'), ('底鼓', 'kick'),
    ('军鼓', 'snare'), ('贝斯', 'bass'), ('低音', 'bass'), ('bass', 'bass'),
    ('lead', 'lead'), ('主旋律', 'lead'), ('主音', 'lead'), ('melody', 'lead'),
    ('vocal', 'vocal'), ('vox', 'vocal'), ('人声', 'vocal'), ('唱', 'vocal'),
    ('pad', 'pad'), ('string', 'strings'), ('strings', 'strings'), ('弦乐', 'strings'),
    ('piano', 'keys'), ('keys', 'keys'), ('ep', 'keys'), ('rhodes', 'keys'),
    ('吉他', 'guitar'), ('guitar', 'guitar'), ('gtr', 'guitar'),
    ('pluck', 'pluck'), ('arp', 'arp'), ('chord', 'chords'), ('和弦', 'chords'),
    ('synth', 'synth'), ('lead synth', 'lead'), ('fx', 'fx'),
)


@dataclass
class Project:
    """A whole arrangement: tempo map, tracks and their parts.

    ``key_signature`` and ``markers`` are REAPER's own data, read out of the
    .RPP (or, live, out of the API). Analysis results never write into them;
    they are attached as *suggestions* so the two can never be confused.
    """

    name: str
    tempo_map: TempoMap = field(default_factory=TempoMap)
    time_signature: Tuple[int, int] = (4, 4)
    tracks: List[Track] = field(default_factory=list)
    path: str = ''
    #: plain informational text lifted from the RPP, e.g. REAPER version
    reaper_version: str = ''
    #: REAPER's notation key signature, when the project carries one
    key_signature: Optional[object] = None
    markers: List[object] = field(default_factory=list)
    _notes_cache: Optional[List[Note]] = field(default=None, repr=False, compare=False)

    # -- derived -----------------------------------------------------------

    @property
    def tempo(self) -> float:
        return self.tempo_map.initial_bpm

    @property
    def beats_per_bar(self) -> int:
        return self.time_signature[0]

    def invalidate_notes(self) -> None:
        """Drop the flattened note cache after an edit."""
        self._notes_cache = None

    @property
    def notes(self) -> List[Note]:
        """Every note in the project, tagged with its track index.

        Cached: the analysis calls this for every stage, and rebuilding a
        50k-note list per call dominated the profile before it was cached.
        Call ``invalidate_notes()`` after mutating parts.
        """
        if self._notes_cache is None:
            out: List[Note] = []
            for track in self.tracks:
                for part in track.parts:
                    for note in part.notes:
                        if note.track != track.index:
                            note.track = track.index
                        out.append(note)
            self._notes_cache = out
        return self._notes_cache

    @property
    def note_count(self) -> int:
        return sum(len(p.notes) for t in self.tracks for p in t.parts)

    @property
    def midi_tracks(self) -> List[Track]:
        return [t for t in self.tracks if t.is_midi]

    @property
    def end_beat(self) -> float:
        end = 0.0
        for track in self.tracks:
            for part in track.parts:
                if part.end_beat > end:
                    end = part.end_beat
                for note in part.notes:
                    if note.end > end:
                        end = note.end
        return end

    @property
    def length_bars(self) -> float:
        return self.end_beat / self.beats_per_bar if self.beats_per_bar else 0.0

    def bar_beat(self, beat: float) -> Tuple[int, float]:
        """1-based bar and 0-based beat within the bar."""
        bpb = self.beats_per_bar or 4
        bar = int(math.floor(beat / bpb)) + 1
        return bar, beat - (bar - 1) * bpb

    def note_span(self) -> Tuple[float, float]:
        notes = self.notes
        if not notes:
            return (0.0, 0.0)
        return (min(n.start for n in notes), max(n.end for n in notes))

    def track_named(self, needle: str) -> Optional[Track]:
        low = needle.lower()
        for track in self.tracks:
            if low in track.name.lower():
                return track
        return None

    def summary(self) -> dict:
        return {
            'name': self.name,
            'path': self.path,
            'tempo': round(self.tempo, 3),
            'tempo_description': self.tempo_map.describe(),
            'time_signature': f'{self.time_signature[0]}/{self.time_signature[1]}',
            'tracks': len(self.tracks),
            'midi_tracks': len(self.midi_tracks),
            'parts': sum(len(t.parts) for t in self.tracks),
            'notes': self.note_count,
            'bars': round(self.length_bars, 2),
        }


def flatten_notes(project: Project) -> List[Note]:
    return project.notes


def iter_note_arrays(notes: Iterable[Note]):
    """Yield ``(start, duration, pitch, velocity, track)`` tuples."""
    for note in notes:
        yield note.start, note.duration, note.pitch, note.velocity, note.track
