"""Integration proof: our .rpp writer vs REAPER's own reader.

A parser agreeing with our writer proves nothing. This launches REAPER on a
project *we* generated, then reads it back through the bridge and compares note
for note. If REAPER's note count, pitches and onsets match, the writer is
producing a real project and not merely something self-consistent.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tests'))

import fixtures as F  # noqa: E402

from reamind.core.create import save_new_project  # noqa: E402
from reamind.core.load import load_project  # noqa: E402
from reamind.reaper import live  # noqa: E402
from reamind.reaper.bridge import Bridge, BridgeError  # noqa: E402


def main() -> int:
    workdir = ROOT / '.cache'
    workdir.mkdir(parents=True, exist_ok=True)
    path = workdir / 'roundtrip.rpp'

    project = F.progression_project(chords=((0, 'maj'), (5, 'maj'),
                                            (7, 'maj'), (0, 'maj')),
                                    bars_each=2, melody=True, tempo=100.0)
    save_new_project(project, str(path))
    print(f'wrote {path} ({path.stat().st_size} bytes, '
          f'{project.note_count} notes, {len(project.tracks)} tracks)')

    # Our own reader, for reference.
    ours, _ = load_project(str(path))
    print(f'our reader: {ours.note_count} notes')

    info = live.start_bridge(project=str(path))
    if not info.get('ok'):
        print('could not start REAPER:', info)
        return 2
    bridge = Bridge(timeout=6.0)
    failures = 0

    def check(label: str, condition: bool, detail: str = '') -> None:
        nonlocal failures
        if not condition:
            failures += 1
        print(f'  [{"PASS" if condition else "FAIL"}] {label} {detail}')

    try:
        snap = live.snapshot(bridge)
        theirs = snap.project
        check('track count matches', len(theirs.tracks) == len(project.tracks),
              f'{len(theirs.tracks)} vs {len(project.tracks)}')
        check('note count matches', theirs.note_count == project.note_count,
              f'{theirs.note_count} vs {project.note_count}')

        expected = sorted((round(n.start, 2), n.pitch) for n in project.notes)
        actual = sorted((round(n.start, 2), n.pitch) for n in theirs.notes)
        if expected != actual:
            missing = [item for item in expected if item not in actual][:5]
            extra = [item for item in actual if item not in expected][:5]
            check('note positions and pitches match', False,
                  f'missing {missing} extra {extra}')
        else:
            check('note positions and pitches match', True,
                  f'{len(actual)} notes')

        state = snap.state
        check('tempo matches', abs(float(state.get('tempo', 0)) - 100.0) < 0.01,
              state.get('tempo', ''))
        check('time signature matches',
              state.get('time_sig_num') == '4' and state.get('time_sig_den') == '4',
              f"{state.get('time_sig_num')}/{state.get('time_sig_den')}")
        names = [track.name for track in theirs.tracks]
        check('track names match',
              names[:len(project.tracks)] == [t.name for t in project.tracks],
              str(names))
    finally:
        try:
            bridge.call('quit', timeout=0.5)
        except BridgeError:
            pass
        bridge.shutdown_marker()

    print('ALL CHECKS PASSED' if failures == 0 else f'{failures} FAILED')
    return 0 if failures == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
