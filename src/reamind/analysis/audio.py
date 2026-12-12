"""Audio file analysis: what is actually in a sample.

Two reasons this exists. First, picking one-shots by name is guessing - a file
called "snare" can be a silent husk or a 32-bit float WAV that some samplers
refuse to load. Second, deciding track levels by feel is guessing too: measure
RMS and crest, then set gains so the kit balances before any compression.

Kept small on purpose: RMS, peak, crest, spectral centroid and a five-band split
are enough to answer "what is this, is it usable, how loud is it".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np

BANDS = ((20, 120), (120, 500), (500, 2000), (2000, 8000), (8000, 20000))


@dataclass
class AudioFacts:
    path: str
    ok: bool
    error: str = ''
    sample_rate: int = 0
    channels: int = 0
    subtype: str = ''
    duration: float = 0.0
    peak: float = 0.0
    peer_db: float = 0.0
    rms: float = 0.0
    crest_db: float = 0.0
    rms_db: float = 0.0
    peak_db: float = -240.0
    centroid_hz: float = 0.0
    bands_db: tuple = ()

    @property
    def usable(self) -> bool:
        return self.ok and self.rms > 1e-5 and self.duration > 0.01

    def to_dict(self) -> dict:
        return {
            'path': self.path,
            'ok': self.ok,
            'error': self.error,
            'duration': round(self.duration, 4),
            'sample_rate': self.sample_rate,
            'channels': self.channels,
            'subtype': self.subtype,
            'peak_db': round(20 * np.log10(self.peak + 1e-12), 2),
            'rms_db': round(self.rms_db, 2),
            'crest_db': round(self.crest_db, 2),
            'centroid_hz': round(self.centroid_hz, 1),
            'bands_db': [round(value, 1) for value in self.bands_db],
        }


def analyse_file(path: str, max_seconds: float = 8.0) -> AudioFacts:
    """Measure one file. Never raises: a broken sample reports ``ok=False``."""
    try:
        import soundfile as sf

        with sf.SoundFile(path) as handle:
            info = sf.info(path)
            frames = int(min(len(handle), (max_seconds or 8.0) * handle.samplerate))
            data = handle.read(frames=frames, dtype='float64', always_2d=True)
            sample_rate = handle.samplerate
    except Exception as error:  # unreadable file is a fact, not a crash
        return AudioFacts(path=path, ok=False, error=str(error))

    if data.size == 0:
        return AudioFacts(path=path, ok=False, error='no frames', subtype=info.subtype,
                          sample_rate=info.samplerate, channels=info.channels,
                          duration=0.0)

    mono = data.mean(axis=1)
    peak = float(np.max(np.abs(mono)))
    rms = float(np.sqrt(np.mean(mono ** 2)))
    return AudioFacts(
        path=path,
        ok=True,
        sample_rate=sample_rate,
        channels=data.shape[1],
        subtype=info.subtype,
        duration=len(data) / sample_rate,
        peak=peak,
        peer_db=20 * np.log10(peak + 1e-12),
        peak_db=20 * np.log10(peak + 1e-12),
        rms=rms,
        rms_db=20 * np.log10(rms + 1e-12),
        crest_db=20 * np.log10((peak + 1e-12) / (rms + 1e-12)),
        centroid_hz=_centroid(mono, sample_rate),
        bands_db=_bands(mono, sample_rate),
    )


def _centroid(mono: np.ndarray, sample_rate: int) -> float:
    if mono.size < 64:
        return 0.0
    window = np.hanning(min(mono.size, 1 << 16))
    segment = mono[:window.size] * window
    magnitude = np.abs(np.fft.rfft(segment))
    freqs = np.fft.rfftfreq(segment.size, 1 / sample_rate)
    total = float(magnitude.sum())
    return float((freqs * magnitude).sum() / total) if total > 0 else 0.0


def _bands(mono: np.ndarray, sample_rate: int) -> tuple:
    if mono.size < 64:
        return tuple(-120.0 for _ in BANDS)
    magnitude = np.abs(np.fft.rfft(mono)) / len(mono)
    freqs = np.fft.rfftfreq(mono.size, 1 / sample_rate)
    power = magnitude ** 2
    total = float(power.sum()) or 1.0
    out = []
    for low, high in BANDS:
        mask = (freqs >= low) & (freqs < high)
        share = float(power[mask].sum()) / total
        out.append(10 * np.log10(share + 1e-12))
    return tuple(out)


def convert_to_pcm16(source: str, target: str) -> str:
    """Rewrite a file as ordinary 16-bit PCM WAV.

    A sampler that refuses a "snare.wav" is usually refusing its *container*
    (32-bit float, WAVE_FORMAT_EXTENSIBLE, odd chunk order), not its sound. A
    plain PCM16 copy loads everywhere.
    """
    import soundfile as sf

    data, sample_rate = sf.read(source, dtype='float32', always_2d=True)
    peak = float(np.max(np.abs(data))) or 1.0
    if peak > 1.0:
        data = data / peak
    sf.write(target, data, sample_rate, subtype='PCM_16')
    return target


def gain_for_rms(facts: AudioFacts, target_rms_db: float = -20.0) -> float:
    """Linear gain that moves a sample to a target RMS."""
    if not facts.usable:
        return 1.0
    delta_db = target_rms_db - facts.rms_db
    return float(10 ** (delta_db / 20.0))
