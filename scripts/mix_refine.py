"""Iterate the mix toward its targets, then measure the result on a render.

One calibration pass lands the faders approximately; the second and third
converge, because the first pass changes the balance that the meters measure.
This is the "keep measuring" loop in its smallest form: adjust, measure, repeat,
then render and look at the spectrum instead of trusting the meters alone.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

from make_artcore_long import calibrate_mix  # noqa: E402
from reamind.analysis.audio import analyse_file  # noqa: E402
from reamind.reaper.bridge import Bridge  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--passes', type=int, default=2)
    parser.add_argument('--save', default='D:/DOCU/REAPER Media/ReaMind_Artcore_Piano_180.rpp')
    parser.add_argument('--render', default='F:/reamcp/reamind/.cache/mix_check.wav')
    args = parser.parse_args()

    bridge = Bridge(timeout=60.0)
    indexes = {row['name']: int(row['index']) for row in bridge.call('tracks')['rows']}
    for iteration in range(args.passes):
        print(f'pass {iteration + 1}:')
        calibrate_mix(bridge, indexes, seconds=5.0)

    bridge.call('save_project', path=args.save, timeout=60.0)
    print('saved', args.save)

    print('rendering 8 bars of climax 1...')
    render = bridge.call('render_region', start=384, end=392,
                         path=args.render, timeout=180.0)
    print('  render:', render.get('ok'), render.get('error') or '')
    time.sleep(3.0)

    candidates = sorted(Path(args.render).parent.glob('mix_check*.wav'),
                        key=lambda path: path.stat().st_mtime)
    if not candidates:
        print('  no render written')
        return 1
    target = candidates[-1]
    facts = analyse_file(str(target))
    print(f'  {target.name}: {facts.duration:.2f}s '
          f'rms {facts.rms_db:.1f} dB peak {20 * __import__("math").log10(facts.peak + 1e-12):.1f} dB '
          f'crest {facts.crest_db:.1f} dB centroid {facts.centroid_hz:.0f} Hz')
    labels = ('low 20-120', 'lowmid 120-500', 'mid 500-2k', 'himid 2k-8k', 'air 8k-20k')
    for label, value in zip(labels, facts.bands_db):
        print(f'    {label:<16} {value:6.1f} dB share')
    try:
        import pyloudnorm as pyln
        import soundfile as sf

        data, rate = sf.read(str(target), always_2d=True)
        print(f'    integrated loudness {pyln.Meter(rate).integrated_loudness(data):.1f} LUFS')
    except Exception as error:
        print('    loudness skipped:', error)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
