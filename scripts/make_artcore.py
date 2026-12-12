"""Build an artcore piano sketch: 180 BPM, F# minor, and set up its FX chain.

This is a *hand-written* composition, not something the analyser generated - a
demo that the toolchain can place a real part into REAPER with a real instrument
chain around it. The analysis tools can then read it back.

    python scripts/make_artcore.py            # build and push into REAPER
    python scripts/make_artcore.py --dry-run  # print the note plan only

Musical choices, so they are not a mystery later:
- 180 BPM in 4/4 with 16th-note broken chords - ~12 notes/second, which is the
  "fast but still legato" zone artcore lives in.
- F# minor throughout; the B section touches Bm9/C#m7 for lift without a key
  change, and the outro collapses to a single F#m9.
- The right hand does the running; the left hand anchors roots and fifths.
  Melody sits on top and moves mostly by step, leaping only into the B section.
- CC64 is written with the notes: The Gentleman is a sampled piano and sounds
  wrong without pedal, so the pedal is part of the part.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.core.midi import write_mid_file  # noqa: E402
from reamind.core.model import Note  # noqa: E402
from reamind.reaper.bridge import Bridge, BridgeError  # noqa: E402

BPM = 180.0
BEATS_PER_BAR = 4

#: name -> (left hand voicing, right hand voicing)
CHORDS: Dict[str, Tuple[Tuple[int, ...], Tuple[int, ...]]] = {
    'F#m9': ((42, 49), (57, 61, 64, 68)),          # F#2 C#3 | A3 C#4 E4 G#4
    'Dmaj7': ((38, 45), (62, 66, 69, 73)),         # D2  A2  | D4 F#4 A4 C#5
    'Aadd9': ((45, 52), (61, 64, 69, 71)),         # A2  E3  | C#4 E4 A4 B4
    'E/G#': ((44, 51), (59, 64, 68, 71)),          # G#2 B2  | B3 E4 G#4 B4
    'Bm9': ((47, 54), (62, 69, 73, 74)),           # B2  F#3 | D4 A4 C#5 D5
    'C#m7': ((49, 56), (64, 68, 71, 73)),          # C#3 G#3 | E4 G#4 B4 C#5
    'E': ((40, 47), (56, 59, 64, 68)),             # E2  B2  | G#3 B3 E4 G#4
}

#: bar-by-bar harmony for the 32-bar sketch.
PROGRESSION: List[Optional[str]] = (
    ['F#m9'] * 2 + ['Dmaj7'] * 2 +                 # intro        bars 1-4
    ['F#m9'] * 2 + ['Dmaj7'] * 2 +                 # A            bars 5-12
    ['Aadd9'] * 2 + ['E/G#'] * 2 +
    ['Bm9'] * 2 + ['C#m7'] * 2 +                   # B            bars 13-20
    ['Dmaj7'] * 2 + ['E'] * 2 +
    ['F#m9'] * 2 + ['Dmaj7'] * 2 +                 # A'           bars 21-28
    ['Aadd9'] * 2 + ['E/G#'] * 2 +
    ['F#m9'] * 4                                   # outro        bars 29-32
)

#: (bar, beat, pitch, duration) - the top voice.
MELODY: List[Tuple[int, float, int, float]] = [
    # A (bars 5-12): mostly stepwise, sits above the arpeggio
    (5, 0, 73, 2.0), (5, 2, 76, 1.0), (5, 3, 78, 1.0),
    (6, 0, 80, 2.0), (6, 2, 78, 2.0),
    (7, 0, 78, 1.5), (7, 2, 73, 0.5), (7, 3, 73, 1.0),
    (8, 0, 76, 3.0),
    (9, 0, 73, 2.0), (9, 2, 76, 1.0), (9, 3, 78, 1.0),
    (10, 0, 80, 2.0), (10, 2, 81, 2.0),
    (11, 0, 80, 1.0), (11, 1, 78, 1.0), (11, 2, 76, 2.0),
    (12, 0, 73, 2.0), (12, 2, 68, 2.0),
    # B (bars 13-20): lifts a fifth and opens up
    (13, 0, 85, 1.5), (13, 2, 83, 1.0), (13, 3, 81, 1.0),
    (14, 0, 78, 2.0), (14, 2, 81, 2.0),
    (15, 0, 80, 1.5), (15, 2, 83, 1.0), (15, 3, 85, 1.0),
    (16, 0, 88, 3.0),
    (17, 0, 85, 2.0), (17, 2, 83, 1.0), (17, 3, 81, 1.0),
    (18, 0, 80, 2.0), (18, 2, 76, 2.0),
    (19, 0, 78, 2.0), (19, 2, 80, 2.0),
    (20, 0, 83, 4.0),
    # A' (bars 21-28): the same shape, an octave of confidence added
    (21, 0, 85, 2.0), (21, 2, 83, 1.0), (21, 3, 81, 1.0),
    (22, 0, 78, 2.0), (22, 2, 81, 2.0),
    (23, 0, 80, 1.0), (23, 1, 81, 1.0), (23, 2, 83, 2.0),
    (24, 0, 85, 3.0),
    (25, 0, 81, 2.0), (25, 2, 85, 2.0),
    (26, 0, 83, 2.0), (26, 2, 81, 2.0),
    (27, 0, 78, 2.0), (27, 2, 80, 2.0),
    (28, 0, 83, 4.0),
    # outro: one last breath on the tonic
    (29, 0, 80, 3.0), (30, 0, 78, 3.0),
]


def _arp_pattern(voicing: Sequence[int], steps: int) -> List[int]:
    """Up-and-down 16th figure over a voicing, with the top doubled.

    Doubling the top note an octave up is what makes a piano arpeggio read as
    "running" instead of "chugging" at this tempo.
    """
    extended = list(voicing) + [voicing[-1] + 12, voicing[1] + 12]
    pattern = [0, 1, 2, 3, 4, 5, 4, 3, 2, 1]
    return [extended[pattern[step % len(pattern)]] for step in range(steps)]


def compose() -> Tuple[List[Note], List[Tuple[float, int, int, int]]]:
    notes: List[Note] = []
    pedal: List[Tuple[float, int, int, int]] = []

    for bar_index, chord_name in enumerate(PROGRESSION):
        if chord_name is None:
            continue
        left, right = CHORDS[chord_name]
        bar_start = bar_index * BEATS_PER_BAR
        section = 'intro' if bar_index < 4 else (
            'b' if 12 <= bar_index < 20 else ('outro' if bar_index >= 28 else 'a'))

        # -- pedal: down at the chord, up just before the next one
        pedal.append((bar_start, 0, 64, 127))
        pedal.append((bar_start + BEATS_PER_BAR - 0.08, 0, 64, 0))

        # -- left hand
        if section == 'intro':
            for octave in (0, 12):
                notes.append(Note(bar_start, BEATS_PER_BAR, left[0] + octave, 72))
        elif section == 'b':
            for beat in range(BEATS_PER_BAR):
                accent = 96 if beat % 2 == 0 else 74
                notes.append(Note(bar_start + beat, 0.45, left[0], accent))
                notes.append(Note(bar_start + beat, 0.45, left[0] + 12, accent - 10))
        elif section == 'outro':
            notes.append(Note(bar_start, BEATS_PER_BAR, left[0], 70))
            notes.append(Note(bar_start, BEATS_PER_BAR, left[0] + 12, 60))
        else:
            for beat in (0, 2):
                notes.append(Note(bar_start + beat, 1.6, left[0], 88))
                notes.append(Note(bar_start + beat, 1.6, left[0] + 12, 78))

        # -- right hand: 16th running figure, thinner in intro/outro
        if section == 'intro':
            steps = 4
            step_len = 1.0
        elif section == 'outro':
            steps = 8
            step_len = 0.5
        else:
            steps = 16
            step_len = 0.25

        contour = _arp_pattern(right, steps)
        for step, pitch in enumerate(contour):
            start = bar_start + step * step_len
            position = step % 4
            base = {0: 96, 1: 76, 2: 84, 3: 76}[position]
            if section == 'b':
                base += (bar_index - 12) * 2        # builds across the section
            if section == 'outro':
                base -= 12
            notes.append(Note(start, max(0.18, step_len * 0.92), pitch,
                              max(30, min(120, base))))

    # -- melody
    for bar, beat, pitch, duration in MELODY:
        start = (bar - 1) * BEATS_PER_BAR + beat
        velocity = 104 if pitch >= 80 else 96
        notes.append(Note(start, duration, pitch, velocity))

    notes.sort(key=lambda note: (note.start, note.pitch))
    pedal.sort(key=lambda event: event[0])
    return notes, pedal


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--out', default='F:/reamcp/reamind/.cache/artcore.mid')
    parser.add_argument('--save-project',
                        default='D:/DOCU/REAPER Media/ReaMind_Artcore_Piano_180.rpp')
    args = parser.parse_args()

    notes, pedal = compose()
    bars = max(note.end for note in notes) / BEATS_PER_BAR
    print(f'{len(notes)} notes, {len(pedal)} pedal events, {bars:.1f} bars, '
          f'{bars * BEATS_PER_BAR * 60 / BPM:.1f} s at {BPM:g} BPM')
    if args.dry_run:
        for note in notes[:20]:
            print(f'  {note.start:8.2f} {note.pitch:3d} {note.velocity:3d} '
                  f'{note.duration:.2f}')
        return 0

    write_mid_file(notes, args.out, control_changes=pedal)
    print('wrote', args.out)

    bridge = Bridge(timeout=8.0)
    if not bridge.status.alive:
        print('REAPER bridge is not running')
        return 1

    # Tempo first: everything else is placed in beats.
    bridge.call('set_tempo', bpm=BPM, num=4, den=4)
    tracks = [row.get('name', '') for row in bridge.tracks()]
    if 'Piano' not in tracks:
        bridge.call('add_track', name='Piano')
        tracks = [row.get('name', '') for row in bridge.tracks()]
    track_index = tracks.index('Piano')

    bridge.call('write_midi', track=track_index, path=args.out,
                position=0, length=bars * BEATS_PER_BAR, name='artcore piano')

    # FX chain, in the order a modern piano gets glued together.
    chain = ['Kontakt 8 (Native Instruments)', 'OTT', 'kHs Transient Shaper',
             'ReaEQ', 'ValhallaSupermassive', 'ReaLimit']
    existing = {row.get('name', '') for row in bridge.call('fx_list',
                                                           track=track_index)['rows']}
    for plugin in chain:
        if any(plugin.lower() in name.lower() for name in existing):
            continue
        result = bridge.call('fx_add', track=track_index, name=plugin)
        print(f'  + {plugin}: {"ok" if result["ok"] else result.get("error")}')

    tune_chain(bridge, track_index)

    if args.save_project:
        bridge.call('save_project', path=args.save_project)
        print('saved', args.save_project)
    return 0


def tune_chain(bridge: Bridge, track: int) -> None:
    """Shape the chain by musical intent rather than by raw parameter numbers.

    Settings are given the way a producer would say them out loud, then resolved
    against the plugin's own formatting via ``set_param_by_text``.
    """
    from reamind.reaper.live import set_param_by_text

    rows = bridge.call('fx_list', track=track)['rows']
    index_of = {}
    for row in rows:
        index_of[row.get('name', '')] = int(row.get('index', 0))

    def find(needle: str) -> Optional[int]:
        for name, index in index_of.items():
            if needle.lower() in name.lower():
                return index
        return None

    def put(fx: Optional[int], name: str, value: float, label: str = '') -> None:
        if fx is None:
            return
        result = set_param_by_text(bridge, track, fx, name, value)
        shown = result.get('value')
        print(f'    {label or name:<22} -> {shown}'
              f'{"" if result.get("ok") else "  " + str(result.get("error"))}')

    # OTT: glue and sustain, not squash.
    ott = find('OTT')
    put(ott, 'Depth', 55, 'OTT depth')
    put(ott, 'In Gain', -0.5, 'OTT in gain')

    # EQ: take out the room, add air.
    eq = find('ReaEQ')
    put(eq, 'Freq-Low Shelf', 90, 'EQ low shelf freq')
    put(eq, 'Gain-Low Shelf', -2.0, 'EQ low shelf')
    put(eq, 'Freq-Band 2', 320, 'EQ box freq')
    put(eq, 'Gain-Band 2', -1.5, 'EQ box cut')
    put(eq, 'Freq-Band 3', 2500, 'EQ presence freq')
    put(eq, 'Gain-Band 3', 1.0, 'EQ presence')
    put(eq, 'Freq-High Shelf 4', 9000, 'EQ air freq')
    put(eq, 'Gain-High Shelf 4', 1.5, 'EQ air')
    put(eq, 'Freq-High Pass 5', 30, 'EQ high pass')

    # Space: a big room, deliberately wet for the genre.
    reverb = find('Supermassive')
    put(reverb, 'Mix', 35, 'reverb mix')
    put(reverb, 'Feedback', 58, 'reverb feedback')
    put(reverb, 'Density', 65, 'reverb density')
    put(reverb, 'LowCut', 150, 'reverb low cut')
    put(reverb, 'HighCut', 11000, 'reverb high cut')

    # Ceiling: catch the peaks the arpeggios generate.
    limiter = find('ReaLimit')
    put(limiter, 'Threshold', -1.0, 'limiter threshold')
    put(limiter, 'Ceiling', -0.3, 'limiter ceiling')


if __name__ == '__main__':
    raise SystemExit(main())
