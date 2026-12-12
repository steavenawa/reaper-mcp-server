"""Correct the master tilt from the measured band balance.

The render is the referee. If 20-120 Hz holds ~80% of the power while 2-8 kHz
sits 17 dB down, no fader move fixes that - it is a tonal balance problem and it
belongs on the master as a tilt. This script measures the balance, computes the
shelf moves that would bring each band to target, applies them, re-renders, and
repeats until the balance lands or the passes run out.

    python scripts/master_tilt.py            # measure, correct, verify
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.analysis.audio import analyse_file  # noqa: E402
from reamind.reaper.bridge import Bridge  # noqa: E402

#: Target share of total power per band, in dB. A modern artcore mix is
#: bottom-forward but not bottom-only: ~50% low, ~25% low-mid, the rest above.
TARGETS = (-3.0, -6.0, -10.0, -13.0, -18.0)
LABELS = ('low 20-120', 'lowmid 120-500', 'mid 500-2k', 'himid 2k-8k',
          'air 8k-20k')


def set_text(bridge: Bridge, fx: int, name: str, value: float) -> float | None:
    low, high = 0.0, 1.0
    landed = None
    for _ in range(16):
        middle = (low + high) / 2
        result = bridge.call('master_fx_set_param', fx=fx, param=name, value=middle)
        try:
            current = float(str(result.get('flat', {}).get('value', '')).split()[0])
        except (ValueError, IndexError):
            return None
        landed = current
        if abs(current - value) <= max(0.02, abs(value) * 0.004):
            break
        if current < value:
            low = middle
        else:
            high = middle
    return landed


def ensure_master_eq(bridge: Bridge) -> int:
    for row in bridge.call('master_fx_list')['rows']:
        if 'ReaEQ' in row['name']:
            return int(row['index'])
    result = bridge.call('master_fx_add', name='ReaEQ (Cockos)')
    return int(result.get('flat', {}).get('fx', 0))


def measure(bridge: Bridge, path: str, start: float, end: float) -> tuple:
    bridge.call('render_region', start=start, end=end, path=path, timeout=180.0)
    time.sleep(3.0)
    facts = analyse_file(path)
    return facts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--passes', type=int, default=2)
    parser.add_argument('--start', type=float, default=384)
    parser.add_argument('--end', type=float, default=392)
    parser.add_argument('--path', default='F:/reamcp/reamind/.cache/tilt_check.wav')
    args = parser.parse_args()

    bridge = Bridge(timeout=120.0)
    eq = ensure_master_eq(bridge)
    print(f'master EQ at fx {eq}')

    for iteration in range(args.passes):
        facts = measure(bridge, args.path, args.start, args.end)
        print(f'pass {iteration + 1}: rms {facts.rms_db:.1f} dB  '
              f'centroid {facts.centroid_hz:.0f} Hz')
        deltas = []
        for label, share, target in zip(LABELS, facts.bands_db, TARGETS):
            print(f'    {label:<16} {share:6.1f} dB (target {target:5.1f})'
                  f'  {share - target:+5.1f}')
            deltas.append(share - target)

        # One tilt per pass: lower the low shelf where the low band is too hot,
        # lift the high shelf where the top is short. Half the measured error, so
        # the loop converges instead of oscillating.
        if deltas[0] > 1.0:
            current = _read(bridge, eq, 'Gain-Low Shelf') or -2.5
            target = max(-9.0, current - deltas[0] * 0.5)
            print(f'    low shelf: {set_text(bridge, eq, "Gain-Low Shelf", target)} dB')
        if deltas[3] < -1.0 or deltas[4] < -1.0:
            lift = max(deltas[3], deltas[4])
            current = _read(bridge, eq, 'Gain-High Shelf 4') or 1.5
            target = min(9.0, current - lift * 0.5)
            print(f'    high shelf: {set_text(bridge, eq, "Gain-High Shelf 4", target)} dB')
    facts = measure(bridge, args.path, args.start, args.end)
    print('final:', [round(value, 1) for value in facts.bands_db],
          'LUFS pending')
    return 0


def _read(bridge: Bridge, fx: int, name: str) -> float | None:
    for row in bridge.call('master_plugins')['rows'] if False else []:
        pass
    # Read the value back through the parameter table.
    result = bridge.call('master_fx_params', fx=fx, limit=40)
    for row in result['rows']:
        if row.get('name') == name:
            try:
                return float(str(row.get('formatted', '')).split()[0])
            except (ValueError, IndexError):
                return None
    return None


if __name__ == '__main__':
    raise SystemExit(main())
