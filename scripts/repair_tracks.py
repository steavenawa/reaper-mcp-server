"""Remove audio items from a named track, keeping its MIDI items.

A placement script that resolves track indices by name went wrong once and stacked
21 audio items onto the piano track, on top of its MIDI part. The file is the
place to fix that: the MIDI item must stay, the audio items must go, and the
project has to remain loadable afterwards.

    python scripts/repair_tracks.py --track Piano
    python scripts/repair_tracks.py --track Piano --dry-run
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.core.audio_items import _track_blocks  # noqa: E402

PROJECT = r'D:/DOCU/REAPER Media/ReaMind_Artcore_Piano_180.rpp'


def item_spans(lines: List[str], start: int, end: int) -> List[Tuple[int, int]]:
    spans: List[Tuple[int, int]] = []
    depth = 0
    opened = None
    for index in range(start, end + 1):
        stripped = lines[index].strip()
        if stripped.startswith('<ITEM'):
            opened = index
            depth = 0
        if opened is not None:
            if stripped.startswith('<'):
                depth += 1
            elif stripped.startswith('>'):
                depth -= 1
                if depth == 0:
                    spans.append((opened, index))
                    opened = None
    return spans


def is_midi(lines: List[str], span: Tuple[int,int]) -> bool:
    block = lines[span[0]:span[1] + 1]
    return any(line.strip().startswith('<SOURCE MIDI') for line in block)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', default=PROJECT)
    parser.add_argument('--track', required=True)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    path = Path(args.project)
    lines = path.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True)
    blocks = _track_blocks(lines)
    target = None
    for index, (start, _) in enumerate(blocks):
        for line in lines[start:start + 8]:
            if line.strip().startswith('NAME'):
                if line.strip()[4:].strip().strip('"') == args.track:
                    target = index
                    break
        if target is not None:
            break
    if target is None:
        print('no such track:', args.track)
        return 2

    start, end = blocks[target]
    spans = item_spans(lines, start, end)
    keep = [span for span in spans if is_midi(lines, span)]
    drop = [span for span in spans if not is_midi(lines, span)]
    print(f'{args.track}: {len(spans)} items, keeping {len(keep)} MIDI, '
          f'removing {len(drop)} audio')
    if args.dry_run or not drop:
        return 0

    doomed = set()
    for begin, finish in drop:
        doomed.update(range(begin, finish + 1))
    kept = [line for index, line in enumerate(lines) if index not in doomed]
    backup = path.with_suffix(path.suffix + '.bak')
    shutil.copy2(path, backup)
    path.write_text(''.join(kept), encoding='utf-8')
    print(f'rewrote {path.name}: {len(lines)} -> {len(kept)} lines '
          f'(backup {backup.name})')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
