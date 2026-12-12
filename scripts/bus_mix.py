"""Build the bus structure, then balance the buses by measuring them.

The mix was balanced per track, which cannot work: a fader move on one of eleven
tracks says nothing about how a group sits in the whole. So the parts are grouped
into the five buses the arrangement is actually made of, each bus gets its own
processing, and then each bus is *rendered solo and measured* before its fader is
set. That is the only way "the bed is too loud" becomes a number.

Atmos gets different treatment on purpose. A bed is meant to be felt rather than
heard, so it is high-passed (no rumble competing with the sub), compressed hard
(so it holds a constant presence instead of swelling in the gaps), and then set
well below everything else.

Routing uses sends with the member's master send switched off, not folders:
folders are positional, so grouping would mean reordering the track list, and the
routing is what a stem export actually needs.
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

from make_artcore_long import _put, _ensure_fx  # noqa: E402
from reamind.analysis.audio import analyse_file  # noqa: E402
from reamind.reaper.bridge import Bridge  # noqa: E402

BUSES: Dict[str, List[str]] = {
    'BUS PIANO': ['Piano'],
    'BUS SYNTH': ['Strings', 'StringsHi', 'Choir', 'Arp'],
    'BUS BASS': ['Sub', 'Bass'],
    'BUS DRUMS': ['Kick', 'Snare', 'Hat', 'Perc', 'Accents'],
    'BUS ATMOS': ['Bed'],
}

#: RMS target per bus, in dBFS, measured on a soloed render of the climax.
TARGETS = {
    'BUS PIANO': -20.0,
    'BUS SYNTH': -24.0,
    'BUS BASS': -21.0,
    'BUS DRUMS': -18.0,
    'BUS ATMOS': -36.0,
}


def ensure_track(bridge: Bridge, name: str) -> int:
    tracks = {row['name']: int(row['index']) for row in bridge.call('tracks')['rows']}
    if name in tracks:
        return tracks[name]
    bridge.call('add_track', name=name)
    tracks = {row['name']: int(row['index']) for row in bridge.call('tracks')['rows']}
    return tracks[name]


def route(bridge: Bridge, members: List[str], bus: int) -> None:
    tracks = {row['name']: int(row['index']) for row in bridge.call('tracks')['rows']}
    for name in members:
        index = tracks.get(name)
        if index is None:
            continue
        # Never touch the member's fader here: the per-track mix is already set,
        # and resetting it to unity threw away that balance on the first run.
        bridge.call('set_track', track=index, main_send=False)
        # mode 0 = post-fader/post-pan. A pre-FX send from a MIDI track carries
        # MIDI, not audio, because the instrument that makes the sound *is* an FX -
        # so every such send was silent while the audio-item tracks worked.
        bridge.call('add_send', source=index, target=bus, dst_channel=0,
                    volume=1.0, mode=0)


def process(bridge: Bridge, name: str, bus: int) -> None:
    """Per-bus processing: glue everywhere, and a real squeeze on the atmos."""
    comp = _ensure_fx(bridge, bus, 'ReaComp (Cockos)')
    eq = _ensure_fx(bridge, bus, 'ReaEQ (Cockos)')
    if name == 'BUS ATMOS':
        # A pad bed wants a constant presence: no rumble, no swells.
        _put(bridge, bus, eq, 'Freq-High Pass 5', 70, 'atmos high pass')
        _put(bridge, bus, eq, 'Freq-Low Shelf', 140, 'atmos low shelf freq')
        _put(bridge, bus, eq, 'Gain-Low Shelf', -3.0, 'atmos low shelf')
        _put(bridge, bus, comp, 'Threshold', -34, 'atmos comp threshold')
        _put(bridge, bus, comp, 'Ratio', 6.0, 'atmos comp ratio')
        _put(bridge, bus, comp, 'Attack', 5, 'atmos comp attack')
        _put(bridge, bus, comp, 'Release', 320, 'atmos comp release')
        _put(bridge, bus, comp, 'RMS size', 30, 'atmos comp rms')
    elif name == 'BUS DRUMS':
        _put(bridge, bus, comp, 'Threshold', -16, 'drums glue threshold')
        _put(bridge, bus, comp, 'Ratio', 3.0, 'drums glue ratio')
        _put(bridge, bus, comp, 'Attack', 12, 'drums glue attack')
        _put(bridge, bus, comp, 'Release', 120, 'drums glue release')
    else:
        _put(bridge, bus, comp, 'Threshold', -20, 'glue threshold')
        _put(bridge, bus, comp, 'Ratio', 2.0, 'glue ratio')
        _put(bridge, bus, comp, 'Attack', 25, 'glue attack')
        _put(bridge, bus, comp, 'Release', 220, 'glue release')
    # Slight lift on top so the bus does not go dull as it gets compressed.
    _put(bridge, bus, eq, 'Freq-High Shelf 4', 9000, 'bus air freq')
    _put(bridge, bus, eq, 'Gain-High Shelf 4', 1.0, 'bus air')


def measure_bus(bridge: Bridge, bus: int, name: str, start: float, end: float,
                path: str) -> float:
    """Solo the bus, render the range through the master, return its RMS."""
    # Mute the *other buses*, never the members: a member's only path to the
    # master is its send, and muting it would mute the bus it feeds. This was why
    # every bus measured as silence on the first attempt.
    rows = bridge.call('tracks')['rows']
    bus_names = set(BUSES)
    for row in rows:
        if row['name'] in bus_names:
            bridge.call('set_track', track=int(row['index']),
                        mute=(int(row['index']) != bus))
    bridge.call('render_region', start=start, end=end, path=path, timeout=180.0)
    time.sleep(2.0)
    for row in rows:
        if row['name'] in bus_names:
            bridge.call('set_track', track=int(row['index']), mute=False)
    if not Path(path).exists():
        return -240.0
    facts = analyse_file(path)
    return float(facts.rms_db)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--start', type=float, default=384)
    parser.add_argument('--end', type=float, default=392)
    parser.add_argument('--passes', type=int, default=1)
    parser.add_argument('--save', default='D:/DOCU/REAPER Media/ReaMind_Artcore_Piano_180.rpp')
    parser.add_argument('--render-dir', default='F:/reamcp/reamind/.cache/bus')
    args = parser.parse_args()

    bridge = Bridge(timeout=120.0)
    Path(args.render_dir).mkdir(parents=True, exist_ok=True)

    print('routing:')
    # Re-running must not stack sends: two copies per member doubles the level and
    # makes every later measurement meaninglessly loud.
    bridge.call('clear_sends', all=True)
    indices = {}
    for name, members in BUSES.items():
        bus = ensure_track(bridge, name)
        indices[name] = bus
        route(bridge, members, bus)
        print(f'  {name:<11} <- {", ".join(members)}')

    print('processing:')
    for name, bus in indices.items():
        process(bridge, name, bus)

    for iteration in range(args.passes):
        print(f'measuring pass {iteration + 1}:')
        for name, bus in indices.items():
            path = f'{args.render_dir}/{name.replace(" ", "_").lower()}.wav'
            level = measure_bus(bridge, bus, name, args.start, args.end, path)
            target = TARGETS[name]
            row = next(r for r in bridge.call('tracks')['rows']
                       if int(r['index']) == bus)
            current = float(row['volume'])
            if level <= -200:
                print(f'  {name:<11} silent, leaving fader at {current:.2f}')
                continue
            delta = target - level
            new = max(0.05, min(2.0, current * 10 ** (delta / 20.0)))
            bridge.call('set_track', track=bus, volume=round(new, 4))
            print(f'  {name:<11} rms {level:6.1f} -> target {target:6.1f} dB '
                  f'=> fader {current:.2f} -> {new:.2f}')

    bridge.call('save_project', path=args.save, timeout=60.0)
    print('saved', args.save)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
