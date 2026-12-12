"""Findings and fixes: the vocabulary the critic and the LLM share.

A ``Finding`` is an observation with evidence. A ``Fix`` is an *executable*
proposal attached to it, expressed as ops that can be applied to a copy of the
project and re-measured.

That split is the whole point of the design. An LLM can write a Fix, but it
cannot make one true: every fix is re-analysed before it is applied, and the
objective metric deltas decide. The model proposes, the verifier disposes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Op:
    """One machine-applicable edit.

    ``kind`` selects the handler in :mod:`reamind.critic.ops`; ``params`` is
    that handler's argument object. Keeping ops as plain data means an LLM can
    emit them as JSON and they go through exactly the same code path as the
    built-in rules.
    """

    kind: str
    params: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {'kind': self.kind, 'params': self.params}

    @classmethod
    def from_dict(cls, payload: dict) -> 'Op':
        return cls(kind=payload.get('kind', ''), params=dict(payload.get('params', {})))


@dataclass
class Fix:
    id: str
    label: str
    ops: List[Op] = field(default_factory=list)
    #: metric name -> 'up' / 'down'; the verifier requires these directions
    expects: Dict[str, str] = field(default_factory=dict)
    risk: str = 'low'                 # low | medium | high
    rationale: str = ''

    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'label': self.label,
            'ops': [op.to_dict() for op in self.ops],
            'expects': self.expects,
            'risk': self.risk,
            'rationale': self.rationale,
        }

    @classmethod
    def from_dict(cls, payload: dict) -> 'Fix':
        return cls(
            id=payload.get('id', 'fix'),
            label=payload.get('label', ''),
            ops=[Op.from_dict(op) for op in payload.get('ops', [])],
            expects=dict(payload.get('expects', {})),
            risk=payload.get('risk', 'low'),
            rationale=payload.get('rationale', ''),
        )


SEVERITY_ORDER = {'critical': 3, 'major': 2, 'minor': 1, 'info': 0}


@dataclass
class Finding:
    code: str
    category: str                     # harmony | rhythm | melody | mix | arrangement | style
    severity: str
    title: str
    detail: str
    evidence: Dict[str, Any] = field(default_factory=dict)
    location: Optional[Dict[str, Any]] = None
    fixes: List[Fix] = field(default_factory=list)
    #: where the claim came from: 'measurement', 'reaper', or 'llm'
    origin: str = 'measurement'

    @property
    def rank(self) -> int:
        return SEVERITY_ORDER.get(self.severity, 0)

    def to_dict(self, include_fixes: bool = True) -> dict:
        payload = {
            'code': self.code,
            'category': self.category,
            'severity': self.severity,
            'title': self.title,
            'detail': self.detail,
            'evidence': self.evidence,
            'location': self.location,
            'origin': self.origin,
        }
        if include_fixes:
            payload['fixes'] = [fix.to_dict() for fix in self.fixes]
        return payload


@dataclass
class VerificationReport:
    """What happened when a fix was tested."""

    fix_id: str
    accepted: bool
    before: Dict[str, float] = field(default_factory=dict)
    after: Dict[str, float] = field(default_factory=dict)
    deltas: Dict[str, float] = field(default_factory=dict)
    penalty_before: float = 0.0
    penalty_after: float = 0.0
    reasons: List[str] = field(default_factory=list)

    @property
    def improvement(self) -> float:
        return self.penalty_before - self.penalty_after

    def to_dict(self) -> dict:
        return {
            'fix_id': self.fix_id,
            'accepted': self.accepted,
            'improvement': round(self.improvement, 4),
            'penalty_before': round(self.penalty_before, 4),
            'penalty_after': round(self.penalty_after, 4),
            'deltas': {name: round(value, 4) for name, value in self.deltas.items()},
            'reasons': self.reasons,
        }
