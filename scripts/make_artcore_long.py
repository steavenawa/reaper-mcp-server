"""Build the full-length artcore piece: 360 bars at 180 BPM (~8:00).

The 32-bar sketch in ``make_artcore.py`` is the seed; this file turns it into a
complete arrangement with an intro, two drops, a bridge, a build, a breakdown
and a long outro - plus strings, sub bass and a drum kit made from the user's
own one-shot samples (ReaSamplOmatic5000 is scriptable, so the kit is built
without touching a plugin UI).

    python scripts/make_artcore_long.py --dry-run
    python scripts/make_artcore_long.py

Musical plan (F# minor throughout, 4/4, 180 BPM):

    intro    1- 16   piano alone, then the pad creeps in
    theme A 17- 48   piano arpeggios + pad + sub
    A2      49- 80   drums enter, 16th hats
    break   81- 96   drums out, pad and high piano
    drop 1  97-144   full breakbeat, piano at 16ths
    bridge 145-168   half-time, strings take the lead
    build  169-200   drums double, riser of tension
    drop 2 201-264   the biggest section: octave piano, dense drums
    breakd 265-288   back to solo piano
    final  289-328   theme returns, everything in
    outro  329-360   thinning to a last F#m9
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

from reamind.core.midi import write_mid_file  # noqa: E402
from reamind.core.model import Note  # noqa: E402
from reamind.reaper.bridge import Bridge  # noqa: E402
from reamind.reaper.live import set_param_by_text  # noqa: E402

BPM = 180.0
BEATS_PER_BAR = 4
PPQ = 960

SAMPLES = Path(r'D:\DOCU\REAPER Media\Media')
KICK = SAMPLES / 'acoustic Kick 04.wav'
SNARE = SAMPLES / 'ALLINJUNEONE__yorushika_snare.wav'
HAT = SAMPLES / '91V_SBH_hihat_mountain.wav'
CRASH = SAMPLES / 'ALLINJUNEONE__crash_1.wav'

#: name -> (left hand, right hand) voicings, F# minor family
CHORDS: Dict[str, Tuple[Tuple[int, ...], Tuple[int, ...]]] = {
    'F#m9': ((42, 49), (57, 61, 64, 68)),
    'Dmaj7': ((38, 45), (62, 66, 69, 73)),
    'Aadd9': ((45, 52), (61, 64, 69, 71)),
    'E/G#': ((44, 51), (59, 64, 68, 71)),
    'Bm9': ((47, 54), (62, 69, 73, 74)),
    'C#m7': ((49, 56), (64, 68, 71, 73)),
    'E': ((40, 47), (56, 59, 64, 68)),
}

#: section -> (bars, chord list tiled across the section, parts on, piano figure)
SECTIONS: List[dict] = [
    dict(name='intro', bars=16, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#'],
         piano='sparse', pad=False, bass=False, drums=None, melody=0.0),
    dict(name='themeA', bars=32, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#'],
         piano='arps', pad=True, bass=True, drums=None, melody=1.0),
    dict(name='A2', bars=32, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#'],
         piano='arps', pad=True, bass=True, drums='drive', melody=1.0),
    dict(name='break', bars=16, chords=['Bm9', 'C#m7', 'Dmaj7', 'E'],
         piano='high', pad=True, bass=True, drums=None, melody=0.6),
    dict(name='drop1', bars=48, chords=['F#m9', 'Dmaj7', 'Bm9', 'C#m7'],
         piano='arps16', pad=True, bass='drive', drums='full', melody=1.0),
    dict(name='bridge', bars=24, chords=['Dmaj7', 'C#m7', 'Bm9', 'Aadd9'],
         piano='half', pad=True, bass=True, drums='half', melody=0.8),
    dict(name='build', bars=32, chords=['E', 'F#m9', 'E', 'C#m7'],
         piano='drive', pad=True, bass='drive', drums='build', melody=0.9),
    dict(name='drop2', bars=64, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#',
                                        'Bm9', 'C#m7', 'Dmaj7', 'E'],
         piano='octave', pad=True, bass='drive', drums='full', melody=1.0),
    dict(name='breakdown', bars=24, chords=['F#m9', 'Dmaj7'],
         piano='sparse', pad=True, bass=False, drums=None, melody=0.4),
    dict(name='final', bars=40, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#'],
         piano='arps', pad=True, bass=True, drums='drive', melody=1.0),
    dict(name='outro', bars=32, chords=['F#m9', 'Dmaj7', 'Aadd9', 'F#m9'],
         piano='sparse', pad=True, bass=True, drums=None, melody=0.3),
]

#: (bar offset within phrase, beat, pitch, duration) motifs, 2 bars each
MOTIF_A: List[Tuple[int, float, int, float]] = [
    (0, 0, 73, 1.5), (0, 2, 76, 1.0), (0, 3, 78, 1.0),
    (1, 0, 80, 2.0), (1, 2, 78, 2.0),
]
MOTIF_B: List[Tuple[int, float, int, float]] = [
    (0, 0, 78, 1.0), (0, 1, 76, 1.0), (0, 2, 73, 2.0),
    (1, 0, 76, 2.0), (1, 2, 73, 2.0),
]
MOTIF_C: List[Tuple[int, float, int, float]] = [
    (0, 0, 85, 1.5), (0, 2, 83, 1.0), (0, 3, 81, 1.0),
    (1, 0, 80, 2.0), (1, 2, 83, 2.0),
]
MOTIF_D: List[Tuple[int, float, int, float]] = [
    (0, 0, 88, 3.0),
    (1, 0, 85, 2.0), (1, 2, 83, 2.0),
]

#: 16-step drum patterns per section type: kick, snare, hat
DRUM_PATTERNS: Dict[str, Dict[str, Sequence[int]]] = {
    'drive': {
        'kick': [0, 8, 11],
        'snare': [4, 12],
        'hat': [2, 4, 6, 8, 10, 12, 14],
    },
    'full': {
        'kick': [0, 3, 8, 10, 14],
        'snare': [4, 12],
        'hat': [0, 2, 4, 6, 8, 10, 12, 14],
    },
    'half': {
        'kick': [0, 10],
        'snare': [8],
        'hat': [0, 4, 8, 12],
    },
    'build': {
        'kick': [0, 4, 8, 12],
        'snare': [4, 12],
        'hat': [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
    },
}


def _tile(chords: Sequence[str], bars: int) -> List[str]:
    per_chord = 2
    out: List[str] = []
    while len(out) < bars:
        for chord in chords:
            out.extend([chord] * per_chord)
            if len(out) >= bars:
                break
    return out[:bars]


def _arp(voicing: Sequence[int], steps: int, step_len: float) -> List[Tuple[int, float]]:
    extended = list(voicing) + [voicing[-1] + 12, voicing[1] + 12]
    pattern = [0, 1, 2, 3, 4, 5, 4, 3, 2, 1]
    return [(extended[pattern[i % len(pattern)]], i * step_len) for i in range(steps)]


def compose() -> Dict[str, Tuple[List[Note], List[tuple]]]:
    tracks: Dict[str, Tuple[List[Note], List[tuple]]] = {
        'Piano': ([], []), 'Strings': ([], []), 'Bass': ([], []),
        'Kick': ([], []), 'Snare': ([], []), 'Hat': ([], []),
    }

    bar_cursor = 0
    for section in SECTIONS:
        bars = section['bars']
        chord_bars = _tile(section['chords'], bars)
        for local_bar, chord_name in enumerate(chord_bars):
            bar = bar_cursor + local_bar
            start = bar * BEATS_PER_BAR
            left, right = CHORDS[chord_name]

            # -- piano
            pedal = tracks['Piano'][1]
            pedal.append((start, 0, 64, 127))
            pedal.append((start + BEATS_PER_BAR - 0.08, 0, 64, 0))
            notes = tracks['Piano'][0]
            figure = section['piano']

            if figure in ('sparse', 'half'):
                step_len = 1.0 if figure == 'sparse' else 0.5
                steps = int(BEATS_PER_BAR / step_len)
                for pitch, offset in _arp(right, steps, step_len):
                    notes.append(Note(start + offset, step_len * 0.9, pitch, 82))
                notes.append(Note(start, BEATS_PER_BAR, left[0], 70))
            elif figure == 'high':
                for pitch, offset in _arp(right, 8, 0.5):
                    notes.append(Note(start + offset, 0.42, pitch + 12, 78))
                notes.append(Note(start, BEATS_PER_BAR, left[0] + 12, 66))
            elif figure == 'octave':
                for step, (pitch, offset) in enumerate(_arp(right, 16, 0.25)):
                    velocity = 100 if step % 4 == 0 else 80
                    notes.append(Note(start + offset, 0.22, pitch, velocity))
                    if step % 4 == 0:
                        notes.append(Note(start + offset, 0.22, pitch - 12, velocity - 14))
                notes.append(Note(start, BEATS_PER_BAR, left[0], 92))
                notes.append(Note(start, BEATS_PER_BAR, left[0] + 12, 84))
            elif figure == 'drive':
                for step, (pitch, offset) in enumerate(_arp(right, 16, 0.25)):
                    notes.append(Note(start + offset, 0.22, pitch, 96 if step % 4 == 0 else 76))
                for beat in range(BEATS_PER_BAR):
                    notes.append(Note(start + beat, 0.4, left[0], 86))
            else:  # 'arps' / 'arps16'
                step_len = 0.5 if figure == 'arps' else 0.25
                steps = int(BEATS_PER_BAR / step_len)
                for step, (pitch, offset) in enumerate(_arp(right, steps, step_len)):
                    velocity = 94 if step % 4 == 0 else 74
                    notes.append(Note(start + offset, step_len * 0.9, pitch, velocity))
                for beat in (0, 2):
                    notes.append(Note(start + beat, 1.5, left[0], 84))
                    notes.append(Note(start + beat, 1.5, left[0] + 12, 72))

            # -- strings (pad): sustained chord, mid register
            if section['pad']:
                pad_notes = tracks['Strings'][0]
                for pitch in right[:3]:
                    pad_notes.append(Note(start, BEATS_PER_BAR, pitch - 12, 62))

            # -- bass: roots, with a driving octave figure on drops
            if section['bass']:
                bass = tracks['Bass'][0]
                root = left[0] - 12
                if section['bass'] == 'drive':
                    for beat in range(BEATS_PER_BAR):
                        bass.append(Note(start + beat, 0.4, root, 104))
                        bass.append(Note(start + beat + 0.5, 0.35, root + 12, 84))
                else:
                    for beat in (0, 2):
                        bass.append(Note(start + beat, 1.8, root, 100))

            # -- drums
            pattern_name = section['drums']
            if pattern_name:
                pattern = DRUM_PATTERNS[pattern_name]
                intensity = 1.0
                if pattern_name == 'build':
                    # accelerate: hats go from eighths to 16ths across the build
                    intensity = 0.5 + (local_bar / max(1, bars)) * 0.5
                for role, steps in pattern.items():
                    if role == 'hat' and pattern_name == 'build' and intensity < 0.75:
                        steps = steps[::2]
                    track_name = {'kick': 'Kick', 'snare': 'Snare', 'hat': 'Hat'}[role]
                    for step in steps:
                        velocity = 110 if step % 4 == 0 else 84
                        tracks[track_name][0].append(
                            Note(start + step * 0.25, 0.2, _drum_note(role), velocity))
                if local_bar % 8 == 0:
                    tracks['Hat'][0].append(
                        Note(start, 1.0, _drum_note('crash'), 96))

            # -- melody (piano, above the arpeggio)
            if section['melody'] > 0 and local_bar % 4 == 0:
                pool = MOTIF_A + MOTIF_B if section['name'] in ('themeA', 'A2', 'final') \
                    else MOTIF_C + MOTIF_D
                if section['name'] in ('drop1', 'drop2', 'build'):
                    pool = MOTIF_C + MOTIF_A
                for offset_bar, beat, pitch, duration in pool:
                    velocity = int(96 * section['melody'])
                    notes.append(Note(start + offset_bar * BEATS_PER_BAR + beat,
                                      duration, pitch, velocity))
        bar_cursor += bars

    for name in tracks:
        notes, cc = tracks[name]
        notes.sort(key=lambda note: (note.start, note.pitch))
        cc.sort(key=lambda event: event[0])
    return tracks


def _drum_note(role: str) -> int:
    return {'kick': 36, 'snare': 38, 'hat': 42, 'crash': 49}[role]


def build_instruments(bridge: Bridge, indexes: Dict[str, int]) -> None:
    """Every track gets an instrument, built from parameters rather than presets.

    ReaSynth is used for strings and bass because it needs no preset browser and
    every parameter is reachable: a slow-attack saw/triangle stack with detune
    reads as a string ensemble once reverb is on it, and a triangle+sine stack
    makes a usable sub.
    """
    def put(track: int, fx: int, name: str, value: float, label: str = '') -> None:
        result = set_param_by_text(bridge, track, fx, name, value)
        shown = result.get('value')
        print(f'    {label or name:<20} -> {shown}')

    # -- strings
    strings = indexes['Strings']
    bridge.call('fx_add', track=strings, name='ReaSynth (Cockos)')
    put(strings, 0, 'Attack', 220, 'strings attack ms')
    put(strings, 0, 'Release', 900, 'strings release ms')
    put(strings, 0, 'Saw mix', 0.55, 'strings saw')
    put(strings, 0, 'Triangle mix', 0.45, 'strings tri')
    put(strings, 0, 'Global detune', 12, 'strings detune')
    bridge.call('fx_add', track=strings, name='OTT')
    put(strings, 1, 'Depth', 30, 'strings OTT depth')
    bridge.call('fx_add', track=strings, name='ValhallaSupermassive')
    put(strings, 2, 'Mix', 45, 'strings reverb mix')
    put(strings, 2, 'LowCut', 200, 'strings reverb low cut')

    # -- bass
    bass = indexes['Bass']
    bridge.call('fx_add', track=bass, name='ReaSynth (Cockos)')
    put(bass, 0, 'Attack', 3, 'bass attack ms')
    put(bass, 0, 'Release', 180, 'bass release ms')
    put(bass, 0, 'Triangle mix', 1.0, 'bass triangle')
    put(bass, 0, 'Extra sine mix', 0.4, 'bass sine')
    bridge.call('fx_add', track=bass, name='ReaLimit (Cockos)')


def build_drums(bridge: Bridge, indexes: Dict[str, int]) -> None:
    """One RS5K per drum, each limited to the note it should answer.

    The note range is what turns three samplers into a kit: without it every
    instance plays every note, which is how the first attempt produced hats on
    the kick track and silence on the snare track.
    """
    plan = [('Kick', 36, KICK), ('Snare', 38, SNARE), ('Hat', 42, HAT)]
    for name, note, path in plan:
        track = indexes[name]
        bridge.call('fx_add', track=track, name='ReaSamplOmatic5000 (Cockos)')
        result = bridge.call('sampler_load', track=track, fx=0,
                             path=str(path).replace('\\', '/'))
        bridge.call('fx_set_param', track=track, fx=0,
                    param='Note range start', value=note / 127.0)
        bridge.call('fx_set_param', track=track, fx=0,
                    param='Note range end', value=note / 127.0)
        print(f'    {name:<6} note {note} <- {path.name} '
              f'{"ok" if result.get("flat", {}).get("ok") == "1" else "FAILED"}')

    # Crash shares the hat track, mapped to its own note.
    hat_index = indexes['Hat']
    bridge.call('fx_add', track=hat_index, name='ReaSamplOmatic5000 (Cockos)')
    result = bridge.call('sampler_load', track=hat_index, fx=1,
                         path=str(CRASH).replace('\\', '/'))
    for edge in ('start', 'end'):
        bridge.call('fx_set_param', track=hat_index, fx=1,
                    param=f'Note range {edge}', value=49 / 127.0)
    print(f'    crash  note 49 <- {CRASH.name} '
          f'{"ok" if result.get("flat", {}).get("ok") == "1" else "FAILED"}')


def build_mix(bridge: Bridge, indexes: Dict[str, int]) -> None:
    """Balance by measured level, then let a master limiter catch the rest."""
    from reamind.analysis.audio import analyse_file, gain_for_rms

    # Target RMS per part, in dBFS. Measured on the samples themselves, so the
    # kit balances before any compression is doing the work.
    targets = {
        'Piano': -20.0,
        'Strings': -27.0,
        'Bass': -22.0,
        'Kick': -18.0,
        'Snare': -20.0,
        'Hat': -28.0,
    }
    sources = {'Kick': KICK, 'Snare': SNARE, 'Hat': HAT}
    for name, target in targets.items():
        if name not in indexes:
            continue
        if name in sources:
            facts = analyse_file(str(sources[name]))
            gain = gain_for_rms(facts, target)
            print(f'    {name:<7} sample rms {facts.rms_db:6.1f} dB '
                  f'-> target {target:6.1f} => gain {gain:5.2f}')
        else:
            gain = 10 ** ((target + 18.0) / 20.0)
            print(f'    {name:<7} nominal gain {gain:5.2f}')
        bridge.call('set_track', track=indexes[name], volume=round(gain, 4))

    # Pan: widen the kit a little, keep the low end centred.
    for name, pan in (('Hat', 0.22), ('Strings', -0.15)):
        if name in indexes:
            bridge.call('set_track', track=indexes[name], pan=pan)

    # Master limiter, set by displayed value.
    existing = [(row['name'], int(row['index']))
                for row in bridge.call('master_fx_list')['rows']]
    limiter = None
    for name, index in existing:
        if 'ReaLimit' in name:
            limiter = index
    if limiter is None:
        bridge.call('master_fx_add', name='ReaLimit (Cockos)')
        limiter = 0
    for name, value in (('Threshold', -1.0), ('Ceiling', -0.3)):
        low, high = 0.0, 1.0
        for _ in range(14):
            middle = (low + high) / 2
            result = bridge.call('master_fx_set_param', fx=limiter,
                                 param=name, value=middle)
            try:
                current = float(result['flat']['value'])
            except (KeyError, ValueError):
                break
            if abs(current - value) <= 0.02:
                break
            if current < value:
                low = middle
            else:
                high = middle
    print(f'    master limiter fx {limiter}: -1.0 dB / -0.3 dB ceiling')


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--save-project',
                        default='D:/DOCU/REAPER Media/ReaMind_Artcore_Piano_180.rpp')
    args = parser.parse_args()

    tracks = compose()
    total = sum(len(notes) for notes, _ in tracks.values())
    bars = SECTIONS[-1]['bars'] + sum(section['bars'] for section in SECTIONS[:-1])
    seconds = bars * BEATS_PER_BAR * 60.0 / BPM
    print(f'{bars} bars, {seconds / 60:.2f} min at {BPM:g} BPM, {total} notes')
    for name, (notes, _) in tracks.items():
        print(f'  {name:<8} {len(notes):>5} notes')
    if args.dry_run:
        return 0

    bridge = Bridge(timeout=15.0)
    if not bridge.status.alive:
        print('REAPER bridge is not running')
        return 1
    print('tempo:', bridge.call('set_tempo', bpm=BPM, num=4, den=4).get('flat'))

    existing = {row.get('name', ''): int(row.get('index', 0))
                for row in bridge.call('tracks')['rows']}
    for name in tracks:
        if name not in existing:
            bridge.call('add_track', name=name)
            existing = {row.get('name', ''): int(row.get('index', 0))
                        for row in bridge.call('tracks')['rows']}
    print('tracks:', existing)

    print('instruments:')
    build_instruments(bridge, existing)

    print('piano chain:')
    from make_artcore import tune_chain

    bridge.call('fx_add', track=existing['Piano'], name='Kontakt 8 (Native Instruments)')
    for plugin in ('OTT', 'kHs Transient Shaper', 'ReaEQ',
                   'ValhallaSupermassive', 'ReaLimit'):
        bridge.call('fx_add', track=existing['Piano'], name=plugin)
    tune_chain(bridge, existing['Piano'])

    cache = ROOT / '.cache'
    cache.mkdir(parents=True, exist_ok=True)
    ops: List[dict] = []
    for name, (notes, cc) in tracks.items():
        if not notes:
            continue
        path = cache / f'long_{name.lower()}.mid'
        write_mid_file(notes, str(path), ppq=PPQ, control_changes=cc)
        length = max(note.end for note in notes)
        index = existing[name]
        # Clear then write: re-running the script must not stack copies of the
        # part on top of each other.
        ops.append({'op': 'clear_items', 'params': {'track': index}})
        ops.append({'op': 'write_midi', 'params': {
            'track': index, 'path': str(path).replace('\\', '/'),
            'position': 0, 'length': length, 'name': name}})
    result = bridge.send(ops, timeout=120.0)
    print('pushed:', result.get('ok'), f'in {result.get("latency_ms", 0):.0f} ms')
    if not result.get('ok'):
        print(result.get('error'))

    print('drums:')
    build_drums(bridge, existing)

    print('mix:')
    build_mix(bridge, existing)

    annotate(bridge, existing, bars)

    if args.save_project:
        bridge.call('save_project', path=args.save_project, timeout=60.0)
        print('saved', args.save_project)
    return 0


REGION_COLORS = {
    'intro': 0x204060, 'themeA': 0x206040, 'A2': 0x206040, 'break': 0x402060,
    'drop1': 0x602020, 'bridge': 0x203060, 'build': 0x604020, 'drop2': 0x802020,
    'breakdown': 0x402060, 'final': 0x206040, 'outro': 0x204060,
}


def annotate(bridge: Bridge, track_indexes: Dict[str, int], total_bars: int) -> None:
    """Regions per section, markers at the landmarks, notes on the project."""
    cursor = 0
    regions = []
    for section in SECTIONS:
        start_beat = cursor * BEATS_PER_BAR
        end_beat = (cursor + section['bars']) * BEATS_PER_BAR
        regions.append((section['name'], start_beat, end_beat, section))
        cursor += section['bars']
    assert cursor == total_bars

    for name, start_beat, end_beat, section in regions:
        bridge.call('add_marker', is_region=True, name=f'{name} {section["bars"]}b',
                    beat=start_beat, end_beat=end_beat,
                    color=REGION_COLORS.get(name, 0x303030))

    landmarks = [('drop 1', 96), ('drop 2', 200), ('breakdown', 264), ('end', 360)]
    for label, bar in landmarks:
        bridge.call('add_marker', name=label, beat=bar * BEATS_PER_BAR,
                    color=0x908040)

    notes = _project_notes(total_bars)
    bridge.call('set_notes', notes=notes)

    # Colour the groups so the arrangement reads at a glance.
    colours = {'Piano': 0x2E6B8A, 'Strings': 0x4B7A3A, 'Bass': 0x7A5A2E,
               'Kick': 0x8A3A3A, 'Snare': 0x8A5A3A, 'Hat': 0x6A6A8A}
    for name, colour in colours.items():
        if name in track_indexes:
            bridge.call('set_track', track=track_indexes[name], color=colour)

    print(f'  {len(regions)} regions, {len(landmarks)} markers, project notes')


def _project_notes(total_bars: int) -> str:
    lines = [
        'ReaMind — Artcore piano base',
        f'{BPM:g} BPM / 4-4 / F# minor / {total_bars} bars / '
        f'{total_bars * 4 * 60 / BPM:.1f}s',
        '',
        'Sections (also marked as regions):',
    ]
    cursor = 0
    for section in SECTIONS:
        lines.append(f"  {cursor + 1:>3}-{cursor + section['bars']:<3} "
                     f"{section['name']:<10} {', '.join(section['chords'])}")
        cursor += section['bars']
    lines += [
        '',
        'Parts: Piano (Kontakt 8 — The Gentleman), Strings (Vital/any pad),',
        'Sub bass, and a drum kit built from one-shots via ReaSamplOmatic5000:',
        '  kick  acoustic Kick 04.wav',
        '  snare ALLINJUNEONE__yorushika_snare.wav',
        '  hat   91V_SBH_hihat_mountain.wav',
        '  crash ALLINJUNEONE__crash_1.wav',
        '',
        'Chain on the piano: OTT -> kHs Transient Shaper -> ReaEQ -> '
        'ValhallaSupermassive -> ReaLimit.',
        '',
        'Made with ReaMind. Everything here can be re-derived with:',
        '  python scripts/make_artcore_long.py',
    ]
    return '\n'.join(lines)


if __name__ == '__main__':
    raise SystemExit(main())
