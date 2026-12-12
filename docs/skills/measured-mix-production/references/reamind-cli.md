# Concrete commands (this machine: reamind on REAPER)

The method is DAW-agnostic; these are the commands that implement it here. Every
one of them prints numbers, which is the point.

## Measure a file or a sample

```bash
reamind sample "path/to/sample.wav"                  # duration, level, crest, bands, pitch, onsets
reamind sample "path/to/sample.wav" --png out.png    # + waveform & log-frequency spectrum
reamind sample "path/to/sample.wav" --play           # audition through REAPER on a scratch track
reamind sample "path/to/dir" --filter kick --limit 10  # measured listing of a folder
```

Long material (loops, beds, whole tracks) uses the streaming analyser:

```python
from reamind.analysis.long_preview import analyse_long, render_long
report = analyse_long(path)      # duration, LUFS range, bpm, key, loop length, 30s buckets
render_long(path, 'out.png')     # waveform + spectrogram + loudness on one time axis
```

## Sample library

```bash
reamind library scan F:/packs                 # tier 1: metadata only, incremental
reamind library find --min-duration 20 --limit 10
reamind library find --name choir --limit 6
reamind library measure --name choir          # tier 2: level, centroid, pitch, tempo
reamind library stats
```

Rules that came out of using it:

- one-shots vs loops is decided by onset count, not by filename
- a kick whose estimated pitch fights the bass will fight the bass
- `_FLAT`-style mirror folders produce duplicates; search de-duplicates by
  (name, duration)

## Bus mix (the core of the method)

```bash
python scripts/bus_mix.py --passes 2
```

Builds the buses, routes members with post-fader sends (member master send off),
adds per-bus processing, then for each bus: solo → render → measure RMS → move the
fader by the difference. Two passes converge.

Atmos chain used here: high-pass 70 Hz, low shelf −3 dB at 140 Hz, compression 6:1
(threshold −34 dB, 5 ms attack, 320 ms release, 30 ms RMS), sitting ~18 dB below
the drums. A bed should be felt, not heard.

## Humanise a generated part

```python
from scripts.make_artcore_long import humanize_piano
humanize_piano(notes)   # phrase level, contour velocity, hand micro-timing
```

Verify:

```
velocity sd >= 8      (flat parts sit at 0-2)
>= 60% off the 16th grid   (quantised parts sit at 0%)
```

## Place samples with alignment

```bash
python scripts/apply_library_material.py     # resolves paths via the library, aligns transients
```

Under the hood: `reamind.core.audio_items.add_item(...)` writes the item into the
project file. Two facts that cost real time:

- **item IID must be unique** — a duplicate makes the DAW keep its own item and drop
  yours; the item then reports correct position/length/volume and plays silence
- **`PITCH` is not a valid project token** — transposition is rendered instead
  (`reamind.core.audio_items.transpose`, ffmpeg `asetrate` + `atempo`)

Swells (reverse cymbal, reverse piano, riser) must not be transient-trimmed: their
shape is the content.

## Verify the whole thing

```bash
python scripts/validate_project.py      # chunk balance, ID uniqueness, missing media
python scripts/drop_missing_items.py    # remove items whose media is gone
python scripts/repair_tracks.py --track Piano   # drop audio items from a MIDI part's track
```

Render + analyse a representative range:

```python
bridge.call('render_region', start=384, end=392, path='.cache/check.wav')
facts = analyse_file('.cache/check.wav')      # rms, peak, crest, centroid, 5 bands
```

## MCP tools (when driving from an agent)

| tool | use |
|---|---|
| `analyze`, `critique`, `measure` | score the project's harmony/rhythm/style |
| `preview_edits`, `apply_edits` | try an edit on a clone, then commit it |
| `plugins`, `plugin_params`, `plugin_set_text`, `plugin_set_label` | program any instrument/effect by displayed value |
| `samples`, `sample_preview` | measure / draw / audition a file |
| `library_find`, `library_measure`, `library_scan` | query the sample index |
| `reaper_*` | transport, tracks, markers, render, save |
