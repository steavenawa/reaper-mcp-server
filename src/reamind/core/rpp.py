"""Fast structural reader/writer for REAPER project (``.RPP``) files.

An RPP file is a tree of chunks::

    <TRACK {GUID}
      NAME "lead"
      <ITEM
        POSITION 0
        <SOURCE MIDI
          HASDATA 1 96 QN
          E 0 90 3c 40
        >
      >
    >

Why this module exists separately from the upstream tokenizer it grew out of:
the whole point of ReaMind is a workstation that answers in tens of
milliseconds, and the old parser materialised a dataclass per line and re-split
every line for every keyword lookup. Here the file is split once, chunks store
*line indices*, and token splitting happens only for the handful of keywords a
caller actually asks for. A 4.5 MB project parses in ~30 ms and an edit costs
one reparse.

The writer is deliberately line-splicing rather than full re-serialisation:
REAPER writes far more state than we understand, so anything we do not edit must
survive byte for byte (plugin blobs, envelopes, ReaImGui state, ...).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Iterator, List, Optional, Sequence, Union

_QUOTES = ('"', "'", '`')


def split_tokens(line: str) -> List[str]:
    """Split one RPP line into tokens, honouring REAPER's quoting rules.

    REAPER quotes with ``"``, falling back to ``'`` then ``` ` ``` when the
    value itself contains the preferred quote, so a naive ``str.split()``
    corrupts any track or take name containing a space.
    """
    tokens: List[str] = []
    i, n = 0, len(line)
    while i < n:
        while i < n and line[i] in ' \t':
            i += 1
        if i >= n:
            break
        ch = line[i]
        if ch in _QUOTES:
            end = line.find(ch, i + 1)
            if end == -1:
                tokens.append(line[i + 1:])
                break
            tokens.append(line[i + 1:end])
            i = end + 1
        else:
            end = i
            while end < n and line[end] not in ' \t':
                end += 1
            tokens.append(line[i:end])
            i = end
    return tokens


def quote(value: str) -> str:
    """Serialise a string the way REAPER does (always double quotes)."""
    return '"' + value.replace('"', "'") + '"'


@dataclass
class RppChunk:
    """One ``<NAME args ...> ... >`` block, addressed by line index."""

    name: str
    start: int                      # index of the '<' line
    end: int = -1                   # index of the closing '>' line
    args: List[str] = field(default_factory=list)
    parent: Optional['RppChunk'] = None
    children: List['RppChunk'] = field(default_factory=list)
    #: ordered content: an int is a line index into RppDoc.lines, an RppChunk
    #: is a nested block. Order matters for FXCHAIN (BYPASS precedes its VST)
    #: and for ITEM (TAKE markers separate takes).
    body: List[Union[int, 'RppChunk']] = field(default_factory=list)
    doc: Optional['RppDoc'] = field(default=None, repr=False, compare=False)
    _line_cache: Optional[List[int]] = field(default=None, repr=False, compare=False)
    _index_cache: Optional[dict] = field(default=None, repr=False, compare=False)

    @property
    def lines(self) -> List[int]:
        """Indices of this chunk's own token lines, in file order."""
        if self._line_cache is None:
            self._line_cache = [entry for entry in self.body if isinstance(entry, int)]
        return self._line_cache

    def _index(self) -> dict:
        """First line index per keyword, built once on demand.

        Scanning the chunk for every ``tokens('POSITION')`` lookup made loading
        a 46-item project do 200k keyword comparisons; one pass per chunk and a
        dict lookup after that removes the whole term from the profile. It is
        lazy because MIDI source chunks are never queried this way.
        """
        if self._index_cache is None:
            index: dict = {}
            lines = self.doc.lines if self.doc else []
            for idx in self.lines:
                text = lines[idx]
                start = 0
                n = len(text)
                while start < n and text[start] in ' \t':
                    start += 1
                end = start
                while end < n and text[end] not in ' \t':
                    end += 1
                if end > start:
                    index.setdefault(text[start:end], idx)
            self._index_cache = index
        return self._index_cache

    # -- child access ------------------------------------------------------

    def find(self, name: str) -> Optional['RppChunk']:
        for child in self.children:
            if child.name == name:
                return child
        return None

    def find_all(self, name: str) -> List['RppChunk']:
        return [c for c in self.children if c.name == name]

    def find_deep(self, name: str) -> Optional['RppChunk']:
        """Depth-first first descendant with this name."""
        for child in self.children:
            if child.name == name:
                return child
            hit = child.find_deep(name)
            if hit is not None:
                return hit
        return None

    def iter(self, name: Optional[str] = None) -> Iterator['RppChunk']:
        """Depth-first walk, optionally filtered by chunk name."""
        for child in self.children:
            if name is None or child.name == name:
                yield child
            yield from child.iter(name)

    # -- token access ------------------------------------------------------

    def line_of(self, key: str) -> Optional[int]:
        """Index of the first own line whose first token is ``key``."""
        return self._index().get(key)

    def tokens(self, key: str) -> Optional[List[str]]:
        idx = self.line_of(key)
        return None if idx is None else split_tokens(self.doc.lines[idx])[1:]

    def tokens_all(self, key: str) -> List[List[str]]:
        out = []
        lines = self.doc.lines if self.doc else []
        for idx in self.lines:
            parts = split_tokens(lines[idx])
            if parts and parts[0] == key:
                out.append(parts[1:])
        return out

    def has(self, key: str) -> bool:
        return self.line_of(key) is not None

    def value(self, key: str, index: int = 0, default: float = 0.0) -> float:
        toks = self.tokens(key)
        if not toks or index >= len(toks):
            return default
        try:
            return float(toks[index])
        except ValueError:
            return default

    def value_int(self, key: str, index: int = 0, default: int = 0) -> int:
        return int(self.value(key, index, default))

    def value_str(self, key: str, index: int = 0, default: str = '') -> str:
        toks = self.tokens(key)
        if not toks or index >= len(toks):
            return default
        return toks[index]

    def text(self) -> str:
        """The chunk exactly as written, including its ``<`` / ``>`` lines."""
        return '\n'.join(self.doc.lines[self.start:self.end + 1])

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f'<RppChunk {self.name} lines {self.start}-{self.end} children={len(self.children)}>'


class RppDoc:
    """A parsed ``.RPP`` file: 1 text line list + 1 chunk tree.

    Instances are cheap to create and cheap to mutate, but the tree is *stale*
    after an edit; call :meth:`to_text` / :meth:`save` and reparse (or let
    :class:`~reamind.core.session.Session` do it).
    """

    def __init__(self, lines: Sequence[str], path: str = ''):
        self.lines: List[str] = list(lines)
        self.path: str = path
        self.root: RppChunk = RppChunk(name='ROOT', start=-1)
        self._build()

    # -- construction ------------------------------------------------------

    @classmethod
    def load(cls, path: Union[str, os.PathLike]) -> 'RppDoc':
        path = os.fspath(path)
        with open(path, 'r', encoding='utf-8', errors='replace') as handle:
            return cls(handle.read().split('\n'), path=path)

    @classmethod
    def from_text(cls, text: str) -> 'RppDoc':
        return cls(text.split('\n'))

    @staticmethod
    def load_text(path: Union[str, os.PathLike]) -> str:
        with open(path, 'r', encoding='utf-8', errors='replace') as handle:
            return handle.read()

    def _build(self) -> None:
        # A rebuild must start from a clean tree: splice() calls this again
        # after mutating lines, and appending to the old root would duplicate
        # every chunk.
        root = RppChunk(name='ROOT', start=-1, end=len(self.lines) - 1, doc=self)
        self.root = root
        stack: List[RppChunk] = [root]
        for idx, raw in enumerate(self.lines):
            s = raw.lstrip(' \t')
            if not s:
                continue
            head = s[0]
            if head == '<':
                parts = split_tokens(s[1:])
                chunk = RppChunk(
                    name=parts[0] if parts else '',
                    start=idx,
                    args=parts[1:],
                    parent=stack[-1],
                    doc=self,
                )
                stack[-1].children.append(chunk)
                stack[-1].body.append(chunk)
                stack.append(chunk)
            elif head == '>' and s.rstrip() == '>':
                if len(stack) > 1:
                    closed = stack.pop()
                    closed.end = idx
            else:
                stack[-1].body.append(idx)
        # A truncated file leaves chunks open; close them at EOF so that line
        # ranges stay valid instead of raising later.
        for chunk in stack[1:]:
            if chunk.end < 0:
                chunk.end = len(self.lines) - 1

    # -- access ------------------------------------------------------------

    @property
    def project(self) -> Optional[RppChunk]:
        return self.root.find('REAPER_PROJECT')

    def chunks(self, name: str) -> List[RppChunk]:
        """Every chunk with this name anywhere in the file."""
        return list(self.root.iter(name))

    def to_text(self) -> str:
        return '\n'.join(self.lines)

    def save(self, path: Union[str, os.PathLike]) -> None:
        data = self.to_text()
        with open(path, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write(data)

    # -- editing -----------------------------------------------------------

    def set_token(self, chunk: RppChunk, key: str, value: str) -> bool:
        """Rewrite ``key`` to ``value`` on an existing own line."""
        idx = chunk.line_of(key)
        if idx is None:
            return False
        indent = self.lines[idx][:len(self.lines[idx]) - len(self.lines[idx].lstrip(' \t'))]
        self.lines[idx] = f'{indent}{key} {value}'
        return True

    def splice(self, start: int, stop: int, replacement: Sequence[str]) -> None:
        """Replace ``lines[start:stop]`` (stop exclusive), then rebuild.

        Every edit rebuilds the tree. Parsing is fast enough that this is
        cheaper than maintaining incremental index bookkeeping, and it removes
        a whole class of stale-index bugs.
        """
        self.lines[start:stop] = list(replacement)
        self._build()


class RppWriteError(RuntimeError):
    pass
