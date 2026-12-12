"""Speed budget, enforced.

"Fast enough to sit inside a creative loop" is a requirement, not a vibe, so it
is written down as numbers and asserted here. Run:

    python scripts/bench.py            # synthetic + any local sample projects
    python scripts/bench.py --strict   # exit non-zero if a budget is missed

Budgets were set from measurements on a mid-range Windows machine with
REAPER 7.86, then rounded up ~1.5x so ordinary CI noise does not fail the build
while a real regression still does.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path
from typing import Callable, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tests'))

import fixtures as F  # noqa: E402

from reamind.analysis.engine import analyse  # noqa: E402
from reamind.core.create import save_new_project  # noqa: E402
from reamind.core.load import load_project  # noqa: E402
from reamind.core.model import Note, Part, Project, TempoMap, Track  # noqa: E402
from reamind.critic import feedback  # noqa: E402

#: (name, budget in milliseconds)
BUDGETS = {
    'parse_small': 60.0,      # ~0.5 MB project
    'parse_large': 250.0,     # ~8 MB project
    'analyse_small': 80.0,    # a few hundred notes
    'analyse_dense': 400.0,   # 5 tracks x 2000 notes
    'preview': 700.0,         # one edit, measured on a clone
    'create': 40.0,
}


def synth_project(tracks: int = 5, notes_per_track: int = 2000) -> Project:
    project = Project(name='synthetic', tempo_map=TempoMap([(0.0, 128.0)]),
                      time_signature=(4, 4))
    for index in range(tracks):
        track = Track(index=index, name=f'Track {index}')
        base = 36 + index * 12
        notes = [Note(start=step * 0.25,
                      duration=0.2,
                      pitch=base + (step % 12),
                      velocity=70 + (step % 30))
                 for step in range(notes_per_track)]
        track.parts = [Part(name='p', kind='midi', start_beat=0.0,
                            length_beats=notes_per_track * 0.25, notes=notes)]
        project.tracks.append(track)
    return project


def measure(fn: Callable[[], object], repeats: int = 5) -> float:
    """Median wall time in milliseconds."""
    samples: List[float] = []
    for _ in range(repeats):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000.0)
    return statistics.median(samples)


def main(strict: bool = False) -> int:
    failures: List[str] = []
    workdir = ROOT / '.cache'
    workdir.mkdir(parents=True, exist_ok=True)

    small = F.progression_project()
    dense = synth_project()
    small_path = str(workdir / 'bench_small.rpp')
    save_new_project(small, small_path)
    dense_path = str(workdir / 'bench_dense.rpp')
    save_new_project(dense, dense_path)

    # Warm up numpy/scipy so the first measurement is not interpreter cost.
    analyse(F.progression_project())
    load_project(small_path)

    rows: List[Tuple[str, str, float, float, bool]] = []

    def record(name: str, label: str, value: float) -> None:
        budget = BUDGETS.get(name, 0.0)
        ok = value <= budget
        rows.append((name, label, value, budget, ok))
        if not ok:
            failures.append(f'{name}: {value:.1f} ms > {budget:.0f} ms')

    record('parse_small', f'small rpp ({Path(small_path).stat().st_size / 1024:.0f} KB)',
           measure(lambda: load_project(small_path)))
    record('parse_large', f'dense rpp ({Path(dense_path).stat().st_size / 1e6:.1f} MB, '
           f'{dense.note_count} notes)', measure(lambda: load_project(dense_path), 3))
    record('analyse_small', f'{small.note_count} notes',
           measure(lambda: analyse(F.progression_project()), 5))
    record('analyse_dense', f'{dense.note_count} notes over {len(dense.tracks)} tracks',
           measure(lambda: analyse(synth_project()), 3))
    record('preview', 'preview one octave edit',
           measure(lambda: feedback.preview(dense, [
               {'kind': 'octave', 'params': {'track': 1, 'octaves': -1}}]), 3))
    record('create', 'write a fresh .rpp',
           measure(lambda: save_new_project(small, str(workdir / 'bench_out.rpp'))))

    print(f'{"what":<44}{"median":>10}{"budget":>10}  verdict')
    print('-' * 76)
    for name, label, value, budget, ok in rows:
        print(f'{name + " - " + label:<44}{value:>9.1f}ms{budget:>9.0f}ms  '
              f'{"ok" if ok else "OVER"}')

    # Real projects, if the machine has any: reported, not asserted, because
    # their size is not under our control.
    sample_dir = Path(r'D:\DOCU\REAPER Media')
    if sample_dir.exists():
        projects = sorted(sample_dir.glob('*.rpp'))[:3]
        if projects:
            print('\nlocal samples (informational):')
            for path in projects:
                load_ms = measure(lambda: load_project(str(path)), 3)
                project, _ = load_project(str(path))
                analyse_ms = measure(lambda: analyse(project), 3)
                print(f'  {project.name[:20]:<22}{path.stat().st_size / 1e6:>6.2f} MB'
                      f'{project.note_count:>8} notes'
                      f'  parse {load_ms:>6.0f} ms  analyse {analyse_ms:>6.0f} ms')

    if failures:
        print('\nBUDGETS MISSED:')
        for failure in failures:
            print(' ', failure)
        return 1 if strict else 0
    print('\nall budgets met')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--strict', action='store_true')
    raise SystemExit(main(strict=parser.parse_args().strict))
