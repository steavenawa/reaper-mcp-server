"""Add audio items by editing the project file.

The live API route to this was unreliable: three different constructions of an
audio item (hand-built take, active-take reuse, and REAPER's own InsertMedia)
each produced an item that reported the right position, length, volume and name
and played silence - or landed on a different track than asked. Verifying through
the item report could not see the difference.

Writing the ``<ITEM>`` block into the RPP instead sidesteps that entirely: REAPER's
own parser builds the item on load, and the result is verifiable offline by
reading the file back. The chunk format is plain text, so this needs no API and
cannot be silently wrong about the source.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import List, Optional, Tuple


def _track_blocks(lines: List[str]) -> List[Tuple[int, int]]:
    blocks: List[Tuple[int, int]] = []
    depth = 0
    start = None
    base = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith('<'):
            if stripped.startswith('<TRACK') and start is None:
                start = index
                base = depth
            depth += 1
        elif stripped.startswith('>'):
            depth -= 1
            if start is not None and depth == base:
                blocks.append((start, index))
                start = None
    return blocks


def _seconds(beats: float, bpm: float) -> float:
    return beats * 60.0 / bpm


def item_block(path: str, position: float, length: float, volume: float = 1.0,
               pitch: float = 0.0, fade_in: float = 0.0, fade_out: float = 0.0,
               loop: bool = False, name: str = '', iid: int = 1,
               soffs: float = 0.0) -> List[str]:
    """The RPP text for one audio item (position and length in seconds).

    ``iid`` must be unique across the project: reusing an existing one makes
    REAPER keep its own item and quietly drop this one, which looks exactly like
    an item that plays silence. The fade lines also copy REAPER's thirteen-number
    form rather than a shortened one.
    """
    lines = [
        '    <ITEM',
        f'      POSITION {position:.9f}',
        '      SNAPOFFS 0',
        f'      LENGTH {length:.9f}',
        '      LOOP 1' if loop else '      LOOP 0',
        '      ALLTAKES 0',
        f'      FADEIN 1 {fade_in:.9f} 0 1 0 0 0 1 0 0 1 0 0',
        f'      FADEOUT 1 {fade_out:.9f} 0 1 0 0 0 1 0 0 1 0 0',
        '      MUTE 0 0',
        '      SEL 0',
        f'      IGUID {{{_guid()}}}',
        f'      IID {iid}',
        f'      NAME "{name or Path(path).stem}"',
        f'      VOLPAN {volume:.6f} 0 1 -1',
        f'      SOFFS {soffs:.9f}',
        '      PLAYRATE 1 1 0 -1 0 0.0025',
    ]
    if pitch:
        lines.append(f'      PITCH {pitch:.6f}')
    lines += [
        '      CHANMODE 0',
        f'      GUID {{{_guid()}}}',
        '      <SOURCE WAVE',
        f'        FILE "{path}"',
        '      >',
        '    >',
    ]
    return [line + '\n' for line in lines]


def ffmpeg_path(explicit: str | None = None) -> str:
    """Locate ffmpeg: an explicit path, then PATH, then the bundled copies."""
    import os
    import shutil

    candidates = [explicit] if explicit else []
    candidates += [
        os.path.join(os.environ.get('APPDATA', ''), 'bilibili', 'ffmpeg', 'ffmpeg.exe'),
        r'D:\ADOFAI Tools\tool-1737797609441\ffmpeg.exe',
        'ffmpeg',
    ]
    for candidate in candidates:
        if not candidate:
            continue
        if Path(str(candidate)).exists():
            return str(candidate)
        found = shutil.which(str(candidate))
        if found:
            return found
    raise RuntimeError('ffmpeg not found')


def transpose(src: str, semitones: float, out: str,
              ffmpeg: str | None = None) -> str:
    """Render a pitch-shifted copy of a sample, keeping its duration.

    Writing a ``PITCH`` token into the RPP does not work: it is not a recognised
    project token, so REAPER raises a load warning and silently drops it - eight
    items landed unpitched that way. Rendering the transposition is deterministic
    and needs no project support: ``asetrate`` moves pitch and speed together,
    ``atempo`` puts the duration back.
    """
    import shutil
    import subprocess

    binary = ffmpeg_path(ffmpeg)
    factor = 2 ** (semitones / 12.0)
    import soundfile as sf

    rate = sf.info(src).samplerate
    filter_chain = (f'asetrate={int(rate * factor)},'
                    f'atempo={1 / factor:.9f},aresample={rate}')
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([binary, '-y', '-loglevel', 'error', '-i', src,
                    '-af', filter_chain, out], check=True,
                   capture_output=True)
    return out


def _guid() -> str:
    import uuid

    return str(uuid.uuid4()).upper()


def next_iid(text: str) -> int:
    """One past the highest IID in the project: they have to be unique."""
    import re

    values = [int(match) for match in re.findall(r'IID (\d+)', text)]
    return (max(values) + 1) if values else 1


def add_item(project: str, track_index: int, path: str, position_beats: float,
             length_beats: float, bpm: float, volume: float = 1.0,
             pitch: float = 0.0, fade_in_beats: float = 0.0,
             fade_out_beats: float = 0.0, loop: bool = False,
             name: str = '', soffs: float = 0.0, dry_run: bool = False) -> bool:
    source = Path(project)
    if not Path(path).exists():
        raise FileNotFoundError(path)
    lines = source.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True)
    blocks = _track_blocks(lines)
    if not blocks or track_index >= len(blocks):
        raise IndexError(f'track {track_index} not found in {source.name}')
    start, end = blocks[track_index]

    block = item_block(
        path.replace('\\', '/'),
        position=_seconds(position_beats, bpm),
        length=_seconds(length_beats, bpm),
        volume=volume, pitch=pitch,
        fade_in=_seconds(fade_in_beats, bpm),
        fade_out=_seconds(fade_out_beats, bpm),
        loop=loop, name=name, soffs=soffs,
        iid=next_iid("".join(lines)))
    if dry_run:
        return True
    backup = source.with_suffix(source.suffix + '.bak')
    if not backup.exists():
        shutil.copy2(source, backup)
    lines[end:end] = block
    source.write_text(''.join(lines), encoding='utf-8')
    return True


def count_items(project: str, track_index: int) -> int:
    lines = Path(project).read_text(encoding='utf-8', errors='replace').splitlines()
    blocks = _track_blocks([line + '\n' for line in lines])
    if track_index >= len(blocks):
        return 0
    start, end = blocks[track_index]
    return sum(1 for line in lines[start:end + 1] if line.strip().startswith('<ITEM'))
