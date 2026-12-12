---
name: measured-mix-production
description: Measurement-driven music production and mixing for any genre — group parts into buses and balance them by measured RMS instead of peak, humanise MIDI so it stops sounding stiff, choose samples by measured properties and align their transients, build transitions backwards from the landing point, and verify every claim with a render (band balance, loudness, crest) rather than trusting meters or taste. Use when producing, arranging, mixing or mastering music in any style; when a mix sounds bass-heavy, muddy, thin, harsh, pumping, flat or cheap; when layering or doubling parts; when picking sounds out of a sample library; when transitions or section changes feel weak; or when scripting a DAW (REAPER first) to do any of it headlessly.
allowed-tools:
  - "Bash"
  - "Read"
  - "Write"
  - "Edit"
  - "web_search"
  - "web_fetch"
---

# Measured Mix Production

A working method for producing and mixing music in **any genre**, built around one
rule: **a claim about sound is only allowed to exist as a measurement.** "The bed is
too loud", "the bass is muddy", "this sounds cheap" are all testable statements;
this skill turns them into numbers, changes one thing, and measures again.

Genre is an input, not an assumption: the *targets* differ (a string quartet and a
breakcore track are mixed to different balances and different dynamics), but the
*procedure* is the same — establish the target from a reference, measure, correct,
re-measure.

## The five laws

1. **Measure before touching anything, and after every change.** A render plus a
   spectrum carries information that a fader cannot. Meters alone lie: a peak meter
   says nothing about energy, so a sustained sine and a transient kick at the same
   peak are 15 dB apart in real level.
2. **Balance groups, not tracks.** A fader on one of thirty tracks is not a mix
   decision. Build the buses the arrangement is actually made of, balance *within* a
   bus by track, then balance *between* buses by measured RMS.
3. **Performance beats timbre.** A well-programmed part on an ordinary instrument
   reads as expensive; a perfectly quantised part on a great instrument reads as
   cheap. Humanise before you shop for a better patch.
4. **Layering needs a gate.** Every added layer must answer "where does this layer
   *not* play, and why". A layer present everywhere is just a louder, muddier
   version of one layer.
5. **Transitions are built backwards from their landing point.** Decide the beat the
   next section starts on, work backwards, and make the swell end exactly there. And
   use them sparingly: when every transition has a riser, an impact and a reverse, no
   transition carries information.

## Workflow

### 0. Establish the target (before any mixing)

Pick a reference track in the intended genre. Measure it, don't guess:

- five-band balance (20–120, 120–500, 500–2k, 2k–8k, 8k–20k Hz) as dB shares
- integrated loudness (LUFS), true peak, crest factor
- where its sections sit dynamically (quiet intro vs loud chorus)

Those numbers become the session's targets. Keep the reference's *values*, not its
sounds — copying a balance is legitimate, copying a melody is not.

### 1. Structure first

Mark sections (regions/markers) with the energy level written into the name, and
keep a written section list. Every later decision — which layer plays, where a
transition goes, where to measure — reads from that list. Sections should differ in
more than one dimension (rhythm, density, register, width), not just volume.

### 2. Buses / stems

Group by musical role, not by instrument name:

| typical bus | what it holds |
|---|---|
| rhythm | kick, snare, hats, percussion, one-shot accents |
| bass | sub, bass, low synth |
| harmony | pads, strings, choir, guitars |
| lead / keys | piano, lead synth, arpeggio |
| atmosphere / fx | beds, field recordings, risers, impacts |
| drums-adjacent | taiko, gong, metallic hits (percussive, but often wide) |

Two ways to group, both valid:

- **Folder** — positional; changing groups means reordering tracks.
- **Send + member's master send off** — the member's only path to the master is the
  send. This is what a stem export needs anyway, and it survives reordering.

Route every member through its bus, then never touch a member's fader for
group-level decisions again — that is what the bus fader is for.

### 3. Level: calibrate by RMS, not peak

Peak-based calibration systematically over-boosts sustained parts (pads, sub, beds)
and under-boosts transient parts (drums), because peak ignores duration.

For each bus: solo it, render a representative range, measure RMS (and LUFS), then
move the bus fader by the difference. Two passes converge; one pass does not,
because the first pass changes the balance the second one measures.

Give each bus a target in dBFS RMS that reflects its role, then verify the *sum*
still matches the reference's band balance — the arithmetic of individual targets
does not guarantee the sum.

### 4. Processing per bus

- **Glue compression** on every bus, gentle: ~2:1, threshold where the loud sections
  just engage. Purpose is cohesion, not level.
- **Atmosphere beds** get their own treatment, and this is often what "the bed is
  wrong" means: high-pass so the bed does not compete with the sub, compress hard
  (5:1+ with a short RMS window) so it holds a constant presence instead of swelling
  in the gaps, then sit it well under the music (often −15 dB or more below drums).
  A bed is felt, not heard.
- **Percussive accents** belong on the rhythm bus, not the atmosphere bus: a 6:1
  compressor on the atmos chain flattens every impact that passes through it.
- Order matters. Processing that needs to see the whole group goes on the bus;
  processing that is part of the sound goes on the instrument.

### 5. Performance: humanise

Grid-perfect MIDI is the single most common cause of "cheap". Apply, in this order:

1. **Phrase-level dynamics.** One gain/velocity offset per phrase (4–8 bars).
2. **Contour-following velocity.** Rising intervals crescendo, falling intervals
   release: `v += k * (pitch - previous_pitch)`, with `k` around 0.4–0.6, clamped to
   ±6.
3. **Micro-timing by hand role.** The hand/voice that leads lands slightly early, the
   one that answers slightly late: roughly −4…−8 ms for low/leading parts, +2…+6 ms
   for high/answering parts, plus ±5 ms jitter per note.
4. **Chord spread.** Notes of one chord should not start on the same sample: spread
   them 2–10 ms in playing order.

Verify the result numerically, not by ear alone:

```
velocity standard deviation >= 8   (a flat part sits at 0–2)
notes off the 16th grid >= 60%      (a quantised part sits at 0%)
```

Both are measurable from the generated MIDI. If they fail, the part is still stiff.

### 6. Sound selection and placement

Choose samples by measured properties, never by filename:

- duration, RMS, peak, crest, spectral centroid, five-band share
- onset count → tells a one-shot from a loop without trusting the name
- pitch estimate (YIN) → tells you whether that kick will fight the bass

Placement rules:

- **Align the transient, not the file.** Samples usually start before their attack;
  measure the leading silence (first onset) and skip it with the item's start offset.
  Otherwise a hit placed on a beat sounds late by exactly that amount.
- **Swelling material is exempt.** A reverse cymbal or reverse piano has its peak at
  the end; trimming to the first transient destroys the whole point.
- **Transpose by rendering, not by project token.** Pitch-shift the file offline
  (`asetrate` + `atempo` keeps duration) and place the result. DAW pitch metadata is
  often not portable and some project tokens are silently ignored — a rendered file
  always plays.
- Keep a searchable index of the library (path, duration, rate, then measured
  features on demand). A 100k-file library that cannot be queried by properties does
  not exist.

### 7. Transitions and section changes

Recipes, in order of how much they add per unit of risk:

- **Reverse swell ending on the downbeat** — the most reliable build in music.
- **Riser** — only if it ends exactly on the downbeat; a riser that stops a beat early
  leaves a hole. Prefer one already in the key when available.
- **Impact / downlifter** — at the landing point, where nothing else lands.
- **Gap** — one bar of near-silence before a big drop makes the drop bigger than any
  added sound.
- **Reverb tail reduction before a drop** — makes the drop read as wider by contrast.

Then apply the discipline: at most one or two of these per major transition, and not
on every transition. Different transitions should use different devices.

### 8. Verify, compare, record

Render a representative loud section and measure:

- five-band balance vs the reference
- integrated LUFS, true peak, crest factor
- spectral centroid (brightness sanity check)

Write down the before/after numbers. Numbers in the session log are what make the
next change decidable instead of arguable.

## Diagnosis table

Measure first, then use this to pick a direction. These are starting points, not
laws — the reference track always wins.

| symptom | measurement that confirms it | first move |
|---|---|---|
| muddy, no punch | 20–120 Hz holds >55–60% of power | cut the low source (sub/bed), not the master shelf |
| thin | low band under ~25% | check for a high-pass on the wrong track |
| harsh | 2–8 kHz band sits within 6 dB of the low band | narrow cut 2.5–4 kHz; check cymbal/hat level |
| dull | centroid below the reference by >20% | high shelf, faster attack on pads |
| pumping | crest low, low band moving | reduce bus compression before adding more |
| flat / no dynamics | crest < 6–8 dB on material that should breathe | back off limiting and bus compression |
| clip / distorted peaks | true peak at 0 dBFS or above | limiter ceiling headroom, then re-measure |
| sounds cheap | velocity sd < 5, 0% off-grid, one flat layer | humanise (step 5) and gate the layers (law 4) |
| transitions weak | no gap, transitions on every section | step 7, and remove most of them |

Dynamics targets are genre-dependent; treat these as sanity ranges and verify
against the reference:

| material | crest factor (dB) | integrated LUFS (rough) |
|---|---|---|
| classical / acoustic | 16–24 | −20 … −14 |
| pop / rock | 9–14 | −12 … −9 |
| electronic / club | 6–9 | −9 … −6 |
| dense hybrid (orchestral + electronic) | 10–16 | −14 … −9 |

## DAW automation: hard-won traps

These were found by measuring, and the *pattern* generalises to any DAW scripted
through an API. Each entry says how to check it in a new environment.

1. **Never assume an API function exists.** Probe it and report the surface. A
   function that "should" exist may be absent, and calling it fails silently or
   throws mid-operation.
2. **A pre-FX send from an instrument track carries MIDI, not audio**, because the
   instrument *is* an FX. Check by measuring the bus after routing; if the bus is
   silent while its members meter fine, this is why. Use post-fader sends.
3. **Muting a member to isolate a bus also kills its send.** Mute the other buses.
4. **Items need unique IDs.** A duplicate ID makes the DAW keep its own item and drop
   yours; the item then reports the right position, length and name and plays
   silence. Always verify audibility by measurement, not by reading item properties.
5. **Not every project-file token is valid.** An unknown token raises a load warning
   and is dropped, so eight items landed without the pitch shift they asked for.
   Validate the project after hand-editing (chunk balance, ID uniqueness, missing
   media) and prefer rendering over metadata.
6. **Rendering over an existing file can raise a modal dialog**, which blocks every
   later automated command. Delete the target first.
7. **Envelope/automation writing may be unreliable** on a given build (points that
   write as zero, state chunks that are rejected). Detect it, and fall back to
   project-file editing or to baking the change into the material.
8. **Some things are genuinely not scriptable** (e.g. a compressor's sidechain
   detector switch). Do not fake it: state the limit, and use a visible alternative
   (automation, or a different device) if one exists.

## Delivery

Report with numbers and honesty:

- what changed, with before/after measurements
- what was verified by render vs assumed
- what could not be done and why, with the evidence that it could not
- what is still open

Never report "fixed" for something only observed through an intermediate that could
be lying (item properties, plugin state, an op returning `ok`). The render is the
only witness that counts.

## Concrete commands

`references/reamind-cli.md` has the exact commands for this setup (sample measurement
and preview images, the library index, the bus-mix script, humanisation, aligned
placement, project validation, and the MCP tool map). Everything in it prints
numbers; nothing in it asks you to trust a label.

## Checklist
- [ ] reference track measured, targets written down
- [ ] sections marked, energy per section known
- [ ] buses built, members routed, group-level faders only
- [ ] each bus calibrated by soloed RMS; sum re-measured against reference
- [ ] buses processed (glue; atmosphere high-passed, compressed, sat low)
- [ ] performance humanised: velocity sd ≥ 8, ≥60% off-grid
- [ ] every added layer has a defined absence condition
- [ ] samples chosen by measurement; transients aligned; swells exempt
- [ ] transitions land exactly on downbeats, and are sparse
- [ ] final render measured: bands, LUFS, true peak, crest
- [ ] open items listed with evidence
