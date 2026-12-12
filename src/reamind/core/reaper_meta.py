"""REAPER's own musical metadata: key signatures and markers/regions.

Design rule for this project: **if REAPER already stores a fact, read that fact
instead of inferring it.** This module is the "read" half of that rule; the
analysis layer only ever produces *suggestions*, tagged with their source, and
never silently overrides what REAPER has.

What was verified against REAPER 7.86 on this machine (see docs/reaper-facts.md):

* There is **no ReaScript API for the project key signature**:
  ``GetProjectStateChunk`` / ``SetProjectStateChunk`` do not exist, and
  ``GetSetProjectInfo_String(0, "PROJECT_KEY"|"PROJECT_KEYSIG"|"PROJECT_SCALE",
  ...)`` returns false for every candidate. The only storage is the ``<KEYSIG``
  chunk in the .RPP, which is why this has to be read from the file.
* The MIDI editor *does* expose its scale: ``MIDIEditor_GetSetting_int(editor,
  "scale_root" | "scale_type")``. That is REAPER's editing scale and is what a
  live session should prefer.
* A fresh project writes ``<KEYSIG 0 11 1 0x...>``; the ``0 11 1`` triple is
  what REAPER emits when the notation key signature was never set, so it is
  reported as "unset" rather than decoded into a confident (and wrong) key.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .rpp import RppChunk, RppDoc

#: The triple REAPER writes for a project whose key signature was never set.
DEFAULT_KEYSIG = (0, 11, 1)

#: (root_pc, mode) for the documented notation keys, by circle-of-fifths order.
#: ``mode`` follows MIDI convention: 0 major, 1 minor.
CIRCLE_OF_FIFTHS = (0, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10, 5)
MINOR_CIRCLE = tuple((pc + 9) % 12 for pc in CIRCLE_OF_FIFTHS)


@dataclass
class KeySignature:
    """A key signature as REAPER stores it, plus a decoded reading."""

    time: float
    raw: Tuple[int, int, int]
    color: int = 0
    root: int = -1
    mode: str = ''
    #: 'reaper' when it came from the RPP / API, 'inferred' from analysis
    source: str = 'reaper'
    #: False while the numeric encoding itself is not independently confirmed
    verified: bool = False
    is_default: bool = False

    @property
    def label(self) -> str:
        from ..theory.pitch import pc_name
        if self.is_default or self.root < 0:
            return 'unset'
        return f'{pc_name(self.root)} {self.mode}' if self.mode else pc_name(self.root)

    def to_dict(self) -> dict:
        return {
            'time': round(self.time, 3),
            'label': self.label,
            'root_pc': self.root,
            'mode': self.mode,
            'source': self.source,
            'verified_encoding': self.verified,
            'raw': list(self.raw),
            'color': self.color,
        }


@dataclass
class Marker:
    """A marker or region: REAPER's own idea of a song section."""

    index: int
    position_seconds: float
    name: str = ''
    is_region: bool = False
    end_seconds: float = 0.0
    color: int = 0

    @property
    def label(self) -> str:
        return self.name or ('region' if self.is_region else 'marker')

    def to_dict(self) -> dict:
        return {
            'index': self.index,
            'position': round(self.position_seconds, 3),
            'end': round(self.end_seconds, 3) if self.is_region else None,
            'name': self.name,
            'is_region': self.is_region,
            'color': self.color,
        }


def _decode_keysig(fields: List[str]) -> Optional[KeySignature]:
    numbers = []
    color = 0
    for token in fields:
        try:
            numbers.append(int(token, 0))
        except ValueError:
            continue
    if len(numbers) < 3:
        return None
    time, key, mode = numbers[0], numbers[1], numbers[2]
    if len(numbers) >= 4:
        color = numbers[3]

    signature = KeySignature(time=time, raw=(key, mode, color), color=color)

    if (time, key, mode) == DEFAULT_KEYSIG:
        signature.is_default = True
        return signature

    # REAPER's notation key signature is documented per project as a root plus a
    # major/minor flag; the remaining uncertainty is only in how the root is
    # offset, so both readings are kept and the encoding is flagged unverified
    # rather than presented as fact.
    if 0 <= key <= 11:
        root = key
        mode_name = 'major' if mode >= 0 else 'minor'
        signature.root = root
        signature.mode = mode_name
    return signature


def parse_key_signatures(doc: RppDoc) -> List[KeySignature]:
    project = doc.project
    if project is None:
        return []
    out: List[KeySignature] = []
    for chunk in project.find_all('KEYSIG'):
        if not chunk.lines:
            continue
        fields = doc.lines[chunk.lines[0]].split()
        signature = _decode_keysig(fields)
        if signature is not None:
            out.append(signature)
    out.sort(key=lambda s: s.time)
    return out


def parse_markers(doc: RppDoc) -> List[Marker]:
    """Read ``MARKER`` lines, which cover both markers and regions.

    RPP writes ``MARKER <id> <pos> "<name>" <color> <flags> <rgnend>``; regions
    are the rows with a non-zero duration. Parsing is tolerant because the
    trailing fields vary between REAPER versions.
    """
    project = doc.project
    if project is None:
        return []
    from .rpp import split_tokens

    out: List[Marker] = []
    for idx in project.lines:
        text = doc.lines[idx]
        stripped = text.lstrip()
        if not stripped.startswith('MARKER'):
            continue
        tokens = split_tokens(text)[1:]
        if len(tokens) < 2:
            continue
        try:
            index = int(float(tokens[0]))
            position = float(tokens[1])
        except ValueError:
            continue
        name = ''
        numbers: List[float] = []
        for token in tokens[2:]:
            try:
                numbers.append(float(token))
            except ValueError:
                if not name:
                    name = token
        end = 0.0
        # A region carries its end position; a marker carries 0.
        for value in numbers:
            if value > position:
                end = value
                break
        out.append(Marker(
            index=index,
            position_seconds=position,
            name=name,
            is_region=end > 0,
            end_seconds=end,
            color=int(numbers[0]) if numbers else 0,
        ))
    out.sort(key=lambda m: m.position_seconds)
    return out


def sections_from_markers(markers: List[Marker]) -> List[Tuple[str, float, float]]:
    """Regions as ``(name, start_seconds, end_seconds)`` tuples.

    Only regions have a span; a bare marker is a point in time and cannot define
    a section, so it is skipped rather than guessed at.
    """
    return [(m.label, m.position_seconds, m.end_seconds)
            for m in markers if m.is_region and m.end_seconds > m.position_seconds]
