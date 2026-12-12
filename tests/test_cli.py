"""CLI wiring: every subcommand must run and print something sane."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fixtures as F  # noqa: E402

from reamind.cli import main  # noqa: E402
from reamind.core.create import save_new_project  # noqa: E402


def _write(tmp_path: Path, name: str = 'cli.rpp') -> str:
    path = tmp_path / name
    save_new_project(F.progression_project(), str(path))
    return str(path)


def test_demo_runs(capsys) -> None:
    assert main(['demo']) == 0
    out = capsys.readouterr().out
    assert 'project:' in out
    assert 'diagnostics:' in out


def test_analyze_prints_brief(capsys, tmp_path) -> None:
    assert main(['analyze', _write(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert 'BPM' in out and 'key:' in out and 'timing:' in out


def test_analyze_json(capsys, tmp_path) -> None:
    assert main(['analyze', '--json', _write(tmp_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload['ok'] is True
    assert 'style' in payload and 'harmony' in payload
    assert payload['elapsed_ms'] >= 0


def test_critique_json(capsys, tmp_path) -> None:
    path = tmp_path / 'h.rpp'
    save_new_project(F.holey_project(), str(path))
    assert main(['critique', '--json', str(path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert any(finding['code'] == 'ARR.HOLE' for finding in payload['findings'])


def test_preview_reports_improvement(capsys, tmp_path) -> None:
    path = tmp_path / 'c.rpp'
    save_new_project(F.collision_project(), str(path))
    ops = json.dumps([{'kind': 'octave', 'params': {'track': 1, 'octaves': -1}}])
    assert main(['preview', str(path), '--ops', ops]) == 0
    out = capsys.readouterr().out
    assert 'penalty' in out and 'major_collisions' in out


def test_apply_writes_a_new_file(capsys, tmp_path) -> None:
    path = _write(tmp_path)
    out_path = tmp_path / 'applied.rpp'
    ops = json.dumps([{'kind': 'transpose', 'params': {'track': 0, 'semitones': 2}}])
    assert main(['apply', path, '--ops', ops, '--out', str(out_path)]) == 0
    assert out_path.exists()
    assert 'saved' in capsys.readouterr().out


def test_bench_runs_on_fixture(capsys, tmp_path) -> None:
    assert main(['bench', _write(tmp_path)]) == 0
    assert 'analyse' in capsys.readouterr().out


def test_version(capsys) -> None:
    # argparse handles --version itself and exits 0.
    import pytest

    with pytest.raises(SystemExit) as exit_info:
        main(['--version'])
    assert exit_info.value.code == 0
    assert 'reamind' in capsys.readouterr().out
