"""Dump a plugin's preset list, so sounds can be chosen by name.

A synth's factory presets are a better map of what it can do than any parameter
dump: "Warm Pad", "Airy Strings", "Pluck Lead" say more than cutoff = 0.42 does.
REAPER exposes the preset list through TrackFX_SetPresetByIndex + GetPreset, so
the list is walkable, and the result is cached to JSON for reuse.

    python scripts/vital_presets.py              # scan and report by category
    python scripts/vital_presets.py --cached     # report from the cache only
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.reaper.bridge import Bridge  # noqa: E402

CACHE = ROOT / 'assets' / 'vital_presets.json'

#: Substrings that identify the four sounds this arrangement needs.
CATEGORIES = {
    'pad': ('pad', 'atmos', 'cloud', 'drone', 'warm', 'soft', 'ambient'),
    'strings': ('string', 'bow', 'cello', 'viola', 'ensemble', 'orchestr'),
    'choir': ('choir', 'vocal', 'voice', 'breath', 'aah'),
    'pluck': ('pluck', 'arp', 'bell', 'mallet', 'pizz'),
    'bass': ('bass', 'sub', 'low'),
    'brass': ('brass', 'horn'),
    'keys': ('key', 'piano', 'ep '),
}


def scan(bridge: Bridge, track: int, fx: int, chunk: int = 120) -> Dict[int, str]:
    count = int(bridge.call('fx_preset_count', track=track, fx=fx)['flat'].get('count', 0))
    names: Dict[int, str] = {}
    for start in range(0, count, chunk):
        rows = bridge.call('fx_preset_scan', track=track, fx=fx,
                           **{'from': start, 'to': min(count, start + chunk)},
                           timeout=60.0)['rows']
        for row in rows:
            if row.get('index', '').isdigit():
                names[int(row['index'])] = row['name']
    return names


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--track', type=int, default=None)
    parser.add_argument('--cached', action='store_true')
    parser.add_argument('--limit', type=int, default=6)
    args = parser.parse_args()

    if args.cached or not CACHE.exists():
        if not CACHE.exists():
            print('no cache yet; run without --cached once')
            return 2
        names = {int(key): value for key, value in
                 json.loads(CACHE.read_text(encoding='utf-8')).items()}
    else:
        bridge = Bridge(timeout=60.0)
        track = args.track
        if track is None:
            tracks = {row['name']: int(row['index'])
                      for row in bridge.call('tracks')['rows']}
            track = tracks.get('Arp', 0)
        bridge.call('fx_add', track=track, name='Vital')
        names = scan(bridge, track, 0)
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps({str(k): v for k, v in sorted(names.items())},
                                    ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'scanned {len(names)} presets -> {CACHE}')

    print(f'\n{len(names)} presets. Matches by category:')
    for category, needles in CATEGORIES.items():
        hits = [(index, name) for index, name in sorted(names.items())
                if any(needle in name.lower() for needle in needles)]
        print(f'\n{category} ({len(hits)}):')
        for index, name in hits[:args.limit]:
            print(f'  [{index:>3}] {name}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
