"""Remove items whose media file no longer exists.

A project that references a file the disk does not have will stop every load with a
modal "replace missing file" dialog, which blocks all unattended work. One bad
path is enough - a single misplaced probe can leave the project unusable.

The fix belongs in the file, not in a dialog: drop the offending ITEM blocks and
say which ones went. RPP is a line-structured chunk tree, so depth counting is
enough to find an item's extent.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path
from typing import List, Tuple

FILE_LINE = re.compile(r'^\s*FILE\s+"?(.+?)"?\s*$')


def _item_blocks(lines: List[str]) -> List[Tuple[int, int]]:
    """Line ranges of every <ITEM ...> block, at any nesting depth inside TRACK.

    The block ends when the depth returns to the level it had *before* the
    ``<ITEM`` line. Comparing against the depth *after* that line matches the
    nested ``<SOURCE>`` closing token instead, which removes the item but leaves
    its own ``>`` behind - an unbalanced chunk that REAPER then refuses to load
    cleanly.
    """
    blocks: List[Tuple[int, int]] = []
    depth = 0
    start = None
    base = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith('<'):
            if stripped.startswith('<ITEM') and start is None:
                start = index
                base = depth
            depth += 1
        elif stripped.startswith('>'):
            depth -= 1
            if start is not None and depth == base:
                blocks.append((start, index))
                start = None
    return blocks


def missing_paths(lines: List[str]) -> List[str]:
    out = []
    for line in lines:
        match = FILE_LINE.match(line)
        if match:
            candidate = Path(match.group(1).replace('\\', '/'))
            if not candidate.exists():
                out.append(match.group(1))
    return out


def clean(path: str, dry_run: bool = False) -> int:
    source = Path(path)
    text = source.read_text(encoding='utf-8', errors='replace')
    lines = text.splitlines(keepends=True)

    # Track which items reference missing media, then remove them from the file.
    blocks = _item_blocks(lines)
    doomed: List[Tuple[int, int, str]] = []
    for start, end in blocks:
        block = lines[start:end + 1]
        missing = missing_paths(block)
        if missing:
            doomed.append((start, end, missing[0]))
    if not doomed:
        print('no items reference missing media')
        return 0

    for start, end, missing in doomed:
        print(f'  drop item at line {start + 1}-{end + 1}: {missing}')
    if dry_run:
        return len(doomed)

    drop = set()
    for start, end, _ in doomed:
        drop.update(range(start, end + 1))
    kept = [line for index, line in enumerate(lines) if index not in drop]
    backup = source.with_suffix(source.suffix + '.bak')
    shutil.copy2(source, backup)
    source.write_text(''.join(kept), encoding='utf-8')
    print(f'  rewrote {source.name} ({len(lines)} -> {len(kept)} lines), '
          f'backup {backup.name}')
    return len(doomed)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('project')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    if not Path(args.project).exists():
        print('no such project:', args.project)
        return 2
    removed = clean(args.project, args.dry_run)
    print(f'{removed} item(s) removed')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
