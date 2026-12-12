"""Tests for measurement, preview rendering and the library index.

Everything here runs without REAPER: synthetic audio in, features and files out.
The Vital patch test is the interesting one - it cross-checks every parameter
name in the hand-written patches against the parameter list captured from the
plugin, so a typo can never silently do nothing.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from reamind.analysis.long_preview import analyse_long, render_long
from reamind.analysis.preview import (
    _Canvas,
    _png,
    count_onsets,
    describe,
    estimate_pitch,
)

ASSETS = Path(__file__).resolve().parents[1] / 'assets'


def _tone(path: Path, hz: float = 220.0, seconds: float = 2.0,
          rate: int = 44100) -> Path:
    time = np.arange(int(seconds * rate)) / rate
    data = 0.4 * np.sin(2 * np.pi * hz * time)
    stereo = np.stack([data, data], axis=1)
    sf.write(str(path), stereo, rate, subtype='PCM_16')
    return path


def test_png_writer_produces_a_real_png(tmp_path):
    canvas = _Canvas(40, 20, background=(10, 20, 30))
    canvas.rect(4, 4, 12, 12, (200, 100, 50))
    out = tmp_path / 'test.png'
    canvas.save(str(out))
    blob = out.read_bytes()
    assert blob[:8] == b'\x89PNG\r\n\x1a\n'
    # IHDR is the first chunk; width and height are the first two fields.
    width, height = struct.unpack('>II', blob[16:24])
    assert (width, height) == (40, 20)


def test_pitch_of_a_sine_reads_the_sine(tmp_path):
    path = _tone(tmp_path / 'a3.wav', hz=220.0)
    mono, rate = _read(path)
    hz, note, cents = estimate_pitch(mono, rate)
    assert abs(hz - 220.0) < 4.0
    assert note == 'A3'
    assert abs(cents) < 40


def test_pitch_does_not_invent_a_frequency_for_silence(tmp_path):
    path = tmp_path / 'silence.wav'
    sf.write(str(path), np.zeros((44100, 2)), 44100)
    mono, rate = _read(path)
    hz, note, _ = estimate_pitch(mono, rate)
    assert hz == 0.0 and note == ''


def test_onset_count_grows_with_the_number_of_hits(tmp_path):
    rate = 44100
    one_hit = np.zeros((rate, 2))
    one_hit[:2000] = 0.6
    sf.write(str(tmp_path / 'one.wav'), one_hit, rate)
    four = np.zeros((rate, 2))
    for start in (0, 11025, 22050, 33075):
        four[start:start + 1500] = 0.6
    sf.write(str(tmp_path / 'four.wav'), four, rate)
    assert count_onsets(*_read(tmp_path / 'one.wav')) == 1
    assert count_onsets(*_read(tmp_path / 'four.wav')) >= 3


def test_describe_reports_bands_and_level(tmp_path):
    report = describe(str(_tone(tmp_path / 'tone.wav', hz=440.0)))
    assert report.facts.ok
    assert report.facts.duration == pytest.approx(2.0, abs=0.02)
    assert report.facts.peak_db > -20
    assert len(report.facts.bands_db) == 5
    # A 440 Hz sine must put most of its energy in the 120-500 band.
    assert report.facts.bands_db[1] == max(report.facts.bands_db)


def test_long_analysis_reports_duration_and_finds_no_loop_in_noise(tmp_path):
    rate = 22050
    rng = np.random.default_rng(7)
    data = 0.2 * rng.standard_normal((rate * 4, 2))
    path = tmp_path / 'noise.wav'
    sf.write(str(path), data, rate)
    report = analyse_long(str(path), hop_seconds=0.05)
    assert report.ok
    assert report.duration == pytest.approx(4.0, abs=0.05)
    assert report.buckets
    assert report.loop_seconds == 0.0


def test_long_render_writes_a_png(tmp_path):
    path = _tone(tmp_path / 'long.wav', hz=110.0, seconds=3.0)
    out = tmp_path / 'long.png'
    render_long(str(path), str(out), width=200, height=120)
    assert out.read_bytes()[:8] == b'\x89PNG\r\n\x1a\n'


def test_library_scan_find_and_incremental_rescan(tmp_path):
    from reamind.library import Library

    _tone(tmp_path / 'low.wav', hz=80.0, seconds=0.5)
    _tone(tmp_path / 'high.wav', hz=4000.0, seconds=0.5)
    _tone(tmp_path / 'loop.wav', hz=220.0, seconds=6.0)
    db = tmp_path / 'library.db'
    library = Library(str(db))

    result = library.scan(str(tmp_path), workers=2)
    assert result.seen == 3
    assert result.updated == 3

    rescan = library.scan(str(tmp_path), workers=2)
    assert rescan.skipped == 3 and rescan.updated == 0

    long_ones = library.search(min_duration=1.0)
    assert [row['name'] for row in long_ones] == ['loop.wav']

    measured = library.measure([str(tmp_path / 'low.wav'), str(tmp_path / 'high.wav')])
    assert measured == 2
    quiet = library.search(max_centroid=1000.0, deep_only=True)
    assert [row['name'] for row in quiet] == ['low.wav']
    library.close()


def test_vital_patch_names_exist_in_the_captured_parameter_list():
    """Every name a patch writes must be a parameter the plugin actually has."""
    params_file = ASSETS / 'vital_params.json'
    if not params_file.exists():
        pytest.skip('no captured Vital parameter list')
    known = {row['name'] for row in json.loads(params_file.read_text(encoding='utf-8'))}

    from reamind.reaper.vital import PATCHES

    missing = []
    for patch in PATCHES.values():
        for name in patch.settings:
            if name not in known:
                missing.append(f'{patch.name}: {name}')
    assert not missing, f'parameters Vital does not have: {missing}'


def test_duck_points_dip_then_recover():
    from reamind.reaper.ducking import build_duck_points

    points = build_duck_points([0.0, 1.0], depth_db=-6.0, release_beats=0.18,
                               beat_to_seconds=1 / 3)
    assert len(points) == 6
    times = [time for time, _ in points]
    assert times == sorted(times)
    gains = [gain for _, gain in points]
    assert gains[0] == 1.0
    assert 0.45 < gains[1] < 0.55          # -6 dB
    assert gains[2] == 1.0


def _read(path):
    data, rate = sf.read(str(path), always_2d=True)
    return data.mean(axis=1), rate
