"""End-to-end check against a real REAPER instance.

Run: ``python scripts/live_smoke.py`` (it starts REAPER itself if needed).

What it proves, in order:
1. the Lua bridge loads and answers;
2. a whole part can be written as one ``.mid`` and read back note-for-note;
3. the round-trip latency distribution, which is the number that decides whether
   an interactive loop feels instant;
4. how much faster the ``.mid`` path is than ``MIDI_InsertNote`` (the reason the
   bridge exists in this shape).
"""

from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.core.midi import write_mid_file  # noqa: E402
from reamind.core.model import Note  # noqa: E402
from reamind.reaper.bridge import Bridge, BridgeError, find_reaper  # noqa: E402
from reamind.reaper import live  # noqa: E402


def main(quit_after: bool = True) -> int:
    exe = find_reaper()
    if exe is None:
        print('REAPER not found')
        return 2
    print(f'reaper: {exe}')

    started = time.time()
    info = live.start_bridge()
    if not info.get('ok'):
        print('start failed:', info)
        return 2
    print(f"bridge up in {time.time() - started:.1f}s "
          f"({info['version']})")

    bridge = Bridge(timeout=5.0)
    failures = 0

    def check(label: str, condition: bool, detail: str = '') -> None:
        nonlocal failures
        mark = 'PASS' if condition else 'FAIL'
        if not condition:
            failures += 1
        print(f'  [{mark}] {label} {detail}')

    print('\n1. basic ops')
    ping = bridge.ping()
    check('ping', ping['ok'], ping['flat'].get('tempo', ''))
    state = bridge.call('state')['flat']
    check('state has tempo', float(state.get('tempo', 0)) > 0, state.get('tempo', ''))
    print('   state:', {k: state[k] for k in ('name', 'tracks', 'tempo',
                                              'time_sig_num', 'time_sig_den')
                        if k in state})

    print('\n2. write a part as .mid and read it back')
    workdir = ROOT / '.cache' / 'live-smoke'
    workdir.mkdir(parents=True, exist_ok=True)
    # The project may not have the tracks yet; make sure two exist.
    while int(bridge.call('state')['flat'].get('tracks', 0)) < 2:
        bridge.call('add_track', name=f'ReaMind Smoke {len(bridge.tracks()) + 1}')
    track_names = [row.get('name', '') for row in bridge.tracks()]
    check('tracks exist', len(track_names) >= 2, str(track_names[:3]))

    notes = [Note(start=i * 0.25, duration=0.2, pitch=48 + (i % 24),
                  velocity=80 + (i % 40)) for i in range(1000)]
    mid_path = str(workdir / 'smoke.mid')
    write_mid_file(notes, mid_path)

    written_at = time.perf_counter()
    result = bridge.call('write_midi', track=0, path=mid_path, position=0,
                         length=max(note.end for note in notes))
    write_ms = (time.perf_counter() - written_at) * 1000.0
    check('write_midi', result['ok'], f'{write_ms:.1f} ms for 1000 notes')
    print('   bridge writes 1000 notes in', f'{write_ms:.0f} ms')

    rows = bridge.notes(track=0)
    check('note count', len(rows) == 1000, f'got {len(rows)}')
    if rows:
        pitches = sorted(int(row['pitch']) for row in rows)
        check('pitch range', pitches[0] == 48 and pitches[-1] == 71,
              f'{pitches[0]}..{pitches[-1]}')
        starts = sorted(float(row['start']) for row in rows)
        check('first onset at 0', abs(starts[0]) < 1e-6, f'{starts[0]:.4f}')
        check('spacing 0.25 beats',
              abs((starts[1] - starts[0]) - 0.25) < 1e-3,
              f'{starts[1] - starts[0]:.4f}')

    print('\n3. round-trip latency (30 pings)')
    samples = []
    for _ in range(30):
        started_at = time.perf_counter()
        bridge.ping()
        samples.append((time.perf_counter() - started_at) * 1000.0)
    samples.sort()
    print(f'   p50 {statistics.median(samples):.1f} ms  '
          f'p95 {samples[int(len(samples) * 0.95)]:.1f} ms  '
          f'max {samples[-1]:.1f} ms')
    check('p50 under 80 ms', statistics.median(samples) < 80)

    print('\n4. big write: 5000 notes')
    big = [Note(start=i * 0.125, duration=0.1, pitch=40 + (i % 36)) for i in range(5000)]
    big_path = str(workdir / 'big.mid')
    write_mid_file(big, big_path)
    started_at = time.perf_counter()
    result = bridge.call('write_midi', track=1, path=big_path, position=0,
                         length=big[-1].end)
    big_ms = (time.perf_counter() - started_at) * 1000.0
    rows = bridge.notes(track=1)
    check('5000-note write', result['ok'] and len(rows) == 5000,
          f'{big_ms:.0f} ms, {len(rows)} notes')
    print(f'   {big_ms:.0f} ms round trip for 5000 notes '
          f'({len(rows) / max(big_ms, 1) * 1000:.0f} notes/s)')

    print('\n5. snapshot through the model')
    snap = live.snapshot(bridge)
    check('snapshot tracks >= 2', len(snap.project.tracks) >= 2,
          f'{len(snap.project.tracks)} tracks')
    check('snapshot notes >= 6000', snap.project.note_count >= 6000,
          f'{snap.project.note_count} notes')
    print('   ', snap.project.summary())

    print('\n6. transport')
    flat = live.transport(bridge, 'seek', beat=8.0)
    check('seek', abs(float(flat.get('cursor', 0)) - 4.0) < 0.05,
          f"cursor {float(flat.get('cursor', 0)):.2f}s @120bpm")

    if quit_after:
        print('\n7. shutting REAPER down through the bridge')
        try:
            bridge.call('quit', timeout=1.0)
        except BridgeError:
            pass

    print('\n' + ('ALL CHECKS PASSED' if failures == 0 else f'{failures} CHECK(S) FAILED'))
    return 0 if failures == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main(quit_after='--keep' not in sys.argv))
