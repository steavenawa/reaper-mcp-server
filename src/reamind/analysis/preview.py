"""Sample preview: measure it, look at it, hear it.

Three answers for "should I use this sample?":

* the numbers - level, crest, spectral centroid, band share, and an estimated
  fundamental (a kick tuned to F# is worth knowing before it fights the bass);
* a picture - waveform plus log-frequency spectrum, written as a PNG by a
  ~30-line encoder so the package needs no imaging dependency;
* a listen - the file dropped on a muted-everything-else scratch track in
  REAPER, played, and removed again.

The PNG matters more than it sounds: a "snare" that is a 0.30 s burst of noise
and a "snare" that is a 3 s reverb tail look completely different, and the file
name does not say which you have.
"""

from __future__ import annotations

import struct
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np

from .audio import AudioFacts, analyse_file

BANDS = ((20, 120), (120, 500), (500, 2000), (2000, 8000), (8000, 20000))
AUDIO_SUFFIXES = {'.wav', '.aif', '.aiff', '.flac', '.ogg', '.mp3', '.w64'}

#: 12-TET names, for reporting an estimated fundamental.
NOTE_NAMES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')


@dataclass
class SampleReport:
    path: str
    facts: AudioFacts
    pitch_hz: float = 0.0
    note: str = ''
    cents: float = 0.0
    onsets: int = 0

    def to_dict(self) -> dict:
        payload = self.facts.to_dict()
        payload.update({
            'pitch_hz': round(self.pitch_hz, 2),
            'note': self.note,
            'cents_off': round(self.cents, 1),
            'onsets': self.onsets,
        })
        return payload


def _read_mono(path: str, max_seconds: float = 10.0) -> Tuple[np.ndarray, int]:
    import soundfile as sf

    with sf.SoundFile(path) as handle:
        frames = int(min(len(handle), max_seconds * handle.samplerate))
        data = handle.read(frames=frames, dtype='float64', always_2d=True)
        rate = handle.samplerate
    return (data.mean(axis=1) if data.size else np.zeros(1)), rate


def estimate_pitch(mono: np.ndarray, sample_rate: int,
                   min_hz: float = 30.0, max_hz: float = 1200.0) -> Tuple[float, str, float]:
    """YIN pitch estimate, plus the nearest note and how far off it is.

    Plain autocorrelation failed two ways here: the global maximum made every kick
    report its second harmonic (D6), and "prefer the longest period" made a pure
    sine report a sub-audio frequency, because a sine correlates with itself at
    every multiple of its period. YIN's cumulative mean normalised difference
    resolves both: it looks for the first lag whose difference dips below a
    threshold, which is the fundamental period and nothing else.
    """
    if mono.size < sample_rate // 20 or float(np.max(np.abs(mono))) < 1e-6:
        return 0.0, '', 0.0
    # Analyse the loudest 200 ms: a tail or a room tone would mislead it.
    window = min(mono.size, int(0.2 * sample_rate))
    energies = np.convolve(np.abs(mono), np.ones(window) / window, mode='valid')
    start = int(np.argmax(energies)) if energies.size else 0
    segment = mono[start:start + window].astype(np.float64)
    if segment.size < 512:
        return 0.0, '', 0.0
    segment = segment - segment.mean()

    max_lag = min(segment.size // 2, int(sample_rate / min_hz))
    min_lag = max(2, int(sample_rate / max_hz))
    if max_lag <= min_lag + 1:
        return 0.0, '', 0.0

    difference = np.zeros(max_lag + 1)
    for lag in range(1, max_lag + 1):
        delta = segment[: segment.size - lag] - segment[lag:]
        difference[lag] = float(np.dot(delta, delta))

    cumulative = np.ones(max_lag + 1)
    running = 0.0
    for lag in range(1, max_lag + 1):
        running += difference[lag]
        cumulative[lag] = difference[lag] * lag / running if running > 0 else 1.0

    threshold = 0.15
    lag = None
    for candidate in range(min_lag, max_lag + 1):
        if cumulative[candidate] < threshold:
            lag = candidate
            break
    if lag is None:
        # No dip below the threshold: take the global minimum above a sanity floor.
        region = cumulative[min_lag:max_lag + 1]
        if region.size == 0 or float(np.min(region)) > 0.6:
            return 0.0, '', 0.0
        lag = min_lag + int(np.argmin(region))
    else:
        # Refine: walk to the bottom of the dip we landed in.
        while lag < max_lag and cumulative[lag + 1] < cumulative[lag]:
            lag += 1
        if lag > min_lag + 1 and cumulative[lag - 1] < cumulative[lag]:
            lag -= 1

    if lag <= 0:
        return 0.0, '', 0.0
    hz = sample_rate / lag
    midi = 69 + 12 * np.log2(hz / 440.0)
    nearest = int(round(midi))
    cents = (midi - nearest) * 100
    name = f'{NOTE_NAMES[nearest % 12]}{nearest // 12 - 1}'
    return float(hz), name, float(cents)
    midi = 69 + 12 * np.log2(hz / 440.0)
    nearest = int(round(midi))
    cents = (midi - nearest) * 100
    name = f'{NOTE_NAMES[nearest % 12]}{nearest // 12 - 1}'
    return float(hz), name, float(cents)


def first_onset_seconds(path: str, threshold: float = 0.08) -> float:
    """Where the first real transient is, in seconds.

    Sample files routinely start with a little silence. Placing such a file on a
    beat puts its *transient* later than the beat, which reads as sloppy timing -
    a taiko hit a few tens of milliseconds late is exactly that. The offset
    returned here is what a take's start offset should skip so the hit lands on
    the grid.
    """
    mono, rate = _read_mono(path, max_seconds=10.0)
    if mono.size < 8 or float(np.max(np.abs(mono))) < 1e-6:
        return 0.0
    envelope = np.abs(mono)
    window = max(1, int(0.002 * rate))
    if window > 1 and envelope.size > window:
        envelope = np.convolve(envelope, np.ones(window) / window, mode='same')
    peak = float(envelope.max())
    above = np.flatnonzero(envelope >= peak * threshold)
    if above.size == 0:
        return 0.0
    return float(above[0]) / rate


def count_onsets(mono: np.ndarray, sample_rate: int) -> int:
    """Rough transient count, for telling a one-shot from a loop."""
    if mono.size < sample_rate // 20:
        return 1
    hop = max(1, int(0.005 * sample_rate))
    envelope = np.abs(mono[: (mono.size // hop) * hop]).reshape(-1, hop).max(axis=1)
    if envelope.size < 3:
        return 1
    delta = np.diff(envelope)          # len - 1, matching envelope[1:]
    threshold = float(envelope.max()) * 0.25
    rising = (delta > threshold * 0.15) & (envelope[1:] > threshold)
    return max(1, int(np.sum(rising)))


def describe(path: str) -> SampleReport:
    facts = analyse_file(path)
    if not facts.ok:
        return SampleReport(path=path, facts=facts)
    mono, rate = _read_mono(path, max_seconds=6.0)
    hz, note, cents = estimate_pitch(mono, rate)
    return SampleReport(path=path, facts=facts, pitch_hz=hz, note=note,
                        cents=cents, onsets=count_onsets(mono, rate))


# -- image -----------------------------------------------------------------


def _png(path: str, rgb: np.ndarray) -> str:
    """Minimal RGB PNG writer: zlib-compressed scanlines, no dependencies."""
    height, width, channels = rgb.shape
    assert channels == 3
    raw = bytearray()
    for row in range(height):
        raw.append(0)                       # filter type 0 (none)
        raw.extend(rgb[row].astype(np.uint8).tobytes())
    compressed = zlib.compress(bytes(raw), 6)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack('>I', len(data)) + tag + data
                + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF))

    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header)
           + chunk(b'IDAT', compressed) + chunk(b'IEND', b''))
    Path(path).write_bytes(png)
    return path


class _Canvas:
    def __init__(self, width: int, height: int, background=(14, 16, 20)):
        self.width = width
        self.height = height
        self.pixels = np.zeros((height, width, 3), dtype=np.float64)
        self.pixels[:, :] = background

    def rect(self, x0: int, y0: int, x1: int, y1: int, colour) -> None:
        x0, x1 = sorted((max(0, x0), min(self.width, x1)))
        y0, y1 = sorted((max(0, y0), min(self.height, y1)))
        if x1 > x0 and y1 > y0:
            self.pixels[y0:y1, x0:x1] = colour

    def line(self, x0: int, y0: int, x1: int, y1: int, colour, alpha: float = 1.0) -> None:
        steps = max(abs(x1 - x0), abs(y1 - y0), 1)
        for step in range(steps + 1):
            x = int(x0 + (x1 - x0) * step / steps)
            y = int(y0 + (y1 - y0) * step / steps)
            if 0 <= x < self.width and 0 <= y < self.height:
                self.pixels[y, x] = (self.pixels[y, x] * (1 - alpha)
                                     + np.array(colour) * alpha)

    def save(self, path: str) -> str:
        return _png(path, np.clip(self.pixels, 0, 255))


def render_preview(path: str, out: str, width: int = 900, height: int = 480) -> str:
    """Waveform on top, log-frequency spectrum below, band edges marked."""
    facts = analyse_file(path)
    if not facts.ok:
        raise RuntimeError(facts.error)
    mono, rate = _read_mono(path, max_seconds=8.0)
    canvas = _Canvas(width, height)
    split = int(height * 0.55)

    peak = float(np.max(np.abs(mono))) or 1.0
    columns = width
    step = max(1, mono.size // columns)
    for x in range(columns):
        block = mono[x * step:(x + 1) * step]
        if block.size == 0:
            continue
        high = float(np.max(block)) / peak
        low = float(np.min(block)) / peak
        mid = split // 2
        canvas.line(x, mid - int(high * (split // 2 - 6)),
                    x, mid - int(low * (split // 2 - 6)), (90, 200, 240), 0.9)

    # Spectrum: average magnitude over windows, plotted on a log axis.
    if mono.size >= 1024:
        window = np.hanning(2048)
        frames = []
        for start in range(0, max(1, mono.size - 2048), 2048):
            segment = mono[start:start + 2048]
            if segment.size < 2048:
                break
            frames.append(np.abs(np.fft.rfft(segment * window)))
        spectrum = np.mean(frames, axis=0) if frames else np.zeros(1025)
        freqs = np.fft.rfftfreq(2048, 1 / rate)
        usable = (freqs >= 20) & (freqs <= 20000)
        freqs = freqs[usable]
        magnitude = 20 * np.log10(spectrum[usable] + 1e-12)
        top = float(magnitude.max()) if magnitude.size else 0.0
        floor = top - 70.0
        for x in range(width):
            hz = 20.0 * (20000.0 / 20.0) ** (x / max(1, width - 1))
            index = int(np.searchsorted(freqs, hz))
            index = min(max(index, 0), magnitude.size - 1)
            level = float(magnitude[index])
            y = height - int(np.clip((level - floor) / max(1e-6, top - floor), 0, 1)
                             * (height - split - 8))
            canvas.line(x, height - 2, x, y, (240, 170, 70), 0.85)

    for edge in (120, 500, 2000, 8000):
        x = int(width * (np.log(edge / 20.0) / np.log(1000.0)))
        canvas.line(x, split, x, height, (70, 80, 96), 0.7)
    canvas.line(0, split, width, split, (50, 58, 70), 1.0)
    return canvas.save(out)


# -- audition --------------------------------------------------------------


def audition(bridge, path: str, seconds: float = 4.0) -> Dict[str, object]:
    """Drop the sample on a scratch track, solo it by muting the rest, play it."""
    tracks = {row['name']: int(row['index']) for row in bridge.call('tracks')['rows']}
    if '__preview__' not in tracks:
        bridge.call('add_track', name='__preview__')
        tracks = {row['name']: int(row['index'])
                  for row in bridge.call('tracks')['rows']}
    scratch = tracks['__preview__']

    bridge.call('clear_items', track=scratch)
    inserted = bridge.call('add_media', track=scratch, path=path, position=0)
    if not inserted.get('ok'):
        return {'ok': False, 'error': inserted.get('error')}

    muted = []
    for index in range(len(tracks)):
        if index != scratch:
            bridge.call('set_track', track=index, mute=True)
            muted.append(index)
    bridge.call('transport', action='seek', beat=0)
    bridge.call('transport', action='play')
    time.sleep(seconds)
    bridge.call('transport', action='stop')
    bridge.call('clear_items', track=scratch)
    for index in muted:
        bridge.call('set_track', track=index, mute=False)
    return {'ok': True, 'played_seconds': seconds, 'track': scratch}


def list_samples(directory: str, pattern: str = '', limit: int = 40) -> List[dict]:
    """Measured listing of the audio files in a directory."""
    root = Path(directory)
    if not root.exists():
        return []
    needle = pattern.lower()
    out: List[dict] = []
    for path in sorted(root.rglob('*')):
        if path.suffix.lower() not in AUDIO_SUFFIXES:
            continue
        if needle and needle not in path.name.lower():
            continue
        report = describe(str(path))
        payload = report.to_dict()
        payload['name'] = path.name
        payload['size_kb'] = round(path.stat().st_size / 1024)
        out.append(payload)
        if len(out) >= limit:
            break
    return out
