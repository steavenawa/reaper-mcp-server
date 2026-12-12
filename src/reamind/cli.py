"""``reamind`` - the command line.

Everything the MCP server exposes is reachable here, because the two audiences
are the same person: a model driving tools, and a human who wants to see what the
tools would say. The CLI is the debugging surface, so it prints prose by default
and JSON with ``--json``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__


def _print(value: Any) -> None:
    print(value if isinstance(value, str) else json.dumps(value, indent=2,
                                                          ensure_ascii=False))


def cmd_analyze(args) -> int:
    from .analysis.engine import analyse
    from .core.load import load_project

    project, _doc = load_project(args.project)
    started = time.perf_counter()
    analysis = analyse(project)
    elapsed = (time.perf_counter() - started) * 1000.0

    if args.json:
        payload = analysis.to_dict()
        payload['ok'] = True
        payload['elapsed_ms'] = round(elapsed, 1)
        _print(payload)
        return 0

    print(analysis.brief())
    print()
    print(f'chords ({len(analysis.chords)}):')
    for chord in analysis.chords[: (args.chords or 24)]:
        bar, beat = project.bar_beat(chord.start)
        print(f'  bar {bar:>3} beat {beat + 1:>4.1f}  {chord.label:<10} '
              f'{chord.duration:>5.2f} beats  conf {chord.confidence:.2f}')
    print()
    print('timing:', {name: round(value, 1) for name, value in analysis.timing_ms.items()},
          f'(end to end {elapsed:.1f} ms)')
    return 0


def cmd_critique(args) -> int:
    from .analysis.engine import analyse
    from .core.load import load_project
    from .critic import feedback

    project, _doc = load_project(args.project)
    analysis = analyse(project)
    findings = feedback.suggest(analysis, project, limit=args.limit)

    if args.json:
        _print({'ok': True, 'findings': findings})
        return 0

    if not findings:
        print('nothing measurably off.')
        return 0
    for finding in findings:
        print(f"[{finding['severity']:>8}] {finding['code']}  {finding['title']}")
        print(f"           {finding['detail']}")
        for fix in finding.get('fixes', []):
            print(f"           -> {fix['label']}  (risk {fix['risk']})")
            if args.verbose:
                print(f"              ops: {json.dumps(fix['ops'], ensure_ascii=False)}")
        print()
    print('These are options. Preview one with:')
    print('  reamind preview <project.rpp> --ops \'[{"kind": "...", "params": {...}}]\'')
    return 0


def cmd_preview(args) -> int:
    from .analysis.engine import analyse
    from .core.load import load_project
    from .critic import feedback

    project, _doc = load_project(args.project)
    ops = json.loads(args.ops)
    result = feedback.preview(project, ops)
    if args.json:
        _print(result.to_dict())
        return 0
    print(f"penalty {result.penalty_before:.4f} -> {result.penalty_after:.4f} "
          f"(improvement {result.improvement:+.4f})")
    changed = {name: value for name, value in result.deltas.items()
               if abs(value) > 1e-6}
    if changed:
        print('changed metrics:')
        for name, value in sorted(changed.items(), key=lambda item: -abs(item[1])):
            print(f'  {name:<24} {value:+.4f}')
    for warning in result.warnings:
        print('warning:', warning)
    print(f'touched: {result.touched}')
    return 0


def cmd_apply(args) -> int:
    from .core.load import load_project
    from .core.writer import save_project
    from .critic import feedback

    project, doc = load_project(args.project)
    ops = json.loads(args.ops)
    feedback.commit(project, ops)
    out = args.out or args.project
    info = save_project(project, doc, out)
    if args.json:
        _print({'ok': True, **info})
        return 0
    print(f'saved {info["saved"]} ({info["bytes"]} bytes); '
          f'tracks written: {info["tracks_written"]}')
    return 0


def cmd_bench(args) -> int:
    from .analysis.engine import analyse
    from .core.load import load_project

    paths = args.projects
    if not paths:
        paths = sorted(str(path) for path in
                       Path(r'D:\DOCU\REAPER Media').glob('*.rpp'))[:4] \
            if Path(r'D:\DOCU\REAPER Media').exists() else []
    if not paths:
        print('no projects given and no sample directory found')
        return 2

    print(f'{"project":<24}{"size":>9}{"parse":>9}{"notes":>9}{"analyse":>10}{"chords":>8}')
    for path in paths:
        size = Path(path).stat().st_size / 1e6
        load_started = time.perf_counter()
        project, _doc = load_project(path)
        load_ms = (time.perf_counter() - load_started) * 1000.0
        analyse_started = time.perf_counter()
        analysis = analyse(project)
        analyse_ms = (time.perf_counter() - analyse_started) * 1000.0
        print(f'{project.name[:23]:<24}{size:>8.2f}M{load_ms:>8.0f}ms'
              f'{project.note_count:>9}{analyse_ms:>9.0f}ms{len(analysis.chords):>8}')
    return 0


def cmd_reaper(args) -> int:
    from .reaper import live
    from .reaper.bridge import Bridge

    if args.action == 'start':
        _print(live.start_bridge(project=args.project, inject=args.inject))
        return 0
    if args.action == 'stop':
        bridge = Bridge(timeout=2.0)
        try:
            bridge.call('quit', timeout=1.0)
            print('quit requested through the bridge')
        except Exception as error:
            print('could not quit through the bridge:', error)
        return 0
    if args.action == 'status':
        bridge = Bridge()
        status = bridge.status
        if not status.alive:
            print('bridge: not running (start it with `reamind reaper start`)')
            return 1
        print(f'bridge alive: REAPER {status.version}, project {status.project!r}, '
              f'{status.tracks} tracks, {status.tempo:g} BPM, '
              f'{"playing" if status.playing else "stopped"}')
        print('latency:', bridge.latency_stats() or '(no samples yet)')
        return 0
    if args.action == 'sync':
        from .session import get_session

        bridge = Bridge()
        snap = live.snapshot(bridge)
        get_session().adopt(snap.project, 'reaper sync')
        print(json.dumps(snap.to_dict(), indent=2, ensure_ascii=False))
        return 0
    if args.action == 'demo':
        return _reaper_demo(args)
    return 2


def _reaper_demo(args) -> int:
    """Write a small idea into REAPER so there is something to analyse."""
    from .core.create import save_new_project
    from .core.model import Note, Part, Project, TempoMap, Track
    from .reaper import live
    from .reaper.bridge import Bridge

    project = Project(name='ReaMind demo', tempo_map=TempoMap([(0.0, 100.0)]),
                      time_signature=(4, 4))
    pad = Track(index=0, name='Pad')
    chords = [(0, 'maj'), (9, 'min'), (5, 'maj'), (7, 'maj')]
    notes: List[Note] = []
    for index, (root, quality) in enumerate(chords):
        intervals = {'maj': (0, 4, 7), 'min': (0, 3, 7)}[quality]
        for interval in intervals:
            notes.append(Note(index * 4, 4, 48 + root + interval, 84))
    pad.parts = [Part(name='pad', kind='midi', start_beat=0, length_beats=16,
                      notes=notes)]
    lead = Track(index=1, name='Lead')
    melody = [72, 74, 76, 79, 76, 74, 72, 69, 67, 69, 72, 74, 72, 69, 67, 69]
    lead.parts = [Part(name='lead', kind='midi', start_beat=0, length_beats=16,
                       notes=[Note(index, 0.9, pitch, 96)
                              for index, pitch in enumerate(melody)])]
    bass = Track(index=2, name='Bass', instrument='Bass')
    bass.parts = [Part(name='bass', kind='midi', start_beat=0, length_beats=16,
                       notes=[Note(index * 4, 3.5, 36 + chords[index][0], 90)
                              for index in range(4)])]
    project.tracks = [pad, lead, bass]

    if args.out:
        save_new_project(project, args.out)
        print(f'wrote {args.out}')

    bridge = Bridge()
    if not bridge.status.alive:
        print('REAPER is not running; run `reamind reaper start` first '
              '(or pass --out to just write a .rpp)')
        return 1
    for track in project.tracks:
        live.ensure_track(bridge, track.name)
    snap = live.snapshot(bridge)
    # The live project may already have other tracks; map by name.
    by_name = {track.name: track.index for track in snap.project.tracks}
    indexes = [by_name.get(track.name, track.index) for track in project.tracks]
    for index, track in zip(indexes, project.tracks):
        track.index = index
    result = live.push_tracks(bridge, project, indexes)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_mcp(args) -> int:
    from .mcp import server as mcp_server

    sys.argv = ['reamind-mcp'] + (['--open', args.open] if args.open else [])
    mcp_server.main()
    return 0


def cmd_demo(args) -> int:
    """Build an idea in memory, then analyse, critique and preview - no files."""
    from .analysis.engine import analyse
    from .core.create import save_new_project
    from .core.model import Note, Part, Project, TempoMap, Track
    from .critic import feedback

    project = Project(name='demo', tempo_map=TempoMap([(0.0, 92.0)]),
                      time_signature=(4, 4))
    pad = Track(index=0, name='Pad')
    pad.parts = [Part(name='pad', kind='midi', start_beat=0, length_beats=32,
                      notes=[Note(0, 32, 48, 80), Note(0, 32, 52, 80),
                             Note(0, 32, 55, 80)])]
    lead = Track(index=1, name='Lead')
    # Diatonic on purpose: the demo is about the toolchain, not about a
    # chromatic melody confusing the chord detector.
    scale = (64, 67, 69, 72)
    lead.parts = [Part(name='lead', kind='midi', start_beat=0, length_beats=32,
                       notes=[Note(index * 2, 1.5, scale[index % len(scale)], 100)
                              for index in range(16)])]
    project.tracks = [pad, lead]

    analysis = analyse(project)
    print(analysis.brief())
    print('\ndiagnostics:')
    for finding in feedback.suggest(analysis, project, limit=6):
        print(f"  [{finding['severity']}] {finding['title']}")

    print('\npreview: move Lead up an octave')
    result = feedback.preview(project, [{'kind': 'octave',
                                         'params': {'track': 1, 'octaves': 1}}])
    print(' ', json.dumps(result.to_dict()['changed_metrics'], indent=2))
    print('  warnings:', result.warnings)

    if args.out:
        save_new_project(project, args.out)
        print(f'\nwrote {args.out}')
    return 0


def cmd_sample(args) -> int:
    """Measure, draw and audition audio samples."""
    from pathlib import Path as _Path

    from .analysis.preview import audition, describe, list_samples, render_preview

    target = _Path(args.target)
    if target.is_dir():
        rows = list_samples(str(target), args.filter or '', args.limit)
        if args.json:
            _print({'ok': True, 'count': len(rows), 'samples': rows})
            return 0
        if not rows:
            print('no audio files matched')
            return 1
        print(f'{"name":<44}{"dur":>7}{"rms":>8}{"peak":>8}{"centroid":>10}'
              f'{"note":>7}{"onsets":>8}')
        for row in rows:
            print(f'{row["name"][:42]:<44}{row["duration"]:>7.2f}'
                  f'{row["rms_db"]:>8.1f}{row["peak_db"]:>8.1f}'
                  f'{row["centroid_hz"]:>10.0f}{row.get("note", "") or "-":>7}'
                  f'{row.get("onsets", 0):>8}')
        return 0

    report = describe(str(target))
    if args.json:
        _print({'ok': report.facts.ok, **report.to_dict()})
        return 0
    if not report.facts.ok:
        print('cannot read:', report.facts.error)
        return 1
    facts = report.facts
    print(f'{target.name}: {facts.duration:.2f}s {facts.sample_rate} Hz '
          f'{facts.channels}ch {facts.subtype}')
    print(f'  rms {facts.rms_db:.1f} dB  peak {facts.peak_db:.1f} dB  '
          f'crest {facts.crest_db:.1f} dB')
    print(f'  centroid {facts.centroid_hz:.0f} Hz  onsets {report.onsets}')
    if report.pitch_hz:
        print(f'  pitch {report.pitch_hz:.1f} Hz = {report.note} '
              f'({report.cents:+.0f} cents)')
    labels = ('20-120', '120-500', '500-2k', '2k-8k', '8k-20k')
    print('  bands:', '  '.join(f'{label} {value:.0f}'
                                for label, value in zip(labels, facts.bands_db)))

    if args.png:
        print('  preview:', render_preview(str(target), args.png))
    if args.play:
        from .reaper.bridge import Bridge

        try:
            result = audition(Bridge(), str(target), seconds=args.seconds)
            print('  audition:', result)
        except Exception as error:
            print('  audition failed:', error)
    return 0


def cmd_library(args) -> int:
    """Index and query a sample library."""
    from .library import Library

    library = Library(args.db)
    if args.action == 'scan':
        print(f'scanning {args.root} ...')
        result = library.scan(args.root, limit=args.scan_limit)
        print(f'  seen {result.seen}, updated {result.updated}, '
              f'skipped {result.skipped}, errors {result.errors} '
              f'in {result.seconds}s')
        _print(library.stats()) if args.json else None
        return 0

    if args.action == 'measure':
        rows = library.search(name=args.name, pack=args.pack,
                              min_duration=args.min_duration,
                              max_duration=args.max_duration,
                              limit=args.limit)
        paths = [row['path'] for row in rows]
        print(f'measuring {len(paths)} files ...')
        count = library.measure(paths)
        print(f'  measured {count}')
        if args.play:
            from .reaper.bridge import Bridge
            from .analysis.preview import audition

            bridge = Bridge()
            for path in paths[: args.limit]:
                print('  auditioning', path)
                audition(bridge, path, seconds=args.seconds)
        return 0

    if args.action == 'stats':
        _print(library.stats())
        return 0

    rows = library.search(name=args.name, pack=args.pack,
                          min_duration=args.min_duration,
                          max_duration=args.max_duration,
                          note=args.note, min_centroid=args.min_centroid,
                          max_centroid=args.max_centroid, onsets=args.onsets,
                          deep_only=args.deep_only, limit=args.limit,
                          order=args.order)
    if args.json:
        _print({'ok': True, 'count': len(rows), 'samples': rows})
        return 0
    if not rows:
        print('nothing matched')
        return 1
    print(f'{"name":<46}{"dur":>7}{"note":>7}{"centroid":>10}{"rms":>7}'
          f'{"onsets":>7}  pack')
    for row in rows:
        print(f'{row["name"][:44]:<46}{row["duration"]:>7.2f}'
              f'{(row["note"] or "-"):>7}'
              f'{(row["centroid_hz"] or 0):>10.0f}'
              f'{(row["rms_db"] if row["rms_db"] is not None else 0):>7.1f}'
              f'{(row["onsets"] if row["onsets"] is not None else 0):>7}'
              f'  {(row["pack"] or "")[:28]}')
    return 0


def cmd_version(args) -> int:
    print(f'reamind {__version__}')
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='reamind',
        description='AI-assisted MIDI composition workstation on top of REAPER')
    parser.add_argument('--version', action='version', version=f'reamind {__version__}')
    subparsers = parser.add_subparsers(dest='command')

    analyze = subparsers.add_parser('analyze', help='key, chords, rhythm, style')
    analyze.add_argument('project')
    analyze.add_argument('--json', action='store_true')
    analyze.add_argument('--chords', type=int, default=24)
    analyze.set_defaults(func=cmd_analyze)

    critique = subparsers.add_parser('critique', help='measured diagnostics')
    critique.add_argument('project')
    critique.add_argument('--limit', type=int, default=12)
    critique.add_argument('--json', action='store_true')
    critique.add_argument('--verbose', action='store_true')
    critique.set_defaults(func=cmd_critique)

    preview = subparsers.add_parser('preview', help='measure ops without applying')
    preview.add_argument('project')
    preview.add_argument('--ops', required=True)
    preview.add_argument('--json', action='store_true')
    preview.set_defaults(func=cmd_preview)

    apply_parser = subparsers.add_parser('apply', help='apply ops and save')
    apply_parser.add_argument('project')
    apply_parser.add_argument('--ops', required=True)
    apply_parser.add_argument('--out')
    apply_parser.add_argument('--json', action='store_true')
    apply_parser.set_defaults(func=cmd_apply)

    bench = subparsers.add_parser('bench', help='speed check on real projects')
    bench.add_argument('projects', nargs='*')
    bench.set_defaults(func=cmd_bench)

    reaper = subparsers.add_parser('reaper', help='the live REAPER bridge')
    reaper.add_argument('action', choices=['start', 'stop', 'status', 'sync', 'demo'])
    reaper.add_argument('--project')
    reaper.add_argument('--inject', action='store_true')
    reaper.add_argument('--out')
    reaper.set_defaults(func=cmd_reaper)

    mcp = subparsers.add_parser('mcp', help='run the MCP server (stdio)')
    mcp.add_argument('--open')
    mcp.set_defaults(func=cmd_mcp)

    demo = subparsers.add_parser('demo', help='self-contained analysis demo')
    demo.add_argument('--out')
    demo.set_defaults(func=cmd_demo)

    sample = subparsers.add_parser('sample', help='measure / draw / audition samples')
    sample.add_argument('target', help='an audio file, or a directory to list')
    sample.add_argument('--filter', help='filename substring when listing a directory')
    sample.add_argument('--limit', type=int, default=40)
    sample.add_argument('--png', help='write a waveform+spectrum preview PNG here')
    sample.add_argument('--play', action='store_true', help='audition through REAPER')
    sample.add_argument('--seconds', type=float, default=4.0)
    sample.add_argument('--json', action='store_true')
    sample.set_defaults(func=cmd_sample)

    library = subparsers.add_parser('library', help='index and query a sample library')
    library.add_argument('action', choices=['scan', 'find', 'stats', 'measure'])
    library.add_argument('root', nargs='?', default='F:/packs')
    library.add_argument('--db', default='F:/reamcp/reamind/.cache/library.db')
    library.add_argument('--name', help='filename or path substring')
    library.add_argument('--pack', help='pack (top-level folder) substring')
    library.add_argument('--min-duration', type=float)
    library.add_argument('--max-duration', type=float)
    library.add_argument('--note', help='exact note name, e.g. F#1')
    library.add_argument('--min-centroid', type=float)
    library.add_argument('--max-centroid', type=float)
    library.add_argument('--onsets', choices=['one', 'many'])
    library.add_argument('--deep-only', action='store_true')
    library.add_argument('--order', default='duration')
    library.add_argument('--limit', type=int, default=30)
    library.add_argument('--scan-limit', type=int, default=None)
    library.add_argument('--play', action='store_true')
    library.add_argument('--seconds', type=float, default=3.0)
    library.add_argument('--json', action='store_true')
    library.set_defaults(func=cmd_library)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, 'command', None):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == '__main__':
    raise SystemExit(main())
