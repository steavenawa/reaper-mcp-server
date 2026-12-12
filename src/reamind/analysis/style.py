"""Style / genre estimation, built to be argued with.

There is no trained model here on purpose. A workstation that says "this is
techno, 0.71" and stops is useless for feedback; what a producer needs is
"techno, because four-on-the-floor kick, 128 BPM, no chord changes, 16th-note
arpeggio". So this module:

* scores every style against a **prototype** in a small, named feature space,
* reports the runner-ups, and
* reports **which features pushed the result**, in both directions.

That explanation is what the LLM layer is handed, which keeps it from inventing
a genre or contradicting the measurements.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

#: feature name -> (low, high) used to normalise into 0..1 before comparing.
#: These ranges are musical common sense, not corpus statistics.
FEATURE_RANGES: Dict[str, Tuple[float, float]] = {
    'tempo': (50.0, 190.0),
    'note_density': (0.2, 8.0),
    'chord_changes_per_bar': (0.0, 4.0),
    'chromatic_ratio': (0.0, 0.6),
    'syncopation': (0.0, 0.75),
    'swing': (0.5, 0.72),
    'seven_plus_ratio': (0.0, 1.0),
    'pentatonic_ratio': (0.0, 1.0),
    'legato_ratio': (0.0, 1.0),
    'velocity_dynamics': (0.0, 30.0),
    'register_spread': (12.0, 60.0),
    'four_on_floor': (0.0, 1.0),
    'backbeat': (0.0, 1.0),
    'repetition': (0.0, 1.0),
    'drum_presence': (0.0, 1.0),
    'bass_presence': (0.0, 1.0),
    'harmonic_rhythm_static': (0.0, 1.0),
    'ethnic_presence': (0.0, 1.0),
}

#: style -> feature -> ideal value in 0..1 normalised space. Only the features
#: that actually characterise the style are listed; a missing feature is
#: ignored for that style rather than treated as 0.
STYLE_PROTOTYPES: Dict[str, Dict[str, float]] = {
    'pop': {
        'tempo': 0.45, 'note_density': 0.35, 'chord_changes_per_bar': 0.55,
        'chromatic_ratio': 0.08, 'syncopation': 0.35, 'swing': 0.02,
        'seven_plus_ratio': 0.18, 'pentatonic_ratio': 0.35, 'legato_ratio': 0.5,
        'velocity_dynamics': 0.35, 'backbeat': 0.85, 'four_on_floor': 0.35,
        'repetition': 0.7, 'drum_presence': 1.0, 'bass_presence': 1.0,
        'harmonic_rhythm_static': 0.25,
    },
    'rock': {
        'tempo': 0.5, 'note_density': 0.3, 'chord_changes_per_bar': 0.35,
        'chromatic_ratio': 0.1, 'syncopation': 0.3, 'seven_plus_ratio': 0.1,
        'pentatonic_ratio': 0.5, 'legato_ratio': 0.35, 'velocity_dynamics': 0.55,
        'backbeat': 0.9, 'four_on_floor': 0.25, 'repetition': 0.65,
        'drum_presence': 1.0, 'bass_presence': 1.0,
    },
    'hiphop': {
        'tempo': 0.3, 'note_density': 0.4, 'chord_changes_per_bar': 0.3,
        'chromatic_ratio': 0.15, 'syncopation': 0.6, 'swing': 0.1,
        'seven_plus_ratio': 0.45, 'pentatonic_ratio': 0.4, 'legato_ratio': 0.6,
        'velocity_dynamics': 0.3, 'backbeat': 0.75, 'four_on_floor': 0.3,
        'repetition': 0.85, 'drum_presence': 1.0, 'bass_presence': 1.0,
        'harmonic_rhythm_static': 0.55,
    },
    'trap': {
        'tempo': 0.35, 'note_density': 0.55, 'chord_changes_per_bar': 0.2,
        'chromatic_ratio': 0.2, 'syncopation': 0.7, 'seven_plus_ratio': 0.4,
        'pentatonic_ratio': 0.55, 'backbeat': 0.5, 'four_on_floor': 0.15,
        'repetition': 0.9, 'drum_presence': 1.0, 'bass_presence': 1.0,
        'harmonic_rhythm_static': 0.7,
    },
    'edm': {
        'tempo': 0.62, 'note_density': 0.6, 'chord_changes_per_bar': 0.5,
        'chromatic_ratio': 0.1, 'syncopation': 0.2, 'seven_plus_ratio': 0.2,
        'pentatonic_ratio': 0.3, 'legato_ratio': 0.7, 'four_on_floor': 1.0,
        'backbeat': 0.5, 'repetition': 0.85, 'drum_presence': 1.0,
        'bass_presence': 1.0, 'harmonic_rhythm_static': 0.5,
    },
    'techno': {
        'tempo': 0.65, 'note_density': 0.35, 'chord_changes_per_bar': 0.1,
        'chromatic_ratio': 0.25, 'syncopation': 0.3, 'seven_plus_ratio': 0.1,
        'legato_ratio': 0.6, 'four_on_floor': 1.0, 'backbeat': 0.3,
        'repetition': 0.95, 'drum_presence': 1.0, 'bass_presence': 1.0,
        'harmonic_rhythm_static': 0.85,
    },
    'jazz': {
        'tempo': 0.5, 'note_density': 0.55, 'chord_changes_per_bar': 1.1,
        'chromatic_ratio': 0.35, 'syncopation': 0.5, 'swing': 0.8,
        'seven_plus_ratio': 0.85, 'pentatonic_ratio': 0.1, 'legato_ratio': 0.5,
        'velocity_dynamics': 0.7, 'register_spread': 0.6, 'repetition': 0.35,
        'drum_presence': 0.6, 'bass_presence': 1.0,
        'harmonic_rhythm_static': 0.05,
    },
    'blues': {
        'tempo': 0.35, 'note_density': 0.35, 'chord_changes_per_bar': 0.4,
        'chromatic_ratio': 0.3, 'swing': 0.6, 'seven_plus_ratio': 0.55,
        'pentatonic_ratio': 0.9, 'legato_ratio': 0.4, 'velocity_dynamics': 0.6,
        'drum_presence': 0.7, 'bass_presence': 1.0, 'repetition': 0.6,
    },
    'cinematic': {
        'tempo': 0.25, 'note_density': 0.3, 'chord_changes_per_bar': 0.25,
        'chromatic_ratio': 0.2, 'seven_plus_ratio': 0.5, 'pentatonic_ratio': 0.2,
        'legato_ratio': 0.9, 'velocity_dynamics': 0.65, 'register_spread': 1.0,
        'repetition': 0.45, 'drum_presence': 0.4, 'bass_presence': 0.8,
        'harmonic_rhythm_static': 0.7,
    },
    'classical': {
        'tempo': 0.4, 'note_density': 0.6, 'chord_changes_per_bar': 0.7,
        'chromatic_ratio': 0.2, 'syncopation': 0.2, 'swing': 0.0,
        'seven_plus_ratio': 0.4, 'pentatonic_ratio': 0.05, 'legato_ratio': 0.65,
        'velocity_dynamics': 0.5, 'register_spread': 0.75, 'repetition': 0.5,
        'drum_presence': 0.0, 'bass_presence': 0.7,
        'harmonic_rhythm_static': 0.15,
    },
    'lofi': {
        'tempo': 0.28, 'note_density': 0.35, 'chord_changes_per_bar': 0.5,
        'chromatic_ratio': 0.15, 'syncopation': 0.45, 'swing': 0.25,
        'seven_plus_ratio': 0.75, 'pentatonic_ratio': 0.2, 'legato_ratio': 0.6,
        'velocity_dynamics': 0.25, 'backbeat': 0.8, 'four_on_floor': 0.2,
        'repetition': 0.8, 'drum_presence': 1.0, 'bass_presence': 1.0,
        'harmonic_rhythm_static': 0.45,
    },
    'rnb_neosoul': {
        'tempo': 0.3, 'note_density': 0.45, 'chord_changes_per_bar': 0.7,
        'chromatic_ratio': 0.25, 'syncopation': 0.55, 'swing': 0.2,
        'seven_plus_ratio': 0.85, 'pentatonic_ratio': 0.15, 'legato_ratio': 0.6,
        'velocity_dynamics': 0.4, 'backbeat': 0.85, 'four_on_floor': 0.15,
        'repetition': 0.6, 'drum_presence': 1.0, 'bass_presence': 1.0,
        'harmonic_rhythm_static': 0.3,
    },
    'funk': {
        'tempo': 0.45, 'note_density': 0.7, 'chord_changes_per_bar': 0.35,
        'chromatic_ratio': 0.15, 'syncopation': 0.85, 'swing': 0.3,
        'seven_plus_ratio': 0.6, 'pentatonic_ratio': 0.4, 'legato_ratio': 0.25,
        'velocity_dynamics': 0.6, 'backbeat': 0.75, 'four_on_floor': 0.4,
        'repetition': 0.75, 'drum_presence': 1.0, 'bass_presence': 1.0,
    },
    'metal': {
        'tempo': 0.7, 'note_density': 0.85, 'chord_changes_per_bar': 0.3,
        'chromatic_ratio': 0.25, 'syncopation': 0.4, 'seven_plus_ratio': 0.3,
        'pentatonic_ratio': 0.2, 'legato_ratio': 0.1, 'velocity_dynamics': 0.25,
        'backbeat': 0.7, 'four_on_floor': 0.3, 'repetition': 0.7,
        'drum_presence': 1.0, 'bass_presence': 1.0,
    },
    'folk_ballad': {
        'tempo': 0.25, 'note_density': 0.25, 'chord_changes_per_bar': 0.45,
        'chromatic_ratio': 0.05, 'syncopation': 0.15, 'swing': 0.0,
        'seven_plus_ratio': 0.15, 'pentatonic_ratio': 0.45, 'legato_ratio': 0.7,
        'velocity_dynamics': 0.45, 'register_spread': 0.5, 'backbeat': 0.5,
        'drum_presence': 0.5, 'bass_presence': 0.9, 'repetition': 0.6,
    },
    'guofeng': {
        'tempo': 0.3, 'note_density': 0.4, 'chord_changes_per_bar': 0.3,
        'chromatic_ratio': 0.05, 'syncopation': 0.25, 'swing': 0.05,
        'seven_plus_ratio': 0.1, 'pentatonic_ratio': 1.0, 'legato_ratio': 0.75,
        'velocity_dynamics': 0.5, 'register_spread': 0.6, 'repetition': 0.65,
        'drum_presence': 0.4, 'bass_presence': 0.8,
        'harmonic_rhythm_static': 0.6, 'ethnic_presence': 0.9,
    },
}

#: Track name / instrument substrings that identify a Chinese traditional timbre.
ETHNIC_INSTRUMENTS = (
    'guzheng', 'gu zheng', 'dizi', 'erhu', 'pipa', 'konghou', 'sheng',
    'suona', 'xiao', 'hulusi', 'yangqin', 'guofeng', 'chinese',
    '古筝', '古琴', '笛', '二胡', '琵琶', '箜篌', '箫', '埙', '扬琴', '唢呐', '国风', '民乐',
)


#: How much each feature counts when styles disagree. Tempo, groove and harmonic
#: rhythm separate genres; register spread barely does, so it must not get the
#: same vote as "is there a four-on-the-floor kick".
FEATURE_WEIGHTS: Dict[str, float] = {
    'tempo': 1.6,
    'four_on_floor': 1.8,
    'backbeat': 1.5,
    'swing': 1.6,
    'chord_changes_per_bar': 1.3,
    'seven_plus_ratio': 1.3,
    'note_density': 1.1,
    'syncopation': 1.1,
    'pentatonic_ratio': 1.2,
    'chromatic_ratio': 0.9,
    'drum_presence': 1.0,
    'bass_presence': 0.8,
    'repetition': 0.8,
    'legato_ratio': 0.6,
    'velocity_dynamics': 0.5,
    'register_spread': 0.4,
    'harmonic_rhythm_static': 0.7,
    'ethnic_presence': 1.6,
}


@dataclass
class StyleGuess:
    style: str
    score: float
    #: feature name -> signed contribution, biggest first
    drivers: List[Tuple[str, float]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {'style': self.style, 'score': round(self.score, 3),
                'drivers': [{'feature': name, 'contribution': round(value, 3)}
                            for name, value in self.drivers]}


@dataclass
class StyleReport:
    primary: StyleGuess
    alternatives: List[StyleGuess] = field(default_factory=list)
    features: Dict[str, float] = field(default_factory=dict)
    confidence: float = 0.0

    def to_dict(self) -> dict:
        return {
            'primary': self.primary.to_dict(),
            'alternatives': [alt.to_dict() for alt in self.alternatives],
            'confidence': round(self.confidence, 3),
            'features': {name: round(value, 3) for name, value in self.features.items()},
        }

    def sentence(self) -> str:
        drivers = ', '.join(name.replace('_', ' ') for name, _ in self.primary.drivers[:3])
        return (f'{self.primary.style} (score {self.primary.score:.2f}) '
                f'driven by {drivers}')


def _normalise(name: str, value: float) -> float:
    low, high = FEATURE_RANGES.get(name, (0.0, 1.0))
    if high <= low:
        return 0.0
    return float(np.clip((value - low) / (high - low), 0.0, 1.0))


#: Hard gates: a style is not even a candidate unless its defining feature is
#: present. 国风 needs a Chinese timbre - a pentatonic melody alone is shared
#: with Western folk, and labelling every pentatonic sketch as 国风 was the
#: single most annoying false positive.
STYLE_REQUIRES: Dict[str, Dict[str, float]] = {
    'guofeng': {'ethnic_presence': 0.5},
}


def classify(features: Dict[str, float]) -> StyleReport:
    """Score every prototype against the feature vector."""
    normalised = {name: _normalise(name, value) for name, value in features.items()}

    guesses: List[StyleGuess] = []
    for style, prototype in STYLE_PROTOTYPES.items():
        gate = STYLE_REQUIRES.get(style)
        if gate and any(features.get(name, 0.0) < threshold
                        for name, threshold in gate.items()):
            continue
        total = 0.0
        weight_sum = 0.0
        contributions: List[Tuple[str, float]] = []
        for name, ideal in prototype.items():
            if name not in normalised:
                continue
            # Inverted distance -> similarity in 0..1.
            similarity = 1.0 - min(1.0, abs(normalised[name] - ideal) * 1.6)
            weight = FEATURE_WEIGHTS.get(name, 1.0)
            total += similarity * weight
            weight_sum += weight
            contributions.append((name, (similarity - 0.55) * weight))
        if weight_sum <= 0:
            continue
        score = total / weight_sum
        contributions.sort(key=lambda item: item[1], reverse=True)
        guesses.append(StyleGuess(style=style, score=score, drivers=contributions[:6]))

    if not guesses:
        return StyleReport(primary=StyleGuess('unknown', 0.0),
                           features=normalised, confidence=0.0)
    guesses.sort(key=lambda guess: guess.score, reverse=True)
    best = guesses[0]
    second = guesses[1].score if len(guesses) > 1 else 0.0
    confidence = float(np.clip((best.score - second) / 0.22, 0.0, 1.0))
    return StyleReport(primary=best, alternatives=guesses[1:4],
                       features=normalised, confidence=confidence)


def style_playbook(style: str) -> Dict[str, object]:
    """Concrete production norms for a style, used by the critic and the LLM.

    These are ranges rather than rules: the critic says "outside the usual
    range", never "wrong".
    """
    books: Dict[str, Dict[str, object]] = {
        'pop': {'bpm': (95, 130), 'chord_changes_per_bar': (0.4, 1.0),
                'sections': ['intro', 'verse', 'chorus', 'bridge', 'outro']},
        'rock': {'bpm': (100, 160), 'chord_changes_per_bar': (0.25, 0.75),
                 'sections': ['intro', 'verse', 'chorus', 'solo', 'outro']},
        'hiphop': {'bpm': (70, 100), 'chord_changes_per_bar': (0.15, 0.5),
                   'sections': ['intro', 'verse', 'hook', 'verse', 'hook']},
        'trap': {'bpm': (130, 160), 'chord_changes_per_bar': (0.1, 0.5),
                 'sections': ['intro', 'verse', 'hook', 'verse', 'hook']},
        'edm': {'bpm': (120, 132), 'chord_changes_per_bar': (0.25, 1.0),
                'sections': ['intro', 'build', 'drop', 'breakdown', 'drop', 'outro']},
        'techno': {'bpm': (125, 140), 'chord_changes_per_bar': (0.0, 0.25),
                   'sections': ['intro', 'groove', 'break', 'groove', 'outro']},
        'jazz': {'bpm': (90, 220), 'chord_changes_per_bar': (0.75, 2.0),
                 'sections': ['head', 'solo', 'solo', 'head']},
        'blues': {'bpm': (70, 130), 'chord_changes_per_bar': (0.3, 0.6),
                  'sections': ['intro', 'verse', 'solo', 'outro']},
        'cinematic': {'bpm': (60, 120), 'chord_changes_per_bar': (0.1, 0.5),
                      'sections': ['intro', 'theme', 'climax', 'resolve']},
        'classical': {'bpm': (60, 160), 'chord_changes_per_bar': (0.5, 1.5),
                      'sections': ['exposition', 'development', 'recapitulation']},
        'lofi': {'bpm': (70, 90), 'chord_changes_per_bar': (0.25, 0.75),
                 'sections': ['intro', 'a', 'b', 'a']},
        'rnb_neosoul': {'bpm': (70, 105), 'chord_changes_per_bar': (0.5, 1.0),
                        'sections': ['intro', 'verse', 'chorus', 'bridge']},
        'funk': {'bpm': (95, 120), 'chord_changes_per_bar': (0.25, 0.5),
                 'sections': ['intro', 'vamp', 'break', 'vamp']},
        'metal': {'bpm': (100, 200), 'chord_changes_per_bar': (0.25, 0.5),
                  'sections': ['intro', 'riff', 'verse', 'chorus', 'solo']},
        'folk_ballad': {'bpm': (65, 100), 'chord_changes_per_bar': (0.25, 0.75),
                        'sections': ['intro', 'verse', 'chorus', 'verse', 'chorus']},
        'guofeng': {'bpm': (65, 110), 'chord_changes_per_bar': (0.15, 0.5),
                    'sections': ['intro', '主歌', '副歌', '间奏', '副歌']},
    }
    return books.get(style, {'bpm': (60, 180), 'chord_changes_per_bar': (0.1, 2.0),
                             'sections': ['intro', 'a', 'b', 'outro']})
