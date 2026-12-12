"""Program Vital from its raw parameters - no presets.

A preset is somebody else's decision. Everything here is built from the init
patch, and the values are reasoned from what the part has to do:

* **Wave Frame** walks Vital's basic wavetable: 0.0 sine, ~0.33 triangle,
  ~0.7 saw, ~0.95 square. So the timbre choice is one number per part.
* **Unison Voices / Detune** is where an ensemble comes from: six saws at 18%
  detune with full stereo spread read as a viola section, while one voice reads
  as a synth.
* **Filter 1 Cutoff** is in semitones relative to the wavetable, so the pad sits
  dark (-18) and the arp bright (+6); **Filter 1 Switch** defaults to Off and has
  to be turned on or the filter does nothing.
* **Envelope 1** is the amp envelope; a pad needs a slow attack that a pluck must
  not have.
* Vital's own **Delay** (tempo-synced) and **Reverb** are used instead of adding
  REAPER plugins, because that is what they are for.

Every parameter write goes through the same text/label resolution as the rest of
the project, so the value that lands is the value the plugin displays.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

from .bridge import Bridge
from .live import set_param_by_text

#: name -> (target, mode) where mode is "text" (match the displayed number) or
#: "label" (match a choice box entry, e.g. "On", "24dB").
Setting = Tuple[float, str]


@dataclass
class Patch:
    name: str
    settings: Dict[str, Setting] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {'patch': self.name,
                'settings': {key: value[0] for key, value in self.settings.items()}}


#: Wave Frame positions in Vital's basic wavetable.
SINE, TRIANGLE, SAW, SQUARE = 0.0, 0.33, 0.7, 0.95


PATCHES: Dict[str, Patch] = {
    # A viola section: saws, wide unison, dark filter, slow bow.
    'strings': Patch('strings', {
        'Oscillator 1 Switch': (1.0, 'label'),
        'Oscillator 1 Wave Frame': (SAW, 'text'),
        'Oscillator 1 Unison Voices': (6, 'text'),
        'Oscillator 1 Unison Detune': (18, 'text'),
        'Oscillator 1 Stereo Spread': (100, 'text'),
        'Oscillator 1 Level': (0.8, 'text'),
        'Filter 1 Switch': (1.0, 'label'),
        'Filter 1 Style': (0.5, 'label'),
        # Cutoff is a semitone offset from the plugin's own base, and it is
        # aggressive: -18 measured ~-50 dB on a pad. Positive values are the
        # usable half of the range for sustained material.
        'Filter 1 Cutoff': (12, 'text'),
        'Filter 1 Resonance': (12, 'text'),
        'Filter 1 Key Track': (100, 'text'),
        'Envelope 1 Attack': (0.28, 'text'),
        'Envelope 1 Decay': (0.6, 'text'),
        'Envelope 1 Sustain': (0.85, 'text'),
        'Envelope 1 Release': (1.2, 'text'),
        'Reverb Switch': (1.0, 'label'),
        'Reverb Mix': (22, 'text'),
        'Reverb Decay Time': (1.6, 'text'),
        'Polyphony': (12, 'text'),
    }),
    # Violins an octave up: brighter, wider, even slower.
    'strings_hi': Patch('strings_hi', {
        'Oscillator 1 Wave Frame': (SAW, 'text'),
        'Oscillator 1 Unison Voices': (8, 'text'),
        'Oscillator 1 Unison Detune': (24, 'text'),
        'Oscillator 1 Stereo Spread': (100, 'text'),
        'Oscillator 1 Level': (0.7, 'text'),
        'Filter 1 Switch': (1.0, 'label'),
        'Filter 1 Style': (1.0, 'label'),
        'Filter 1 Cutoff': (18, 'text'),
        'Filter 1 Resonance': (10, 'text'),
        'Envelope 1 Attack': (0.45, 'text'),
        'Envelope 1 Sustain': (0.9, 'text'),
        'Envelope 1 Release': (1.6, 'text'),
        'Reverb Switch': (1.0, 'label'),
        'Reverb Mix': (28, 'text'),
        'Reverb Decay Time': (2.2, 'text'),
        'Polyphony': (12, 'text'),
    }),
    # A choir: near-sine source, huge unison, very dark, long reverb.
    'choir': Patch('choir', {
        'Oscillator 1 Wave Frame': (0.18, 'text'),
        'Oscillator 1 Unison Voices': (12, 'text'),
        'Oscillator 1 Unison Detune': (30, 'text'),
        'Oscillator 1 Stereo Spread': (100, 'text'),
        'Oscillator 1 Level': (0.6, 'text'),
        'Filter 1 Switch': (1.0, 'label'),
        'Filter 1 Cutoff': (24, 'text'),
        'Filter 1 Resonance': (8, 'text'),
        'Envelope 1 Attack': (0.7, 'text'),
        'Envelope 1 Sustain': (0.95, 'text'),
        'Envelope 1 Release': (1.8, 'text'),
        'Reverb Switch': (1.0, 'label'),
        'Reverb Mix': (42, 'text'),
        'Reverb Decay Time': (3.0, 'text'),
        'Polyphony': (8, 'text'),
    }),
    # The arp: square, short decay, resonant 24 dB filter, tempo delay.
    'arp': Patch('arp', {
        'Oscillator 1 Wave Frame': (SQUARE, 'text'),
        'Oscillator 1 Unison Voices': (2, 'text'),
        'Oscillator 1 Unison Detune': (6, 'text'),
        'Oscillator 1 Level': (0.55, 'text'),
        'Filter 1 Switch': (1.0, 'label'),
        'Filter 1 Style': (1.0, 'label'),
        'Filter 1 Cutoff': (24, 'text'),
        'Filter 1 Resonance': (35, 'text'),
        'Filter 1 Key Track': (100, 'text'),
        'Envelope 1 Attack': (0.002, 'text'),
        'Envelope 1 Decay': (0.14, 'text'),
        'Envelope 1 Sustain': (0.2, 'text'),
        'Envelope 1 Release': (0.16, 'text'),
        'Delay Switch': (1.0, 'label'),
        'Delay Tempo': (0.625, 'text'),
        'Delay Mix': (24, 'text'),
        'Delay Feedback': (38, 'text'),
        'Delay Sync': (0.0, 'label'),
        'Polyphony': (6, 'text'),
    }),
    # Bass: sine-leaning, low-passed, fast, no reverb.
    'bass': Patch('bass', {
        'Oscillator 1 Wave Frame': (0.12, 'text'),
        'Oscillator 1 Unison Voices': (1, 'text'),
        'Oscillator 1 Level': (0.85, 'text'),
        'Filter 1 Switch': (1.0, 'label'),
        'Filter 1 Cutoff': (-4, 'text'),
        'Filter 1 Resonance': (18, 'text'),
        'Filter 1 Key Track': (60, 'text'),
        'Envelope 1 Attack': (0.004, 'text'),
        'Envelope 1 Decay': (0.22, 'text'),
        'Envelope 1 Sustain': (0.75, 'text'),
        'Envelope 1 Release': (0.22, 'text'),
        'Reverb Switch': (0.0, 'label'),
        'Polyphony': (4, 'text'),
    }),
    # Glass: the top octave doubling. Short attack, fast decay, big tail - it is
    # an accent colour, not a pad, so it must get out of the way quickly.
    'glass': Patch('glass', {
        'Oscillator 1 Wave Frame': (0.25, 'text'),
        'Oscillator 1 Unison Voices': (3, 'text'),
        'Oscillator 1 Unison Detune': (8, 'text'),
        'Oscillator 1 Stereo Spread': (100, 'text'),
        'Oscillator 1 Level': (0.5, 'text'),
        'Filter 1 Switch': (1.0, 'label'),
        'Filter 1 Style': (1.0, 'label'),
        'Filter 1 Cutoff': (30, 'text'),
        'Filter 1 Resonance': (22, 'text'),
        'Filter 1 Key Track': (100, 'text'),
        'Envelope 1 Attack': (0.002, 'text'),
        'Envelope 1 Decay': (0.9, 'text'),
        'Envelope 1 Sustain': (0.05, 'text'),
        'Envelope 1 Release': (1.2, 'text'),
        'Reverb Switch': (1.0, 'label'),
        'Reverb Mix': (34, 'text'),
        'Reverb Decay Time': (2.4, 'text'),
        'Polyphony': (8, 'text'),
    }),
    # Sub: pure sine, no filter, no reverb - it is felt, not heard.
    'sub': Patch('sub', {
        'Oscillator 1 Wave Frame': (SINE, 'text'),
        'Oscillator 1 Unison Voices': (1, 'text'),
        'Oscillator 1 Level': (0.9, 'text'),
        'Oscillator 1 Transpose': (-12, 'text'),
        'Filter 1 Switch': (0.0, 'label'),
        'Envelope 1 Attack': (0.006, 'text'),
        'Envelope 1 Sustain': (1.0, 'text'),
        'Envelope 1 Release': (0.35, 'text'),
        'Reverb Switch': (0.0, 'label'),
        'Polyphony': (2, 'text'),
    }),
}


def apply_patch(bridge: Bridge, track: int, fx: int, patch: Patch,
                quiet: bool = False) -> List[Dict[str, object]]:
    """Write a patch into a Vital instance. Returns what each parameter landed on."""
    report: List[Dict[str, object]] = []
    for name, (target, mode) in patch.settings.items():
        if mode == 'label':
            result = bridge.call('fx_set_param_label', track=track, fx=fx,
                                 param=name, label=_label_text(name, target))
            landed = result.get('flat', {}).get('value')
            ok = result.get('ok', False)
        else:
            result = set_param_by_text(bridge, track, fx, name, target)
            landed = result.get('value')
            ok = result.get('ok', False)
        report.append({'param': name, 'target': target, 'landed': landed, 'ok': ok})
        if not quiet:
            print(f'      {name:<32} -> {landed}')
    return report


def _label_text(name: str, target: float) -> str:
    """Map a 0/1 or index target onto the plugin's own choice text."""
    if name.endswith('Switch'):
        return 'On' if target >= 0.5 else 'Off'
    if 'Style' in name:
        return '24dB' if target >= 0.5 else '12dB'
    if name == 'Delay Sync':
        return 'Tempo' if target < 0.5 else 'Seconds'
    return str(target)
