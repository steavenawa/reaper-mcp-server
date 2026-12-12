"""Measure the bridge's real tick rate and round-trip latency.

The defer tick rate is the floor on interactive latency, so it is measured
rather than assumed - and measured both idle and during playback, because
REAPER throttles its idle main loop and that changes the answer.
"""

from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.reaper import live  # noqa: E402
from reamind.reaper.bridge import Bridge  # noqa: E402


def status_fields(bridge: Bridge) -> dict:
    raw = (bridge.root / 'status.tsv').read_text(encoding='utf-8', errors='replace')
    out = {}
    for line in raw.splitlines():
        parts = line.split('\t')
        if len(parts) >= 2:
            out[parts[0]] = parts[1]
    return out


def rate(bridge: Bridge, seconds: float = 2.0) -> float:
    before = int(status_fields(bridge).get('ticks', 0))
    time.sleep(seconds)
    after = int(status_fields(bridge).get('ticks', 0))
    return (after - before) / seconds


def main() -> int:
    bridge = Bridge(timeout=5.0)
    if not bridge.status.alive:
        print('starting REAPER...')
        print(live.start_bridge())
        bridge = Bridge(timeout=5.0)

    print(f'idle tick rate      : {rate(bridge):.1f} Hz '
          f'(reported interval {status_fields(bridge).get("tick_ms")} ms)')
    try:
        live.transport(bridge, 'play')
        time.sleep(0.4)
        print(f'playing tick rate   : {rate(bridge):.1f} Hz')
        live.transport(bridge, 'stop')
        time.sleep(0.4)
    except Exception as error:  # playback may be unavailable on a silent machine
        print('playback probe skipped:', error)

    samples = []
    for _ in range(40):
        started = time.perf_counter()
        bridge.ping()
        samples.append((time.perf_counter() - started) * 1000.0)
    samples.sort()
    print(f'round trip          : p50 {statistics.median(samples):.1f} ms   '
          f'p95 {samples[int(len(samples) * 0.95)]:.1f} ms   '
          f'max {samples[-1]:.1f} ms')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
