"""Recalibrate with sustained-part compensation, then measure the render.

Peak metering favours transients: a sustained sine at the same peak carries far
more energy than a kick. So the sustained low end gets a lower peak target than
the kit, and the result is checked against the band balance of a render rather
than against the meters alone.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(r'F:\reamcp\reamind')
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import pyloudnorm as pyln  # noqa: E402
import soundfile as sf  # noqa: E402

from make_artcore_long import calibrate_mix  # noqa: E402
from reamind.analysis.audio import analyse_file  # noqa: E402
from reamind.reaper.bridge import Bridge  # noqa: E402

PROJECT = r'D:/DOCU/REAPER Media/ReaMind_Artcore_Piano_180.rpp'


def main() -> int:
    bridge = Bridge(timeout=120.0)
    indexes = {row['name']: int(row['index']) for row in bridge.call('tracks')['rows']}

    # Trim the sustained low end at the source; a master shelf cannot move a
    # band share because it scales the numerator and denominator together.
    for _ in range(2):
        calibrate_mix(bridge, indexes, seconds=5.0)
    for name, delta in (('Sub', -6.0), ('Kick', -4.0), ('Perc', -2.0)):
        if name in indexes:
            row = next(r for r in bridge.call('tracks')['rows']
                       if int(r['index']) == indexes[name])
            volume = float(row['volume']) * 10 ** (delta / 20.0)
            bridge.call('set_track', track=indexes[name], volume=round(volume, 4))
            print(f'  {name}: {delta:+.1f} dB -> fader {volume:.3f}')
    for name, delta in (('Strings', 2.0), ('StringsHi', 3.0), ('Choir', 2.5)):
        if name in indexes:
            row = next(r for r in bridge.call('tracks')['rows']
                       if int(r['index']) == indexes[name])
            volume = float(row['volume']) * 10 ** (delta / 20.0)
            bridge.call('set_track', track=indexes[name], volume=round(volume, 4))
            print(f'  {name}: {delta:+.1f} dB -> fader {volume:.3f}')

    bridge.call('save_project', path=PROJECT, timeout=60.0)
    print('saved')

    bridge.call('render_region', start=384, end=392,
                path='F:/reamcp/reamind/.cache/final_check.wav', timeout=180.0)
    time.sleep(3.0)
    facts = analyse_file('F:/reamcp/reamind/.cache/final_check.wav')
    print('bands:', [round(value, 1) for value in facts.bands_db])
    print(f'rms {facts.rms_db:.1f} dB  peak '
          f'{20 * __import__("math").log10(facts.peak + 1e-12):.1f} dB  '
          f'centroid {facts.centroid_hz:.0f} Hz')
    data, rate = sf.read('F:/reamcp/reamind/.cache/final_check.wav', always_2d=True)
    print(f'LUFS {pyln.Meter(rate).integrated_loudness(data):.1f}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
