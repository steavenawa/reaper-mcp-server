"""Harvest a plugin's saved state out of existing ``.rpp`` projects.

Some plugins cannot be configured from ReaScript at all - Kontakt being the
canonical example: the library you load lives entirely inside the plugin's own
UI and its state blob, and REAPER exposes no setter. The state *is* stored in
any project that used the plugin, though, so the practical move is to harvest it
once and keep it as a reusable asset.

This script:
1. walks a directory for ``.rpp`` files,
2. pulls every ``<VST ...>`` chunk whose header matches a pattern,
3. decodes the base64 payload (REAPER writes several independently padded
   records, so each line is decoded separately),
4. reports the decoded size and greps it - after trying zlib - for marker
   strings, so you can tell which instrument a chunk actually contains.

Usage:
    python scripts/harvest_fx_state.py "D:\\DOCU\\REAPER Media" --match "Kontakt 8"
    python scripts/harvest_fx_state.py <dir> --match "Kontakt 8" --grep Gentleman
    python scripts/harvest_fx_state.py <dir> --match "Kontakt 8" --save best.state
"""

from __future__ import annotations

import argparse
import base64
import binascii
import sys
import zlib
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.core.rpp import RppChunk, RppDoc  # noqa: E402

PLUGIN_CHUNKS = {'VST', 'VST3', 'AU', 'CLAP', 'DX', 'LV2', 'JS'}


def _decode_payload(lines: List[str]) -> bytes:
    """Decode REAPER's base64 payload.

    REAPER stores plugin state as several independently padded base64 records,
    not one stream, so joining first and decoding once fails on real files.
    """
    out = bytearray()
    buffer = ''
    for line in lines:
        buffer += line.strip()
        try:
            out.extend(base64.b64decode(buffer, validate=True))
            buffer = ''
        except (binascii.Error, ValueError):
            continue
    if buffer:
        padded = buffer + '=' * (-len(buffer) % 4)
        try:
            out.extend(base64.b64decode(padded))
        except (binascii.Error, ValueError):
            pass
    return bytes(out)


def _maybe_inflate(data: bytes) -> Optional[bytes]:
    for window in (15, -15, 31):
        try:
            return zlib.decompress(data, window)
        except zlib.error:
            continue
    return None


def _looks_textual(data: bytes) -> bool:
    sample = data[:2000]
    if not sample:
        return False
    printable = sum(1 for byte in sample if 32 <= byte < 127 or byte in (9, 10, 13))
    return printable / len(sample) > 0.85


def harvest(path: Path, match: str) -> List[Tuple[Path, str, int, bytes]]:
    try:
        doc = RppDoc.load(path)
    except Exception:
        return []
    found: List[Tuple[Path, str, int, bytes]] = []
    for chunk in doc.root.iter():
        if chunk.name not in PLUGIN_CHUNKS or not chunk.args:
            continue
        header = chunk.args[0]
        if match.lower() not in header.lower():
            continue
        payload = _decode_payload([doc.lines[index] for index in chunk.lines])
        found.append((path, header, len(payload), payload))
    return found


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('directory')
    parser.add_argument('--match', required=True,
                        help='substring of the plugin header, e.g. "Kontakt 8"')
    parser.add_argument('--grep', default='',
                        help='marker string to look for inside the decoded state')
    parser.add_argument('--save', help='write the largest decoded state here')
    args = parser.parse_args(argv)

    directory = Path(args.directory)
    if not directory.exists():
        print(f'no such directory: {directory}')
        return 2

    results: List[Tuple[Path, str, int, bytes]] = []
    for path in sorted(directory.glob('*.rpp')):
        results.extend(harvest(path, args.match))
    if not results:
        print(f'no {args.match!r} chunk found')
        return 1

    results.sort(key=lambda item: item[2], reverse=True)
    print(f'{"project":<34}{"bytes":>10}  header')
    for path, header, size, payload in results:
        extra = ''
        if args.grep:
            needle = args.grep.lower().encode()
            hit = needle in payload.lower()
            if not hit:
                inflated = _maybe_inflate(payload)
                if inflated is not None:
                    hit = needle in inflated.lower()
            extra = '  <- ' + args.grep if hit else ''
        print(f'{path.name[:33]:<34}{size:>10}  {header[:48]}{extra}')

    best_path, header, size, payload = results[0]
    inflated = _maybe_inflate(payload)
    print(f'\nlargest: {best_path.name} -> {size} bytes ({header})')
    print(f'  inflates: {inflated is not None}'
          f'{" (" + str(len(inflated)) + " bytes)" if inflated else ""}')
    body = inflated or payload
    print(f'  textual: {_looks_textual(body)}')

    if args.grep:
        needles = [args.grep.lower().encode()]
        for needle in needles:
            for label, blob in (('raw', payload), ('inflated', inflated)):
                if blob and needle in blob.lower():
                    print(f'  found {args.grep!r} in {label} state')
                    index = blob.lower().find(needle)
                    preview = blob[max(0, index - 40):index + 80]
                    print(f'    ...{preview!r}...')
                    break

    if args.save:
        target = Path(args.save)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        print(f'\nwrote {target} ({size} bytes)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
