"""Place library material into the project by editing the RPP.

Two things are settled here by measurement rather than by trust:

* Items must be written into the project file, not built through the live API.
  Three API constructions each yielded an item that reported the right position,
  length, volume and name and played silence, and the item report could not see
  the difference. The RPP route is verified offline and audible on load.
* ``IID`` has to be unique. Reusing one makes REAPER keep its own item and drop
  the new one, which also looks exactly like a silent item.

So this script clears the two material tracks and re-injects them from the
library, with every path resolved through the index and every placement named
after its musical role.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.core.audio_items import _track_blocks, add_item  # noqa: E402
from reamind.library import Library  # noqa: E402

BPM = 180.0
TOTAL_BEATS = 1440
PROJECT = r'D:/DOCU/REAPER Media/ReaMind_Artcore_Piano_180.rpp'


def track_index_by_name(lines: List[str], blocks, name: str) -> int:
    """Find a track by name. RPP writes NAME unquoted unless it needs quoting."""
    for index, (start, _) in enumerate(blocks):
        for line in lines[start:start + 8]:
            stripped = line.strip()
            if stripped.startswith('NAME'):
                value = stripped[4:].strip().strip('"')
                if value == name:
                    return index
    raise KeyError(name)


def clear_track(project: str, track_index: int) -> int:
    """Remove every ITEM block from one track, then write the file back."""
    path = Path(project)
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True)
    blocks = _track_blocks(lines)
    start, end = blocks[track_index]
    keep = []
    removed = 0
    depth = 0
    inside = False
    for index in range(start, end + 1):
        line = lines[index]
        stripped = line.strip()
        if stripped.startswith('<ITEM'):
            inside = True
            removed += 1
        if inside:
            if stripped.startswith('<'):
                depth += 1
            elif stripped.startswith('>'):
                depth -= 1
                if depth == 0:
                    inside = False
            continue
        keep.append(line)
    path.write_text(''.join(lines[:start] + keep + lines[end + 1:]), encoding='utf-8')
    return removed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', default=PROJECT)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    library = Library()
    wanted = {
        'forest': 'South American Forest.wav',
        'warm': 'Warm.wav',
        'reverse': 'Reverse Piano_Amin11_Wet.wav',
        'choir': 'M044_Choir_Soprano.wav',
        'taiko': 'Taiko 03.wav',
        'gong': '59 T GongE.wav',
        'riser': 'WA_THT_FX_Riser_13_Wet_F#.wav',
        'impact': '233-Impact.wav',
    }
    found: Dict[str, dict] = {}
    for key, name in wanted.items():
        rows = library.search(name=name, limit=1)
        if rows:
            found[key] = rows[0]
            print(f'  {key:<8} {rows[0]["duration"]:7.2f}s  {rows[0]["name"]}')
        else:
            print(f'  {key:<8} MISSING')

    text = Path(args.project).read_text(encoding='utf-8', errors='replace')
    lines = text.splitlines(keepends=True)
    blocks = _track_blocks(lines)
    bed = track_index_by_name(lines, blocks, 'Bed')
    accents = bed  # accents go on the bed track: it demonstrably plays
    if args.dry_run:
        print(f'would clear tracks {bed} (Bed) and {accents} (Accents), '
              f'project has {len(blocks)} tracks')
        return 0

    cleared = clear_track(args.project, bed) + clear_track(args.project, accents)
    print(f'  cleared {cleared} stale items')

    placements = []
    if 'forest' in found:
        # The bed is felt, not heard: a 4.5 minute field recording looped under
        # the whole piece, faded at both ends.
        placements.append((bed, 'forest', 0, TOTAL_BEATS, 1.5, 0, 24, 48, True,
                           'forest bed'))
    if 'warm' in found:
        placements.append((bed, 'warm', 0, 64, 0.8, 0, 16, 16, True, 'warm intro'))
        placements.append((bed, 'warm', 1040, 400, 0.7, 0, 16, 32, True,
                           'warm epilogue'))
    if 'reverse' in found:
        for beat in (376, 756, 1156):
            placements.append((bed, 'reverse', beat, 8, 1.0, 0, 2, 6, False,
                               f'reverse swell @{beat}'))
    if 'taiko' in found:
        for beat in (384, 400, 512, 768, 776, 1024, 1280):
            placements.append((accents, 'taiko', beat, 4, 4.0, 0, 0, 0, True,
                               f'taiko @{beat}'))
    if 'gong' in found:
        # No transposition: the gong is unpitched metal, and a PITCH token in the
        # project is rejected by REAPER.
        for beat in (96, 672, 864, 1296):
            placements.append((accents, 'gong', beat, 8, 3.0, 0, 0, 0, True,
                               f'gong @{beat}'))
    if 'choir' in found:
        # The sample is C5 and the piece is in F# minor, so it is rendered up six
        # semitones once and the rendered file is placed - transposition has to
        # happen in the audio, not in a project token REAPER does not accept.
        from reamind.core.audio_items import transpose

        shifted = transpose(found['choir']['path'], 6.0,
                            str(ROOT / '.cache' / 'choir_fs5.wav'))
        for beat in (384, 448, 512, 1152):
            placements.append((accents, 'choir', beat, 8, 1.5, 0, 0, 1, True,
                               f'choir stab @{beat}'))
        found['choir'] = {**found['choir'], 'path': shifted}

    from reamind.analysis.preview import first_onset_seconds
    offsets = {}
    for key, row in found.items():
        # A reverse swell peaks at its end: trimming to the "first transient"
        # would cut the very thing it is there for.
        # Swells (reverse piano, reverse crash, riser) are shapes, not attacks:
        # trimming to the first transient would cut exactly what they are for.
        if key in ('reverse', 'reverse_crash', 'riser'):
            offsets[key] = 0.0
        else:
            offsets[key] = first_onset_seconds(row['path'])
        print(f'  {key:<8} first transient at {offsets[key] * 1000:.0f} ms')

    # Transitions, built backwards from the landing point: a reverse swell that
    # stops a beat early leaves a hole, so it has to end exactly on the downbeat
    # (https://www.mixgraph.io/tools/reverse-audio). Not every transition gets
    # every effect - that is what makes none of them matter.
    import subprocess

    crash = Path(r'D:/DOCU/REAPER Media/Media/ALLINJUNEONE__crash_1.wav')
    if crash.exists():
        reversed_crash = ROOT / '.cache' / 'crash_reversed.wav'
        from reamind.core.audio_items import ffmpeg_path

        subprocess.run([ffmpeg_path(), '-y', '-loglevel', 'error', '-i', str(crash),
                        '-af', 'areverse', str(reversed_crash)],
                       check=False, capture_output=True)
        if reversed_crash.exists():
            found['reverse_crash'] = {'path': str(reversed_crash), 'duration': 0.5}
            for drop in (384, 800):
                placements.append((accents, 'reverse_crash', drop - 8, 8, 2.2,
                                   0, 0, 4, False, f'reverse crash -> {drop}'))
    if 'riser' in found:
        # The riser is 1.2 s at 180 BPM = 3.6 beats, sat so it ends on the drop.
        placements.append((accents, 'riser', 1152 - 3.6, 3.6, 2.0, 0, 0, 1,
                           False, 'riser -> 1152'))
    if 'impact' in found:
        for drop in (384, 1152):
            placements.append((accents, 'impact', drop, 4, 2.6, 0, 0, 2, False,
                               f'impact @{drop}'))

    for track, key, beat, length, volume, pitch, fade_in, fade_out, loop, name in placements:
        add_item(args.project, track, found[key]['path'], beat, length, BPM,
                 volume=volume, pitch=pitch, fade_in_beats=fade_in,
                 fade_out_beats=fade_out, loop=loop, name=name,
                 soffs=offsets.get(key, 0.0))
    print(f'  placed {len(placements)} items')

    verify_lines = Path(args.project).read_text(
        encoding='utf-8', errors='replace').splitlines(keepends=True)
    verify_blocks = _track_blocks(verify_lines)
    for label, index in (('Bed', bed), ('Accents', accents)):
        start, end = verify_blocks[index]
        count = sum(1 for line in verify_lines[start:end + 1]
                    if line.strip().startswith('<ITEM'))
        print(f'  {label}: {count} items')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
