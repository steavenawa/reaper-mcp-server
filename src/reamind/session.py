"""The workstation's working state: one project, one undo stack, one bridge.

The MCP server and the CLI are both thin shells over this. It holds *no musical
opinions* - it loads, keeps history, saves, and exposes the bridge. Decisions
belong to the model (or the user) on the other side of the tools.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .core.load import load_project
from .core.model import Project
from .core.rpp import RppDoc
from .core.writer import export_midi, save_project


@dataclass
class HistoryEntry:
    label: str
    project: Project


class Session:
    """Holds the open project and everything needed to take an edit back."""

    def __init__(self, max_history: int = 20):
        self.project: Optional[Project] = None
        self.doc: Optional[RppDoc] = None
        self.path: str = ''
        self.history: List[HistoryEntry] = []
        self.max_history = max_history
        self.bridge = None
        self.opened_at = 0.0

    # -- lifecycle -----------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self.project is not None

    def require(self) -> Project:
        if self.project is None:
            raise RuntimeError(
                'no project is open - call open_project(path) or reaper_sync() first')
        return self.project

    def open(self, path: str) -> Project:
        project, doc = load_project(path)
        self.project = project
        self.doc = doc
        self.path = path
        self.history.clear()
        self.opened_at = time.time()
        return project

    def adopt(self, project: Project, label: str = 'reaper sync') -> Project:
        """Take a project that did not come from a file (live snapshot)."""
        self.project = project
        self.doc = None
        self.path = ''
        self.history.clear()
        self.opened_at = time.time()
        return project

    # -- editing -------------------------------------------------------

    def push_undo(self, label: str) -> None:
        """Remember the current state before a mutation."""
        if self.project is None:
            return
        from .critic.ops import clone_project

        self.history.append(HistoryEntry(label=label,
                                         project=clone_project(self.project)))
        if len(self.history) > self.max_history:
            self.history.pop(0)

    def undo(self) -> Optional[str]:
        if not self.history:
            return None
        entry = self.history.pop()
        self.project = entry.project
        self.project.invalidate_notes()
        return entry.label

    # -- persistence ---------------------------------------------------

    def save(self, path: Optional[str] = None,
             tracks: Optional[Sequence[int]] = None) -> Dict[str, Any]:
        project = self.require()
        if self.doc is None:
            raise RuntimeError(
                'this project was not loaded from a .rpp file; use reaper_push() '
                'to write it into REAPER, or export_midi() to write a .mid')
        return save_project(project, self.doc, path or self.path, tracks)

    def export_midi(self, path: str, track: Optional[int] = None) -> Dict[str, Any]:
        return export_midi(self.require(), path, track)

    # -- info ----------------------------------------------------------

    def describe(self) -> Dict[str, Any]:
        if self.project is None:
            return {'open': False}
        return {
            'open': True,
            'path': self.path,
            'project': self.project.summary(),
            'undo_depth': len(self.history),
            'undo_labels': [entry.label for entry in self.history[-5:]],
            'has_live_bridge': self.bridge is not None,
        }


def get_session() -> Session:
    """Process-wide session used by the MCP tools."""
    global _SESSION
    if _SESSION is None:
        _SESSION = Session()
    return _SESSION


_SESSION: Optional[Session] = None


def reset_session() -> None:
    global _SESSION
    _SESSION = None
