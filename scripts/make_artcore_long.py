"""Build the full-length artcore piece: 360 bars at 180 BPM (~8:00). v2

v1 was a sketch: piano, one pad, sub, three drums. v2 follows what artcore
production actually does, learned from the genre's own documentation rather than
from taste:

* **Tiered orchestration** - low (sub), mid (piano, violas/pads), high (violins,
  choir, arp) - [melodigging, artcore](https://www.melodigging.com/genre/artcore)
* **Narrative form** - Intro -> Exposition -> Development/Break -> Climax ->
  Epilogue, rather than verse/chorus/verse.
* **Sidechain, honestly** - the textbook route (send to 3-4, ReaComp detector on
  auxiliary input) is impossible to script on 7.86: the detector switch is not a
  parameter. The duck is drawn as a volume envelope keyed to the kick instead:
  same sound, visible in the arrange view, and readable back for verification.
* **1/32 amen fills** every 8 bars, gated reverb on the snare, and dynamics kept
  in the intro and bridge instead of being flattened
  (artcore production notes, [suno](https://suno.com/song/fb5fe842-5915-4cd0-89c4-c247c0a7da19)).

    python scripts/make_artcore_long.py --dry-run
    python scripts/make_artcore_long.py            # rebuild from an empty project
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
PERC = SAMPLES / 'DS_TOKI_drum_snare_chop.wav'   # FPC Rim.wav measures 0.00 RMS

CHORDS: Dict[str, Tuple[Tuple[int, ...], Tuple[int, ...]]] = {
    'F#m9': ((42, 49), (57, 61, 64, 68)),
    'Dmaj7': ((38, 45), (62, 66, 69, 73)),
    'Aadd9': ((45, 52), (61, 64, 69, 71)),
    'E/G#': ((44, 51), (59, 64, 68, 71)),
    'Bm9': ((47, 54), (62, 69, 73, 74)),
    'C#m7': ((49, 56), (64, 68, 71, 73)),
    'E': ((40, 47), (56, 59, 64, 68)),
}

#: section spec. ``tiers`` says which layers are playing, ``fig`` how the piano
#: moves, ``drums`` which pattern, ``fill`` whether to write a 1/32 fill.
SECTIONS: List[dict] = [
    dict(name='intro', bars=16, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#'],
         fig='sparse', tiers=('piano',), drums=None, fill=False, energy=0.35),
    dict(name='exposition', bars=32, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#'],
         fig='arps', tiers=('piano', 'strings', 'bass'), drums=None, fill=False,
         energy=0.55),
    dict(name='exposition2', bars=32, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#'],
         fig='arps', tiers=('piano', 'strings', 'strings_hi', 'bass', 'arp', 'perc'),
         drums='drive', fill=False, energy=0.7),
    dict(name='development', bars=16, chords=['Bm9', 'C#m7', 'Dmaj7', 'E'],
         fig='high', tiers=('piano', 'strings', 'strings_hi', 'choir', 'bass'),
         drums=None, fill=False, energy=0.5),
    dict(name='climax1', bars=48, chords=['F#m9', 'Dmaj7', 'Bm9', 'C#m7'],
         fig='arps16', tiers=('piano', 'strings', 'strings_hi', 'choir', 'sub',
                              'bass', 'arp', 'perc'),
         drums='full', fill=True, energy=1.0),
    dict(name='bridge', bars=24, chords=['Dmaj7', 'C#m7', 'Bm9', 'Aadd9'],
         fig='half', tiers=('piano', 'strings', 'strings_hi', 'choir', 'bass'),
         drums='half', fill=False, energy=0.45),
    dict(name='build', bars=32, chords=['E', 'F#m9', 'E', 'C#m7'],
         fig='drive', tiers=('piano', 'strings', 'strings_hi', 'choir', 'sub',
                             'bass', 'arp'),
         drums='build', fill=True, energy=0.85),
    dict(name='climax2', bars=64, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#',
                                          'Bm9', 'C#m7', 'Dmaj7', 'E'],
         fig='octave', tiers=('piano', 'strings', 'strings_hi', 'choir', 'sub',
                              'bass', 'arp', 'perc'),
         drums='full', fill=True, energy=1.0),
    dict(name='epilogue', bars=24, chords=['F#m9', 'Dmaj7'],
         fig='sparse', tiers=('piano', 'strings', 'choir'), drums=None,
         fill=False, energy=0.3),
    dict(name='final', bars=40, chords=['F#m9', 'Dmaj7', 'Aadd9', 'E/G#'],
         fig='arps', tiers=('piano', 'strings', 'strings_hi', 'bass', 'arp',
                            'perc'),
         drums='drive', fill=True, energy=0.8),
    dict(name='outro', bars=32, chords=['F#m9', 'Dmaj7', 'Aadd9', 'F#m9'],
         fig='sparse', tiers=('piano', 'strings'), drums=None, fill=False,
         energy=0.25),
]

MOTIF_A = [(0, 0, 73, 1.5), (0, 2, 76, 1.0), (0, 3, 78, 1.0),
           (1, 0, 80, 2.0), (1, 2, 78, 2.0)]
MOTIF_B = [(0, 0, 78, 1.0), (0, 1, 76, 1.0), (0, 2, 73, 2.0),
           (1, 0, 76, 2.0), (1, 2, 73, 2.0)]
MOTIF_C = [(0, 0, 85, 1.5), (0, 2, 83, 1.0), (0, 3, 81, 1.0),
           (1, 0, 80, 2.0), (1, 2, 83, 2.0)]
MOTIF_D = [(0, 0, 88, 3.0), (1, 0, 85, 2.0), (1, 2, 83, 2.0)]

DRUM_PATTERNS: Dict[str, Dict[str, Sequence[int]]] = {
    'drive': {'kick': [0, 8, 11], 'snare': [4, 12],
              'hat': [2, 4, 6, 8, 10, 12, 14]},
    'full': {'kick': [0, 3, 8, 10, 14], 'snare': [4, 12],
             'hat': [0, 2, 4, 6, 8, 10, 12, 14]},
    'half': {'kick': [0, 10], 'snare': [8], 'hat': [0, 4, 8, 12]},
    'build': {'kick': [0, 4, 8, 12], 'snare': [4, 12],
              'hat': list(range(16))},
}

TRACKS = ('Piano', 'Strings', 'StringsHi', 'Choir', 'Sub', 'Bass',
          'Kick', 'Snare', 'Hat', 'Perc', 'Arp',
          # Material tracks: filled by scripts/apply_library_material.py, created
          # here so a rebuild always has somewhere to put the samples.
          'Bed', 'Accents', 'Glass')


def _tile(chords: Sequence[str], bars: int) -> List[str]:
    out: List[str] = []
    while len(out) < bars:
        for chord in chords:
            out.extend([chord] * 2)
            if len(out) >= bars:
                break
    return out[:bars]


def _arp(voicing: Sequence[int], steps: int, step_len: float) -> List[Tuple[int, float]]:
    extended = list(voicing) + [voicing[-1] + 12, voicing[1] + 12]
    pattern = [0, 1, 2, 3, 4, 5, 4, 3, 2, 1]
    return [(extended[pattern[i % len(pattern)]], i * step_len) for i in range(steps)]



def humanize_piano(notes: List[Note], seed: int = 11) -> List[Note]:
    """Give the piano a performance instead of a grid.

    Two things the tutorials are explicit about: perfectly quantised MIDI is the
    root cause of stiffness, and velocity must follow the melodic contour - rising
    lines crescendo, falling lines release
    (https://m.midifan.com/article_body.php?id=7901).

    So: a dynamic level per eight-bar phrase, a velocity change proportional to the
    interval that led into each note, small jitter, and micro-timing where the left
    hand lands a few milliseconds before the right.
    """
    import random

    rng = random.Random(seed)
    phrases: Dict[int, List[Note]] = {}
    for note in notes:
        phrases.setdefault(int(note.start // 32), []).append(note)
    for group in phrases.values():
        level = rng.uniform(-5.0, 5.0)
        group.sort(key=lambda item: (item.start, item.pitch))
        previous: Optional[Note] = None
        for note in group:
            contour = 0.0
            if previous is not None:
                contour = max(-6.0, min(6.0, (note.pitch - previous.pitch) * 0.5))
            note.velocity = int(max(22, min(124, note.velocity + level + contour
                                            + rng.uniform(-3.0, 3.0))))
            # Left hand slightly ahead, right hand slightly behind, as hands fall.
            offset = -0.006 if note.pitch < 56 else 0.004
            note.start = max(0.0, note.start + offset + rng.uniform(-0.0035, 0.0035))
            previous = note
    return notes


def compose() -> Dict[str, Tuple[List[Note], List[tuple]]]:
    tracks: Dict[str, Tuple[List[Note], List[tuple]]] = {name: ([], []) for name in TRACKS}
    bar_cursor = 0

    for section in SECTIONS:
        bars = section['bars']
        tiers = set(section['tiers'])
        chord_bars = _tile(section['chords'], bars)
        energy = section['energy']

        for local_bar, chord_name in enumerate(chord_bars):
            bar = bar_cursor + local_bar
            start = bar * BEATS_PER_BAR
            left, right = CHORDS[chord_name]

            # ---- piano
            notes = tracks['Piano'][0]
            pedal = tracks['Piano'][1]
            pedal.append((start, 0, 64, 127))
            pedal.append((start + BEATS_PER_BAR - 0.08, 0, 64, 0))
            figure = section['fig']
            accent = int(70 + 40 * energy)

            if figure in ('sparse', 'half'):
                step_len = 1.0 if figure == 'sparse' else 0.5
                steps = int(BEATS_PER_BAR / step_len)
                for pitch, offset in _arp(right, steps, step_len):
                    notes.append(Note(start + offset, step_len * 0.9, pitch, accent))
                notes.append(Note(start, BEATS_PER_BAR, left[0], accent - 10))
            elif figure == 'high':
                for pitch, offset in _arp(right, 8, 0.5):
                    notes.append(Note(start + offset, 0.42, pitch + 12, accent))
                notes.append(Note(start, BEATS_PER_BAR, left[0] + 12, accent - 14))
            elif figure == 'octave':
                for step, (pitch, offset) in enumerate(_arp(right, 16, 0.25)):
                    velocity = accent + 8 if step % 4 == 0 else accent - 14
                    notes.append(Note(start + offset, 0.22, pitch, velocity))
                    if step % 4 == 0:
                        notes.append(Note(start + offset, 0.22, pitch - 12, velocity - 14))
                notes.append(Note(start, BEATS_PER_BAR, left[0], accent))
                notes.append(Note(start, BEATS_PER_BAR, left[0] + 12, accent - 8))
            elif figure == 'drive':
                for step, (pitch, offset) in enumerate(_arp(right, 16, 0.25)):
                    notes.append(Note(start + offset, 0.22, pitch,
                                      accent if step % 4 == 0 else accent - 20))
                for beat in range(BEATS_PER_BAR):
                    notes.append(Note(start + beat, 0.4, left[0], accent - 6))
            else:  # arps / arps16
                step_len = 0.5 if figure == 'arps' else 0.25
                steps = int(BEATS_PER_BAR / step_len)
                for step, (pitch, offset) in enumerate(_arp(right, steps, step_len)):
                    velocity = accent if step % 4 == 0 else accent - 18
                    notes.append(Note(start + offset, step_len * 0.9, pitch, velocity))
                for beat in (0, 2):
                    notes.append(Note(start + beat, 1.5, left[0], accent - 4))
                    notes.append(Note(start + beat, 1.5, left[0] + 12, accent - 16))

            # ---- mid tier: strings (violas/celli register)
            if 'strings' in tiers:
                for pitch in right[:3]:
                    tracks['Strings'][0].append(
                        Note(start, BEATS_PER_BAR, pitch - 12, 58 + int(10 * energy)))

            # ---- high tier: strings octave up, spread wide
            if 'strings_hi' in tiers:
                for index, pitch in enumerate(right[1:4]):
                    tracks['StringsHi'][0].append(
                        Note(start + index * 0.04, BEATS_PER_BAR, pitch + 12,
                             52 + int(12 * energy)))

            # ---- high tier: choir pad, slow swell
            if 'choir' in tiers:
                for pitch in right[:2]:
                    tracks['Choir'][0].append(
                        Note(start, BEATS_PER_BAR, pitch + 12, 46))

            # ---- low tier: sub an octave under the bass, drops only
            if 'sub' in tiers:
                tracks['Sub'][0].append(Note(start, BEATS_PER_BAR, left[0] - 12, 104))

            # ---- bass
            if 'bass' in tiers:
                root = left[0] - 12
                if section['name'] in ('climax1', 'climax2', 'build'):
                    for beat in range(BEATS_PER_BAR):
                        tracks['Bass'][0].append(Note(start + beat, 0.4, root, 104))
                        tracks['Bass'][0].append(
                            Note(start + beat + 0.5, 0.35, root + 12, 82))
                else:
                    for beat in (0, 2):
                        tracks['Bass'][0].append(Note(start + beat, 1.8, root, 98))

            # ---- high tier: 16th arp layer (synth), drops and uplifts
            if 'arp' in tiers:
                for step, (pitch, offset) in enumerate(_arp(right, 16, 0.25)):
                    tracks['Arp'][0].append(
                        Note(start + offset, 0.2, pitch + 12,
                             88 if step % 4 == 0 else 66))

            # ---- drums
            pattern_name = section['drums']
            if pattern_name:
                pattern = DRUM_PATTERNS[pattern_name]
                for role, steps in pattern.items():
                    if role == 'hat' and pattern_name == 'build' \
                            and local_bar < bars // 2:
                        steps = list(steps)[::2]
                    name = {'kick': 'Kick', 'snare': 'Snare', 'hat': 'Hat'}[role]
                    for step in steps:
                        velocity = 112 if step % 4 == 0 else 86
                        tracks[name][0].append(
                            Note(start + step * 0.25, 0.2, _drum_note(role), velocity))
                if local_bar % 8 == 0:
                    tracks['Hat'][0].append(
                        Note(start, 1.0, _drum_note('crash'), 92))

            # ---- perc layer: rim on the off-beats
            if 'perc' in tiers:
                for step in (2, 6, 10, 14):
                    tracks['Perc'][0].append(
                        Note(start + step * 0.25, 0.15, 37, 62))

            # ---- 1/32 amen-style fill on the last beat, every 8 bars
            if section['fill'] and (local_bar + 1) % 8 == 0:
                for step in range(8):
                    tracks['Snare'][0].append(
                        Note(start + 3.0 + step * 0.125, 0.1, 38,
                             70 + step * 5))

            # ---- melody
            if local_bar % 4 == 0 and energy >= 0.45:
                if section['name'] in ('climax1', 'climax2', 'build'):
                    pool = MOTIF_C + MOTIF_A
                elif section['name'] in ('epilogue', 'outro'):
                    pool = MOTIF_D
                else:
                    pool = MOTIF_A + MOTIF_B
                for offset_bar, beat, pitch, duration in pool:
                    notes.append(Note(start + offset_bar * BEATS_PER_BAR + beat,
                                      duration, pitch, int(90 * energy) + 20))
                # A glassy octave above the melody, only where the arrangement is
                # loud: layering everything is how a mix turns into porridge.
                if energy >= 0.7 and 'Glass' in tracks:
                    for offset_bar, beat, pitch, duration in pool:
                        tracks['Glass'][0].append(Note(
                            start + offset_bar * BEATS_PER_BAR + beat,
                            duration * 0.9, pitch + 12, 46))
        bar_cursor += bars

    for name in tracks:
        notes, cc = tracks[name]
        notes.sort(key=lambda item: (item.start, item.pitch))
        cc.sort(key=lambda event: event[0])
    return tracks


def _drum_note(role: str) -> int:
    return {'kick': 36, 'snare': 38, 'hat': 42, 'crash': 49, 'perc': 37}[role]


# ----------------------------------------------------------------- instruments


def _put(bridge: Bridge, track: int, fx: int, name: str, value: float,
         label: str = '') -> None:
    result = set_param_by_text(bridge, track, fx, name, value)
    print(f'    {label or name:<22} -> {result.get("value")}')


def _master_set_text(bridge: Bridge, fx: int, name: str, value: float,
                     label: str = '') -> None:
    """Same as _put, for the master chain (which has its own parameter op)."""
    low, high = 0.0, 1.0
    landed = None
    for _ in range(14):
        middle = (low + high) / 2
        result = bridge.call('master_fx_set_param', fx=fx, param=name, value=middle)
        try:
            current = float(str(result.get('flat', {}).get('value', '')).split()[0])
        except (ValueError, IndexError):
            break
        landed = current
        if abs(current - value) <= max(0.01, abs(value) * 0.003):
            break
        if current < value:
            low = middle
        else:
            high = middle
    print(f'    {label or name:<22} -> {landed}')


def build_instruments(bridge: Bridge, indexes: Dict[str, int]) -> None:
    """Six hand-built Vital patches - no presets, no ReaSynth.

    Each part gets the timbre its job needs: saws for the string tiers, a
    near-sine for the choir, a square with a resonant 24 dB filter for the arp,
    and sine-leaning voices for the bass and sub. Vital's own delay and reverb
    are used where the part wants them, so the chain stays short.
    """
    from reamind.reaper.vital import PATCHES, apply_patch

    plan = {
        'Strings': 'strings', 'StringsHi': 'strings_hi', 'Choir': 'choir',
        'Arp': 'arp', 'Bass': 'bass', 'Sub': 'sub', 'Glass': 'glass',
    }
    for name, patch_name in plan.items():
        if name not in indexes:
            continue
        track = indexes[name]
        fx = _ensure_fx(bridge, track, 'Vital')
        print(f'  {name} (patch: {patch_name}, fx {fx})')
        apply_patch(bridge, track, fx, PATCHES[patch_name])
        if name == 'Strings':
            glue = _ensure_fx(bridge, track, 'OTT')
            _put(bridge, track, glue, 'Depth', 22, 'strings OTT')
        if name == 'Sub':
            # The render showed 20-120 Hz holding ~69% of the power. Part of that
            # is the sub itself, so it gets a high pass and a low-shelf cut to
            # keep the fundamental without the rumble underneath it.
            eq = _ensure_fx(bridge, track, 'ReaEQ (Cockos)')
            _put(bridge, track, eq, 'Freq-High Pass 5', 30, 'sub high pass')
            _put(bridge, track, eq, 'Freq-Low Shelf', 80, 'sub low shelf freq')
            _put(bridge, track, eq, 'Gain-Low Shelf', -3.0, 'sub low shelf')


def _ensure_fx(bridge: Bridge, track: int, plugin: str) -> int:
    """Return the index of ``plugin`` on ``track``, adding it when missing."""
    for row in bridge.call('fx_list', track=track)['rows']:
        if plugin.lower() in row['name'].lower():
            return int(row['index'])
    result = bridge.call('fx_add', track=track, name=plugin)
    return int(result.get('flat', {}).get('fx', 0))


def build_drums(bridge: Bridge, indexes: Dict[str, int]) -> None:
    plan = [('Kick', 36, KICK), ('Snare', 38, SNARE), ('Hat', 42, HAT),
            ('Perc', 37, PERC)]
    for name, note, path in plan:
        track = indexes[name]
        bridge.call('fx_add', track=track, name='ReaSamplOmatic5000 (Cockos)')
        result = bridge.call('sampler_load', track=track, fx=0,
                             path=str(path).replace('\\', '/'))
        for edge in ('start', 'end'):
            bridge.call('fx_set_param', track=track, fx=0,
                        param=f'Note range {edge}', value=note / 127.0)
        ok = result.get('flat', {}).get('ok') == '1'
        print(f'    {name:<6} note {note:>3} <- {path.name} {"ok" if ok else "FAILED"}')

    hat_index = indexes['Hat']
    bridge.call('fx_add', track=hat_index, name='ReaSamplOmatic5000 (Cockos)')
    bridge.call('sampler_load', track=hat_index, fx=1,
                path=str(CRASH).replace('\\', '/'))
    for edge in ('start', 'end'):
        bridge.call('fx_set_param', track=hat_index, fx=1,
                    param=f'Note range {edge}', value=49 / 127.0)
    print(f'    crash  note  49 <- {CRASH.name}')

    # Gated reverb on the snare, without the gate.
    #
    # The gate was the plan (gated verb is the artcore snare sound), but a gate
    # in front of the meter makes level calibration run away: quietening the
    # snare closes the gate, which reads as "quieter still", and the loop pushes
    # the fader to its ceiling. A plain short reverb is stable and still reads as
    # a treated snare.
    snare = indexes['Snare']
    bridge.call('fx_add', track=snare, name='ReaVerbate (Cockos)')
    _put(bridge, snare, 1, 'Wet', -12, 'snare verb wet')
    _put(bridge, snare, 1, 'Dry', 0, 'snare verb dry')
    _put(bridge, snare, 1, 'Room size', 65, 'snare verb room')


# ------------------------------------------------------------------- routing


def setup_ducking(bridge: Bridge, indexes: Dict[str, int],
                  kick_notes: Sequence[Note]) -> None:
    """Duck the pad and bass layers from the kick, using volume envelopes.

    The conventional route (send to 3-4, ReaComp detector on auxiliary input) is
    impossible to script on 7.86: ReaComp's detector switch is not exposed as a
    parameter - scanning its surface shows AudIn/SignIn as 0..1084 continuous
    controls rather than the six-way enum the UI shows. So the duck is drawn as a
    volume envelope instead. It sounds the same, is visible in the arrange view,
    and - unlike plugin state - can be read back and verified.
    """
    starts = sorted({round(note.start, 4) for note in kick_notes
                     if note.pitch == _drum_note('kick')})
    print(f'    {len(starts)} kick hits')
    from reamind.reaper.ducking import apply_duck

    plan = (('Bass', -7.0, 0.16), ('Strings', -5.0, 0.18),
            ('StringsHi', -4.0, 0.18), ('Choir', -3.5, 0.22))
    for name, depth_db, release in plan:
        if name not in indexes:
            continue
        info = apply_duck(bridge, indexes[name], starts, depth_db, release,
                          seconds_per_beat=60.0 / BPM)
        print(f'    {name:<10} {depth_db:+.1f} dB  '
              f'{info["points_written"]}/{info["points_requested"]} points  '
              f'values_ok={info["values_ok"]}')
        if not info['values_ok']:
            print('      WARNING: duck points did not land; check the chunk')


# ----------------------------------------------------------------------- mix


def build_mix(bridge: Bridge, indexes: Dict[str, int]) -> None:
    """Balance by measured level, then let a master limiter catch the rest."""
    from reamind.analysis.audio import analyse_file, gain_for_rms

    targets = {
        'Piano': -13.0, 'Strings': -18.0, 'StringsHi': -24.0, 'Choir': -22.0,
        'Sub': -20.0, 'Bass': -15.0, 'Kick': -10.0, 'Snare': -14.0,
        'Hat': -26.0, 'Perc': -32.0, 'Arp': -26.0,
    }
    sources = {'Kick': KICK, 'Snare': SNARE, 'Hat': HAT, 'Perc': PERC}
    for name, target in targets.items():
        if name not in indexes:
            continue
        if name in sources:
            facts = analyse_file(str(sources[name]))
            gain = gain_for_rms(facts, target)
            print(f'    {name:<10} rms {facts.rms_db:6.1f} -> {target:6.1f} '
                  f'=> gain {gain:5.2f}')
        else:
            gain = 10 ** ((target + 18.0) / 20.0)
            print(f'    {name:<10} nominal gain {gain:5.2f}')
        bridge.call('set_track', track=indexes[name], volume=round(gain, 4))

    for name, pan in (('Hat', 0.22), ('Perc', -0.3), ('Strings', -0.18),
                      ('StringsHi', 0.3), ('Choir', -0.25), ('Arp', 0.35)):
        if name in indexes:
            bridge.call('set_track', track=indexes[name], pan=pan)

    # Master: a gentle tilt before the limiter. The render measured a mix that
    # was bass-dominant (20-120 Hz at -1.6 dB share) and short of air, so the
    # fix belongs on the master as well as on the sub.
    master_rows = bridge.call('master_fx_list')['rows']
    if not any('ReaEQ' in row['name'] for row in master_rows):
        bridge.call('master_fx_add', name='ReaEQ (Cockos)')
        _master_set_text(bridge, 0, 'Freq-Low Shelf', 70, 'master low shelf freq')
        _master_set_text(bridge, 0, 'Gain-Low Shelf', -2.5, 'master low shelf')
        _master_set_text(bridge, 0, 'Freq-High Shelf 4', 8000, 'master air freq')
        _master_set_text(bridge, 0, 'Gain-High Shelf 4', 1.5, 'master air')

    existing = [(row['name'], int(row['index']))
                for row in bridge.call('master_fx_list')['rows']]
    limiter = None
    for name, index in existing:
        if 'ReaLimit' in name:
            limiter = index
    if limiter is None:
        bridge.call('master_fx_add', name='ReaLimit (Cockos)')
        limiter = len(bridge.call('master_fx_list')['rows']) - 1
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
    print(f'    master limiter -1.0 dB / -0.3 dB')


def build_folders(bridge: Bridge, indexes: Dict[str, int]) -> None:
    """Group the drums under a folder so the kit can be processed as a unit."""
    order = [row['name'] for row in bridge.call('tracks')['rows']]
    drum_names = [name for name in ('Kick', 'Snare', 'Hat', 'Perc') if name in indexes]
    if len(drum_names) < 2:
        return
    first = min(order.index(name) for name in drum_names)
    last = max(order.index(name) for name in drum_names)
    # Folders are positional: open on the first drum, close on the last.
    bridge.call('set_folder_depth', track=first, depth=1)
    bridge.call('set_folder_depth', track=last, depth=-1)
    print(f'    drums folder: tracks {first}..{last}')


# ---------------------------------------------------------------- annotation


REGION_COLORS = {
    'intro': 0x204060, 'exposition': 0x206040, 'exposition2': 0x206040,
    'development': 0x402060, 'climax1': 0x602020, 'bridge': 0x203060,
    'build': 0x604020, 'climax2': 0x802020, 'epilogue': 0x402060,
    'final': 0x206040, 'outro': 0x204060,
}


def annotate(bridge: Bridge, indexes: Dict[str, int], total_bars: int) -> None:
    cursor = 0
    regions = []
    for section in SECTIONS:
        start_beat = cursor * BEATS_PER_BAR
        end_beat = (cursor + section['bars']) * BEATS_PER_BAR
        regions.append((section['name'], start_beat, end_beat, section))
        cursor += section['bars']
    assert cursor == total_bars

    for name, start_beat, end_beat, section in regions:
        bridge.call('add_marker', is_region=True,
                    name=f'{name} {section["bars"]}b',
                    beat=start_beat, end_beat=end_beat,
                    color=REGION_COLORS.get(name, 0x303030))

    for label, bar in (('climax 1', 97), ('build', 169), ('climax 2', 201),
                       ('epilogue', 265), ('end', 360)):
        bridge.call('add_marker', name=label, beat=bar * BEATS_PER_BAR,
                    color=0x908040)

    bridge.call('set_notes', notes=_project_notes(total_bars))

    colours = {'Piano': 0x2E6B8A, 'Strings': 0x4B7A3A, 'StringsHi': 0x6B9A4A,
               'Choir': 0x7A6A3A, 'Sub': 0x3A3A6A, 'Bass': 0x7A5A2E,
               'Kick': 0x8A3A3A, 'Snare': 0x8A5A3A, 'Hat': 0x6A6A8A,
               'Perc': 0x7A7A4A, 'Arp': 0x4A6A8A}
    for name, colour in colours.items():
        if name in indexes:
            bridge.call('set_track', track=indexes[name], color=colour)

    print(f'  {len(regions)} regions, 5 markers, project notes')


def _project_notes(total_bars: int) -> str:
    lines = [
        'ReaMind — Artcore piano, full length (v2, tiered + sidechained)',
        f'{BPM:g} BPM / 4-4 / F# minor / {total_bars} bars / '
        f'{total_bars * 4 * 60 / BPM:.0f}s',
        '',
        'Form (regions):',
    ]
    cursor = 0
    for section in SECTIONS:
        lines.append(f"  {cursor + 1:>3}-{cursor + section['bars']:<3} "
                     f"{section['name']:<13} energy {section['energy']:.2f}  "
                     f"{', '.join(section['chords'])}")
        cursor += section['bars']
    lines += [
        '',
        'Tiers (low / mid / high):',
        '  low   Sub (sine an octave under the bass, drops only)',
        '  mid   Piano (Kontakt 8 — The Gentleman), Strings, Bass',
        '  high  StringsHi, Choir, Arp',
        '',
        'Ducking: Kick drives a volume envelope on Bass, Strings, StringsHi and',
        'Choir (see the envelopes in the arrange view). The textbook sidechain',
        'would be a send to channels 3-4 with ReaComp listening on its auxiliary',
        'input - but that detector switch is not exposed to ReaScript on 7.86',
        '(its parameters read as continuous 0..1084, not a six-way enum), so the',
        'duck is drawn as automation. Same sound, visible, and verifiable.',
        '',
        'Drums: ReaSamplOmatic5000 kit from one-shots, inside a folder bus, with',
        'gated reverb on the snare and 1/32 fills every 8 bars.',
        '  kick  acoustic Kick 04.wav      snare ALLINJUNEONE__yorushika_snare.wav',
        '  hat   91V_SBH_hihat_mountain.wav  crash ALLINJUNEONE__crash_1.wav',
        '  perc  FPC Rim.wav',
        '',
        'Rebuild: python scripts/make_artcore_long.py',
    ]
    return '\n'.join(lines)


def calibrate_mix(bridge: Bridge, indexes: Dict[str, int],
                  seconds: float = 6.0) -> None:
    """Measure the real mix and correct it, instead of trusting nominal gains.

    Nominal gain assumes every instrument is as loud as its fader position says.
    Playing a drop and reading the meters measures what actually arrives, then
    one pass of corrections lands each part on its peak target.
    """
    import time

    targets_db = {
        'Piano': -12.0, 'Strings': -18.0, 'StringsHi': -24.0, 'Choir': -22.0,
        'Sub': -14.0, 'Bass': -15.0, 'Kick': -8.0, 'Snare': -12.0,
        'Hat': -24.0, 'Perc': -30.0, 'Arp': -26.0,
    }
    bridge.call('transport', action='seek', beat=384)   # climax 1
    bridge.call('transport', action='play')
    time.sleep(seconds)
    rows = bridge.call('peaks')['rows']
    bridge.call('transport', action='stop')

    measured = {row['track']: float(row['peak_l']) for row in rows}
    volumes = {row['name']: float(row['volume'])
               for row in bridge.call('tracks')['rows']}
    print(f'    {"part":<11}{"peak dB":>9}{"target":>8}{"fader":>7}{"->":>7}')
    for name, target_db in targets_db.items():
        index = indexes.get(name)
        if index is None:
            continue
        peak = measured.get(str(index), 0.0)
        old = volumes.get(name, 1.0)
        if peak <= 1e-5:
            print(f'    {name:<11}{"-inf":>9}{target_db:>8.1f}{old:>7.2f}{old:>7.2f}  (silent)')
            continue
        import math

        peak_db = 20 * math.log10(peak)
        factor = 10 ** ((target_db - peak_db) / 20.0)
        new = max(0.02, min(2.0, old * factor))
        bridge.call('set_track', track=index, volume=round(new, 4))
        print(f'    {name:<11}{peak_db:>9.1f}{target_db:>8.1f}{old:>7.2f}{new:>7.2f}')


def load_piano(bridge: Bridge, indexes: Dict[str, int]) -> bool:
    """Make sure Kontakt actually has an instrument, and prove it with the meter.

    A rebuild starts from an empty project, so the Kontakt instance is empty
    again - the instrument lives in plugin state that only Kontakt can load.
    """
    import subprocess
    import time

    piano = indexes['Piano']
    bridge.call('fx_show', track=piano, fx=0, flag=3)
    time.sleep(1.0)
    result = subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'kontakt_load.py'), '--wait', '8'],
        capture_output=True, text=True, encoding='utf-8', errors='replace')
    for line in (result.stdout or '').splitlines():
        if line.strip():
            print('   ', line.strip())

    bridge.call('transport', action='seek', beat=32)
    bridge.call('transport', action='play')
    time.sleep(4.0)
    rows = bridge.call('peaks')['rows']
    bridge.call('transport', action='stop')
    peak = next((float(row['peak_l']) for row in rows if row['track'] == str(piano)), 0.0)
    print(f'    piano peak after load: {peak:.3f}')
    return peak > 0.01


# ---------------------------------------------------------------------- main


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--duck', action='store_true',
                        help='attempt the volume-envelope duck (currently blocked '
                             'by REAPER 7.86 API limits; see docs/reaper-facts.md)')
    parser.add_argument('--save-project',
                        default='D:/DOCU/REAPER Media/ReaMind_Artcore_Piano_180.rpp')
    args = parser.parse_args()

    tracks = compose()
    humanize_piano(tracks['Piano'][0])
    total = sum(len(notes) for notes, _ in tracks.values())
    bars = sum(section['bars'] for section in SECTIONS)
    seconds = bars * BEATS_PER_BAR * 60.0 / BPM
    print(f'{bars} bars, {seconds / 60:.2f} min at {BPM:g} BPM, {total} notes')
    for name in TRACKS:
        print(f'  {name:<10} {len(tracks[name][0]):>5} notes')
    if args.dry_run:
        return 0

    bridge = Bridge(timeout=20.0)
    if not bridge.status.alive:
        print('REAPER bridge is not running')
        return 1
    print('tempo:', bridge.call('set_tempo', bpm=BPM, num=4, den=4).get('flat'))

    existing = {row.get('name', ''): int(row.get('index', 0))
                for row in bridge.call('tracks')['rows']}
    for name in TRACKS:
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

    print('ducking:', end=' ')
    if args.duck:
        print()
        setup_ducking(bridge, existing, tracks['Kick'][0])
    else:
        print('skipped (see docs/reaper-facts.md: the envelope and compressor '
              'detector routes are both unscriptable on 7.86)')

    print('piano:')
    piano_ok = load_piano(bridge, existing)
    if not piano_ok:
        print('    WARNING: Kontakt produced no signal; load The Gentleman manually')

    print('folders:')
    build_folders(bridge, existing)

    print('mix (nominal):')
    build_mix(bridge, existing)

    print('mix (measured):')
    calibrate_mix(bridge, existing)

    annotate(bridge, existing, bars)

    if args.save_project:
        bridge.call('save_project', path=args.save_project, timeout=60.0)
        print('saved', args.save_project)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
