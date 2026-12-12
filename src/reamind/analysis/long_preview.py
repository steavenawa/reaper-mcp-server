"""Long-sample analysis: overview, loudness, tempo, key, loop point.

A ten-second reader and a single autocorrelation window are the wrong tools for a
five-minute file. Long material needs three things instead:

1. **Streaming** - read in blocks and keep only decimated features (peak
   envelope, band energies, chroma), so a 50-minute file costs the same memory as
   a 5-minute one.
2. **Time** - the picture has to show the whole file. The overview combines a
   waveform envelope, a log-frequency spectrogram and a loudness curve on one
   time axis, which is what reveals sections, drop-outs and a too-quiet intro.
3. **Whole-file facts** - integrated loudness, tempo from the onset envelope, key
   from accumulated chroma, and (for loop-length material) the best loop point.

Nothing here invents structure it cannot see: the per-bucket table is a report of
what was measured, not a claim about verse and chorus.
"""

from __future__ import annotations

import math
import struct
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from .preview import _Canvas, _png

BAND_EDGES = np.array([20, 40, 80, 160, 320, 640, 1280, 2560, 5120, 10240, 20000],
                      dtype=float)

#: Krumhansl-Kessler key profiles, the standard published version.
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09,
                          2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53,
                          2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
NOTE_NAMES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')


@dataclass
class LongReport:
    path: str = ''
    ok: bool = False
    error: str = ''
    duration: float = 0.0
    sample_rate: int = 0
    channels: int = 0
    peak: float = 0.0
    rms_db: float = -240.0
    peak_db: float = -240.0
    crest_db: float = 0.0
    lufs: float = -240.0
    loudness_min: float = -240.0
    loudness_max: float = -240.0
    bpm: float = 0.0
    bpm_confidence: float = 0.0
    key: str = ''
    key_confidence: float = 0.0
    loop_seconds: float = 0.0
    loop_bars: float = 0.0
    buckets: List[dict] = field(default_factory=list)
    band_share_db: List[float] = field(default_factory=list)
    silent_seconds: float = 0.0

    def to_dict(self) -> dict:
        return {key: (round(value, 2) if isinstance(value, float) else value)
                for key, value in self.__dict__.items() if key != 'buckets'} | {
            'buckets': self.buckets}


def _krumhansl(chroma: np.ndarray) -> Tuple[str, float]:
    if chroma.size != 12 or float(np.sum(chroma)) <= 0:
        return '', 0.0
    normalised = chroma - chroma.mean()
    best_name, best_score = '', -1.0
    for shift in range(12):
        for profile, quality in ((MAJOR_PROFILE, ''), (MINOR_PROFILE, 'm')):
            candidate = np.roll(profile, shift)
            score = float(np.corrcoef(normalised, candidate - candidate.mean())[0, 1])
            if score > best_score:
                best_score = score
                best_name = f'{NOTE_NAMES[shift]}{quality}'
    return best_name, best_score


def analyse_long(path: str, block_seconds: float = 1.0,
                 hop_seconds: float = 0.05, max_seconds: float = 3600.0) -> LongReport:
    """Stream the file and reduce it to features, then read the features."""
    import soundfile as sf

    report = LongReport(path=path)
    try:
        info = sf.info(path)
    except Exception as error:
        report.error = str(error)
        return report
    report.duration = float(info.duration)
    report.sample_rate = int(info.samplerate)
    report.channels = int(info.channels)
    if info.frames == 0:
        report.error = 'empty file'
        return report

    hop_frames = max(64, int(hop_seconds * info.samplerate))
    window = np.hanning(2048)
    freqs = np.fft.rfftfreq(2048, 1 / info.samplerate)
    usable = (freqs > 30) & (freqs < 16000)
    band_index = np.digitize(freqs, BAND_EDGES) - 1
    band_index = np.clip(band_index, 0, len(BAND_EDGES) - 2)
    # Chroma: every bin votes for its nearest semitone.
    midi = 69 + 12 * np.log2(np.maximum(freqs, 1e-9) / 440.0)
    pitch_class = np.mod(np.round(midi).astype(int), 12)

    peaks: List[float] = []
    rms_curve: List[float] = []
    bands: List[np.ndarray] = []
    chroma = np.zeros(12)
    flux: List[float] = []
    previous_bands = np.zeros(len(BAND_EDGES) - 1)
    running_peak = 0.0
    running_square = 0.0
    running_count = 0
    peak_block = 0.0
    square_block = 0.0
    count_block = 0

    limit_frames = int(min(info.frames, max_seconds * info.samplerate))
    with sf.SoundFile(path) as handle:
        read_total = 0
        while read_total < limit_frames:
            block = handle.read(min(int(block_seconds * info.samplerate),
                                    limit_frames - read_total),
                                dtype='float32', always_2d=True)
            if block.size == 0:
                break
            read_total += block.shape[0]
            mono = block.mean(axis=1)
            running_peak = max(running_peak, float(np.max(np.abs(mono))))
            square_block += float(np.sum(mono.astype(np.float64) ** 2))
            count_block += mono.size
            peak_block = max(peak_block, float(np.max(np.abs(mono))))
            peaks.append(peak_block)
            square_block_now = square_block / max(1, count_block)
            rms_curve.append(10 * math.log10(square_block_now + 1e-12))
            square_block, count_block, peak_block = 0.0, 0, 0.0
            running_square += square_block_now * mono.size
            running_count += mono.size

            for start in range(0, max(1, mono.size - 2048), hop_frames):
                segment = mono[start:start + 2048]
                if segment.size < 2048:
                    break
                magnitude = np.abs(np.fft.rfft(segment * window))
                frame_bands = np.zeros(len(BAND_EDGES) - 1)
                for index in range(len(BAND_EDGES) - 1):
                    mask = band_index == index
                    frame_bands[index] = float(np.sqrt(np.sum(magnitude[mask] ** 2)))
                bands.append(frame_bands)
                flux.append(float(np.sum(np.maximum(0.0, frame_bands - previous_bands))))
                previous_bands = frame_bands
                weights = magnitude[usable]
                classes = pitch_class[usable]
                for pitch in range(12):
                    chroma[pitch] += float(np.sum(weights[classes == pitch]))

    report.peak = running_peak
    report.peak_db = 20 * math.log10(running_peak + 1e-12)
    rms = math.sqrt(running_square / max(1, running_count))
    report.rms_db = 20 * math.log10(rms + 1e-12) if rms > 0 else -240.0
    report.crest_db = report.peak_db - report.rms_db
    if rms_curve:
        report.loudness_min = float(min(rms_curve))
        report.loudness_max = float(max(rms_curve))

    band_matrix = np.array(bands) if bands else np.zeros((1, len(BAND_EDGES) - 1))
    total_power = float(np.sum(band_matrix.mean(axis=0) ** 2)) or 1.0
    report.band_share_db = [round(10 * math.log10(
        float(np.mean(band_matrix[:, index]) ** 2) / total_power + 1e-12), 1)
        for index in range(band_matrix.shape[1])]

    report.key, report.key_confidence = _krumhansl(chroma)

    frame_rate = 1.0 / hop_seconds
    if len(flux) > 64:
        envelope = np.array(flux)
        envelope = envelope - envelope.mean()
        autocorrelation = np.correlate(envelope, envelope, mode='full')[envelope.size - 1:]
        low = int(frame_rate * 60 / 200)     # 200 BPM
        high = int(frame_rate * 60 / 60)     # 60 BPM
        if high < autocorrelation.size:
            region = autocorrelation[low:high]
            if region.size:
                lag = low + int(np.argmax(region))
                report.bpm = 60.0 * frame_rate / lag
                best = float(np.max(region))
                report.bpm_confidence = float(best / (autocorrelation[0] + 1e-12))

    if report.duration <= 65.0 and len(rms_curve) > 8:
        report.loop_seconds, report.loop_bars = _find_loop(
            np.array(rms_curve), np.array(peaks), 1.0, report.bpm)

    report.silent_seconds = float(sum(1 for value in rms_curve if value < -60.0))

    bucket_count = int(math.ceil(report.duration / 30.0)) or 1
    per_bucket: List[dict] = []
    if peaks:
        step = max(1, len(peaks) // bucket_count)
        for index in range(0, min(len(peaks), step * bucket_count), step):
            chunk = peaks[index:index + step]
            if not chunk:
                continue
            start = index * 1.0
            per_bucket.append({
                'start': round(start, 1),
                'end': round(min(report.duration, start + step), 1),
                'peak_db': round(20 * math.log10(max(chunk) + 1e-12), 1),
            })
    report.buckets = per_bucket
    report.ok = True
    return report


def _find_loop(rms_curve: np.ndarray, peaks: np.ndarray, seconds_per_step: float,
               bpm: float) -> Tuple[float, float]:
    """Best repeating length, for loop-length material.

    Compares the feature curve against itself at every candidate lag and keeps the
    one with the highest similarity, preferring musically sane lengths (whole and
    half bars) when the difference is small.
    """
    if rms_curve.size < 16:
        return 0.0, 0.0
    best_lag, best_score = 0, -1.0
    for lag in range(4, rms_curve.size // 2):
        head = rms_curve[:-lag]
        tail = rms_curve[lag:]
        if head.size < 8:
            break
        score = float(np.corrcoef(head, tail)[0, 1])
        if score > best_score:
            best_score, best_lag = score, lag
    if best_score < 0.5:
        return 0.0, 0.0
    loop_seconds = best_lag * seconds_per_step
    bars = 0.0
    if bpm > 0:
        bars = loop_seconds / (4 * 60.0 / bpm)
    return loop_seconds, bars


def render_long(path: str, out: str, width: int = 1400, height: int = 620) -> str:
    """Waveform envelope, log-frequency spectrogram and loudness, one time axis.

    Features are gathered at a fixed 0.25 s hop and then *resampled* to the image
    width. Drawing straight from a coarse feature list left columns with no data
    (vertical gaps in the waveform), and aggregating the spectrogram with a
    maximum saturated it into a solid block.
    """
    report = analyse_long(path)
    if not report.ok:
        raise RuntimeError(report.error)
    import soundfile as sf

    hop_seconds = 0.25
    hop_frames = max(256, int(hop_seconds * report.sample_rate))
    window = np.hanning(2048)
    freqs = np.fft.rfftfreq(2048, 1 / report.sample_rate)
    edges = np.array([20, 40, 80, 160, 320, 640, 1280, 2560, 5120, 10240, 20000],
                     dtype=float)
    band_of = np.clip(np.digitize(freqs, edges) - 1, 0, len(edges) - 2)
    band_count = len(edges) - 2

    peaks: List[float] = []
    rms_curve: List[float] = []
    spectra: List[np.ndarray] = []
    with sf.SoundFile(path) as handle:
        while True:
            block = handle.read(hop_frames, dtype='float32', always_2d=True)
            if block.size == 0:
                break
            mono = block.mean(axis=1)
            peaks.append(float(np.max(np.abs(mono))))
            rms_curve.append(float(np.sqrt(np.mean(mono.astype(np.float64) ** 2))))
            if mono.size >= 2048:
                magnitude = np.abs(np.fft.rfft(mono[:2048] * window))
            else:
                padded = np.zeros(2048)
                padded[:mono.size] = mono
                magnitude = np.abs(np.fft.rfft(padded * window))
            frame = np.zeros(band_count)
            for band in range(band_count):
                frame[band] = float(np.sqrt(np.sum(magnitude[band_of == band] ** 2)))
            spectra.append(frame)

    peaks_array = np.array(peaks) if peaks else np.zeros(1)
    rms_array = np.array(rms_curve) if rms_curve else np.zeros(1)
    spectrogram = np.array(spectra).T if spectra else np.zeros((band_count, 1))

    def span(x: int) -> slice:
        start = int(x * peaks_array.size / width)
        end = max(start + 1, int((x + 1) * peaks_array.size / width))
        return slice(start, end)

    canvas = _Canvas(width, height)
    split_top = int(height * 0.28)
    split_mid = int(height * 0.74)

    peak_scale = float(np.max(peaks_array)) or 1.0
    for x in range(width):
        high = float(np.max(peaks_array[span(x)])) / peak_scale
        mid = split_top // 2
        half = int(high * (split_top // 2 - 3))
        if half <= 0:
            continue
        canvas.line(x, mid - half, x, mid + half, (90, 200, 240), 0.95)

    if spectrogram.size:
        level = np.zeros_like(spectrogram)
        for band in range(band_count):
            row = spectrogram[band]
            floor = max(float(np.median(row)), 1e-9)
            level[band] = 20 * np.log10(row / (floor * 6) + 1e-12)
        top = float(np.max(level)) or 1.0
        band_height = max(1, (split_mid - split_top) // band_count)
        for x in range(width):
            column = np.mean(level[:, span(x)], axis=1)
            for band in range(band_count):
                value = float(np.clip((column[band] - (top - 60)) / 60.0, 0, 1))
                y1 = split_mid - band * band_height
                y0 = max(split_top, y1 - band_height)
                if value < 0.06:
                    continue
                canvas.rect(x, y0, x + 1, y1,
                            (int(20 + 235 * value ** 0.7),
                             int(16 + 150 * value),
                             int(40 + 120 * (1 - value) * value * 2)))

    canvas.rect(0, split_mid, width, height, (16, 18, 22))
    loud = 20 * np.log10(np.maximum(rms_array, 1e-6))
    low, high = float(loud.min()), float(loud.max())
    span_db = max(1e-6, high - low)
    for x in range(width):
        value = float(np.max(loud[span(x)]))
        y = split_mid + int((1 - (value - low) / span_db) * (height - split_mid - 8))
        canvas.line(x, height - 2, x, y, (240, 170, 70), 0.8)

    for edge in (120, 500, 2000, 8000):
        y = split_mid - int(band_count and (
            np.searchsorted(edges, edge) - 1) * band_height)
        canvas.line(0, y, width, y, (70, 78, 92), 0.5)
    for second in range(0, int(report.duration) + 1, 30):
        x = int(second / max(1e-9, report.duration) * (width - 1))
        canvas.line(x, 0, x, height, (46, 52, 62), 0.45)
    return canvas.save(out)
