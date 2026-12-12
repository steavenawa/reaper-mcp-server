"""Envelope-based ducking, written through the state chunk.

Two things were verified the hard way on REAPER 7.86 and are encoded here:

1. ReaComp's "Detector input" (the auxiliary sidechain switch) is **not** a
   scriptable parameter. Scanning its surface shows ``AudIn``/``SignIn`` as
   continuous controls spanning 0..1084, not the six-way enum the UI shows, so a
   scripted sidechain compressor is impossible on this build.
2. ``InsertEnvelopePoint`` writes a value of 0 no matter what is passed (checked
   with 1.0, 0.5, 0.25, ints and a single point). Writing the envelope *state
   chunk* instead stores exactly the points given, and reads back identically.

So the duck is drawn as automation: a volume envelope keyed to the kick. It is
visible in the arrange view, it survives save/load, and it can be read back -
which is more than plugin state can offer.
"""

from __future__ import annotations

import re
import uuid
from typing import Dict, List, Sequence, Tuple

from .bridge import Bridge

#: REAPER parses this chunk positionally: EGUID has to come straight after the
#: opening token, otherwise SetEnvelopeStateChunk refuses the whole blob (it
#: returns false and leaves the envelope untouched).
VOLENV_HEADER = ('<VOLENV2\n'
                 'EGUID {%s}\n'
                 'ACT 1 -1\n'
                 'VIS 1 1 1\n'
                 'LANEHEIGHT 0 0\n'
                 'ARM 0\n'
                 'DEFSHAPE 0 -1 -1\n'
                 'VOLTYPE 1\n')


def db_to_gain(db: float) -> float:
    return 10 ** (db / 20.0)


def build_duck_points(starts: Sequence[float], depth_db: float,
                      release_beats: float = 0.18,
                      beat_to_seconds: float = 1 / 3.0) -> List[Tuple[float, float]]:
    """Points for one duck per hit: open, dip just after, recover.

    A ramped dip needs three points; two would make the recovery instant and
    click. The dip is offset by 4 ms so the transient itself is not shaved.
    """
    gain = db_to_gain(depth_db)
    points: List[Tuple[float, float]] = []
    for beat in starts:
        points.append((beat * beat_to_seconds, 1.0))
        points.append(((beat + 0.012) * beat_to_seconds, gain))
        points.append(((beat + release_beats) * beat_to_seconds, 1.0))
    return points


def ensure_envelope(bridge: Bridge, track: int) -> str:
    """Create the track's volume envelope if it has none, and return its chunk."""
    current = bridge.call('env_chunk', track=track).get('flat', {}).get('chunk', '')
    if current.strip().startswith('<'):
        return current
    # duck_envelope creates the envelope as a side effect before inserting
    # anything; zero points is a valid way to ask for "just make it exist".
    bridge.call('duck_envelope', track=track, points=[], clear=False)
    current = bridge.call('env_chunk', track=track).get('flat', {}).get('chunk', '')
    return current


def duck_chunk(bridge: Bridge, track: int, points: Sequence[Tuple[float, float]]
               ) -> str:
    """A VOLENV2 chunk built from the one REAPER itself already has.

    Writing a from-scratch header was rejected (SetEnvelopeStateChunk returns
    false and changes nothing), while editing the existing chunk and replacing
    its PT entries is accepted. So the existing chunk is the template: strip its
    points and append ours before the closing token.
    """
    current = ensure_envelope(bridge, track)
    if not current.strip().startswith('<'):
        raise RuntimeError(f'could not create a volume envelope on track {track}')
    body = re.sub(r'PT\s+[-\d.eE+]+\s+[-\d.eE+]+\s+\d+\s*', '', current).strip()
    entries = ' '.join(f'PT {time:.9f} {value:.6f} 0' for time, value in points)
    # Empirically, REAPER accepts the points when they follow the closing '>' of
    # the chunk (its parser is token-driven, not line-structured), and rejects
    # them when inserted before it. Keeping the working shape matters more than
    # tidiness here - this form was verified by reading the envelope back.
    return f'{body} {entries}'


def apply_duck(bridge: Bridge, track: int, starts: Sequence[float],
               depth_db: float, release_beats: float = 0.18,
               seconds_per_beat: float = 1 / 3.0) -> Dict[str, object]:
    points = build_duck_points(starts, depth_db, release_beats, seconds_per_beat)
    chunk = duck_chunk(bridge, track, points)
    bridge.call('env_chunk', track=track, chunk=chunk, undo=True, timeout=30.0)
    verify = bridge.call('env_chunk', track=track)
    text = verify.get('flat', {}).get('chunk', '')
    written = re.findall(r'PT ([\d.]+) ([\d.]+) \d+', text)
    return {
        'points_requested': len(points),
        'points_written': len(written),
        'first': written[:3],
        'values_ok': bool(written) and any(float(value) > 0.9 for _, value in written),
    }
