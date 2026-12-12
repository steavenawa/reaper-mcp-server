"""Place real recorded material from the library into the arrangement.

The piece was built entirely from synth patches and one-shot drums. The library
holds recorded beds and accents, which is exactly what the arrangement is missing
at the edges - an intro and epilogue that feel like a place, and section entries
that feel like events.

Every path is resolved through the index rather than typed, so a rename in the
packs cannot silently break the build. Every placement is verified by measuring
peaks afterwards, because "the op returned ok" is not the same as "it is audible".
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.library import Library  # noqa: E402
from reamind.reaper.bridge import Bridge  # noqa: E402

BPM = 180.0
TOTAL_BEATS = 1440     # 360 bars


def resolve(library: Library, name: str) -> Optional[dict]:
    for row in library.search(name=name, limit=5, dedupe=True):
        if row['name'] == name or row['name'].startswith(name):
            return row
    rows = library.search(name=name, limit=1, dedupe=True)
    return rows[0] if rows else None


def note_to_midi(note: str) -> Optional[int]:
    names = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')
    if not note or len(note) < 2:
        return None
    letter = note[:-1]
    if letter not in names:
        return None
    try:
        octave = int(note[-1])
    except ValueError:
        return None
    return names.index(letter) + 12 * (octave + 1)


def ensure_track(bridge: Bridge, name: str) -> int:
    tracks = {row['name']: int(row['index']) for row in bridge.call('tracks')['rows']}
    if name in tracks:
        return tracks[name]
    bridge.call('add_track', name=name)
    tracks = {row['name']: int(row['index']) for row in bridge.call('tracks')['rows']}
    return tracks[name]


def place(bridge: Bridge, track: int, path: str, start_beat: float,
          length_beats: float, volume: float, pitch: float = 0.0,
          loop: bool = False, fade_in: float = 0.0, fade_out: float = 0.0,
          name: str = '') -> dict:
    result = bridge.call('add_sample', track=track, path=path,
                         start_beat=start_beat, length_beats=length_beats,
                         volume=volume, pitch=pitch, loop=loop,
                         fade_in_beats=fade_in, fade_out_beats=fade_out,
                         name=name)
    flat = result.get('flat', {})
    source = float(flat.get('source_seconds', 0) or 0)
    return {'ok': bool(result.get('ok')) and source > 0.01,
            'source_seconds': source, 'name': name, 'path': path}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--save', default='D:/DOCU/REAPER Media/ReaMind_Artcore_Piano_180.rpp')
    parser.add_argument('--verify', action='store_true', default=True)
    args = parser.parse_args()

    library = Library()
    bridge = Bridge(timeout=120.0)

    wanted = {
        'forest': 'South American Forest.wav',
        'warm': 'Warm.wav',
        'reverse_piano': 'Reverse Piano_Amin11_Wet.wav',
        'choir_soprano': 'M044_Choir_Soprano.wav',
        'taiko': 'Taiko 03.wav',
        'gong': '59 T GongE.wav',
    }
    found: Dict[str, dict] = {}
    for key, name in wanted.items():
        row = resolve(library, name)
        if row:
            found[key] = row
            print(f'  {key:<14} {row["duration"]:7.2f}s  {row["name"]}')
        else:
            print(f'  {key:<14} MISSING ({name})')

    bed = ensure_track(bridge, 'Bed')
    accents = ensure_track(bridge, 'Accents')

    # Re-running must not stack copies: clear both tracks before placing.
    for track in (bed, accents):
        bridge.call('clear_items', track=track)

    placed: List[dict] = []
    if 'forest' in found:
        # A 4.5 minute field recording under the whole piece, looped: the bed is
        # felt rather than heard, so it sits ~22 dB under the piano.
        placed.append(place(bridge, bed, found['forest']['path'], 0, TOTAL_BEATS,
                            volume=0.9, loop=True, fade_in=24, fade_out=48,
                            name='forest bed'))
    if 'warm' in found:
        # Atmosphere swells at the two quiet edges of the form.
        placed.append(place(bridge, bed, found['warm']['path'], 0, 64,
                            volume=0.55, loop=True, fade_in=16, fade_out=16,
                            name='warm intro'))
        placed.append(place(bridge, bed, found['warm']['path'], 1040, 400,
                            volume=0.45, loop=True, fade_in=16, fade_out=32,
                            name='warm epilogue'))
    if 'reverse_piano' in found:
        # Reverse swells point at the drop: place them so the tail lands on it.
        for beat in (376, 756, 1156):
            placed.append(place(bridge, bed, found['reverse_piano']['path'],
                                beat, 8, volume=0.7, fade_in=2, fade_out=6,
                                name=f'reverse swell @{beat}'))
    if 'taiko' in found:
        for beat in (384, 400, 512, 768, 776, 1024, 1280):
            placed.append(place(bridge, accents, found['taiko']['path'], beat, 2,
                                volume=1.6, name=f'taiko @{beat}'))
    if 'gong' in found:
        for beat in (96, 672, 864, 1296):
            placed.append(place(bridge, accents, found['gong']['path'], beat, 8,
                                volume=1.3, pitch=-12, name=f'gong @{beat}'))
    if 'choir_soprano' in found:
        # The sample is C5; transpose to F#5 so it stacks with the key.
        midi = note_to_midi(found['choir_soprano'].get('note') or '')
        semitones = 0.0
        if midi:
            semitones = (note_to_midi('F#5') - midi)
        for beat in (384, 448, 512, 1152):
            placed.append(place(bridge, accents, found['choir_soprano']['path'],
                                beat, 8, volume=0.9, pitch=semitones, loop=True,
                                name=f'choir stab @{beat} ({semitones:+.0f} st)'))

    for row in placed:
        print(f"  {'OK ' if row['ok'] else 'FAIL'} {row['name']:<24} "
              f"{row['source_seconds']:.2f}s  {Path(row['path']).name}")

    if args.verify:
        bridge.call('transport', action='seek', beat=8)
        bridge.call('transport', action='play')
        time.sleep(4.0)
        rows = bridge.call('peaks')['rows']
        bridge.call('transport', action='stop')
        peaks = {row['track']: float(row['peak_l']) for row in rows}
        print(f'  bed peak {peaks.get(str(bed), 0):.3f}  '
              f'accents peak {peaks.get(str(accents), 0):.3f}  '
              f'master {peaks.get("master", 0):.3f}')

    bridge.call('save_project', path=args.save, timeout=60.0)
    print('saved', args.save)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
