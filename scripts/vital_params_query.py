"""Query the cached Vital parameter map without touching REAPER."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
data = json.loads((ROOT / 'assets' / 'vital_params.json').read_text(encoding='utf-8'))

needles = sys.argv[1:] or ['osc 1', 'env 1', 'reverb', 'unison', 'voices',
                           'poly', 'pitch', 'transpose', 'osc 2']
for row in data:
    name = row['name'].lower()
    if any(needle in name for needle in needles):
        print(f"{row['param']:>5} {row['name'][:38]:<40} "
              f"n={row['normalized']:<7} {row['formatted'][:20]}")
