"""Hunt the sample library for material the arrangement is missing.

The piece currently holds piano, Vital pads, synth bass and drum one-shots. What
it lacks is *real recorded texture*: a bed for the intro and epilogue, and
something vocal or metallic for the climax. So the search is by musical role, not
by filename: long non-looping material for beds, bright short material for
accents, and anything the packs call choir/voice/texture/forest.

Candidates are deep-measured (level, centroid, pitch, onsets) before being
trusted, because a filename is a claim and the measurement is the fact.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from reamind.library import Library  # noqa: E402

ROLES = {
    'bed': dict(min_duration=20.0, order='duration', limit=8),
    'texture': dict(name='texture', limit=6),
    'choir': dict(name='choir', limit=6),
    'voice': dict(name='vocal', limit=6),
    'forest': dict(name='forest', limit=5),
    'rain': dict(name='rain', limit=5),
    'taiko': dict(name='taiko', limit=5),
    'gong': dict(name='gong', limit=5),
    'metal': dict(name='metal', limit=6),
    'bell': dict(name='bell', limit=6),
    'piano': dict(name='piano', limit=6),
    'string': dict(name='string', limit=6),
}


def main() -> int:
    library = Library()
    found = {}
    for role, query in ROLES.items():
        rows = library.search(**query)
        found[role] = rows
        print(f'\n{role} ({len(rows)}):')
        for row in rows[:6]:
            print(f"  {row['duration']:7.2f}s  {row['name'][:52]:<54} {row['pack'][:22]}")

    # Deep-measure the most promising candidates: long beds and the vocal/texture
    # matches, which are the ones that would actually be placed in the piece.
    picks = []
    for role in ('bed', 'texture', 'choir', 'voice', 'forest'):
        picks.extend(row['path'] for row in found.get(role, [])[:3])
    picks = list(dict.fromkeys(picks))
    print(f'\nmeasuring {len(picks)} candidates ...')
    library.measure(picks)
    rows = library.search(deep_only=True, limit=400)
    measured = {row['path']: row for row in rows}
    print(f'\n{"dur":>7} {"rms":>6} {"centroid":>9} {"note":>6} {"onsets":>7}  name')
    for path in picks:
        row = measured.get(path)
        if not row:
            continue
        print(f"{row['duration']:>7.2f} {(row['rms_db'] or 0):>6.1f}"
              f" {(row['centroid_hz'] or 0):>9.0f} {(row['note'] or '-'):>6}"
              f" {(row['onsets'] or 0):>7}  {row['name'][:48]}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
