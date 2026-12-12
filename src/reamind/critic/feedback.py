"""Feedback primitives for the model - not an autopilot.

The workstation does not decide what to fix. It gives the model three things and
lets it drive:

* ``measure`` - the numbers a change can be judged on;
* ``preview`` - "what would these edits do?", computed on a throwaway clone so
  the real project is untouched until the model commits;
* ``commit`` / ``undo`` - actually apply, and take it back.

``suggest`` exists to give the model a starting point (the rule engine's read of
what is measurably off), but suggestions are *inputs to a decision*, never
applied on their own. Every edit, including the rule engine's own hints, goes
through the same preview/commit pair the model uses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

from ..analysis.engine import Analysis, analyse
from ..core.model import Project
from .ops import OpError, apply_ops, clone_project
from .rules import critique
from .types import Finding, Fix, Op
from .verify import measure, penalty, verify_fix


@dataclass
class Preview:
    """The effect of a set of ops, measured on a clone."""

    ok: bool
    ops: List[Dict[str, Any]] = field(default_factory=list)
    before: Dict[str, float] = field(default_factory=dict)
    after: Dict[str, float] = field(default_factory=dict)
    deltas: Dict[str, float] = field(default_factory=dict)
    penalty_before: float = 0.0
    penalty_after: float = 0.0
    touched: Dict[str, int] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)

    @property
    def improvement(self) -> float:
        return self.penalty_before - self.penalty_after

    def to_dict(self) -> dict:
        changed = {name: round(value, 4) for name, value in self.deltas.items()
                   if abs(value) > 1e-6}
        return {
            'ok': self.ok,
            'ops': self.ops,
            'improvement': round(self.improvement, 4),
            'penalty_before': round(self.penalty_before, 4),
            'penalty_after': round(self.penalty_after, 4),
            'changed_metrics': changed,
            'touched': self.touched,
            'warnings': self.warnings,
        }


def preview(project: Project, ops: Iterable[Any], style: Optional[str] = None) -> Preview:
    """Apply ``ops`` to a clone and report the measured effect.

    This is the tool the model should call before every non-trivial edit: it
    answers "would this actually help?" without touching the project.
    """
    op_list = [_as_dict(op) for op in ops]
    result = Preview(ok=True, ops=op_list)
    analysis = analyse(project)
    style = style or analysis.style.primary.style
    result.before = measure(project, analysis)
    result.penalty_before = penalty(result.before, style)

    clone = clone_project(project)
    try:
        result.touched = apply_ops(clone, op_list)
    except OpError as error:
        result.ok = False
        result.warnings.append(f'op failed: {error}')
        result.after = dict(result.before)
        result.penalty_after = result.penalty_before
        return result

    try:
        after_analysis = analyse(clone)
        result.after = measure(clone, after_analysis)
    except Exception as error:  # a broken edit must not crash the caller
        result.ok = False
        result.warnings.append(f're-analysis failed: {error}')
        result.after = dict(result.before)
        result.penalty_after = result.penalty_before
        return result

    result.penalty_after = penalty(result.after, style)
    result.deltas = {name: result.after.get(name, 0.0) - result.before.get(name, 0.0)
                     for name in result.before}

    # Warnings describe consequences, not permissions: the model decides whether
    # a side effect is acceptable.
    if result.penalty_after > result.penalty_before + 1e-9:
        result.warnings.append(
            f'structural penalty rises {result.penalty_before:.3f} -> '
            f'{result.penalty_after:.3f}')
    for name in ('major_collisions', 'holes'):
        if result.before.get(name, 0.0) <= 0.0 < result.after.get(name, 0.0):
            result.warnings.append(f'edit introduces {name}')
    if not any(abs(value) > 1e-6 for value in result.deltas.values()):
        result.warnings.append('edit changes nothing measurable')
    return result


def commit(project: Project, ops: Iterable[Any]) -> Dict[str, Any]:
    """Apply ops to the project in place. Returns what was touched."""
    op_list = [_as_dict(op) for op in ops]
    touched = apply_ops(project, op_list)
    project.invalidate_notes()
    return {'ok': True, 'touched': touched, 'ops': op_list}


def suggest(analysis: Analysis, project: Project, limit: int = 12) -> List[Dict[str, Any]]:
    """Rule-engine readings offered as *options* to the model.

    Returned with the evidence behind them and the ops that would implement
    each one, so the model can preview them, modify them, or ignore them.
    """
    findings = critique(analysis, project)
    out: List[Dict[str, Any]] = []
    for finding in findings[:limit]:
        out.append(finding.to_dict())
    return out


def _as_dict(op: Any) -> Dict[str, Any]:
    if isinstance(op, Op):
        return op.to_dict()
    if isinstance(op, Fix):
        raise TypeError('pass op dicts, not Fix objects')
    if isinstance(op, dict):
        return op
    raise TypeError(f'unsupported op type {type(op)!r}')
