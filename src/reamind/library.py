"""A searchable index over a sample library.

F:\\packs holds 102,000 audio files. No one is scrolling that; the library has to
be queryable by what the sounds *are*, not by what the folders are called.

Two tiers, because measuring 100k files deeply is an hour of work:

* **tier 1** - path, size, duration, sample rate, channels, from ``sf.info`` only.
  A few milliseconds per file, so the whole tree indexes in a couple of minutes.
* **tier 2** - level, centroid, onsets, pitch, tempo, loop length. Computed on
  demand for the files a query actually returns, then cached.

The cache is SQLite (stdlib) keyed on path, and re-scans only touch files whose
size or mtime changed, so keeping it current is cheap.
"""

from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

AUDIO_SUFFIXES = ('.wav', '.aif', '.aiff', '.flac', '.mp3', '.ogg', '.w64')

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    path        TEXT PRIMARY KEY,
    pack        TEXT,
    name        TEXT,
    ext         TEXT,
    size        INTEGER,
    mtime       REAL,
    duration    REAL,
    sample_rate INTEGER,
    channels    INTEGER,
    deep        INTEGER DEFAULT 0,
    rms_db      REAL,
    peak_db     REAL,
    centroid_hz REAL,
    onsets      INTEGER,
    pitch_hz    REAL,
    note        TEXT,
    cents       REAL,
    bpm         REAL,
    loop_seconds REAL
);
CREATE INDEX IF NOT EXISTS idx_samples_duration ON samples(duration);
CREATE INDEX IF NOT EXISTS idx_samples_centroid ON samples(centroid_hz);
CREATE INDEX IF NOT EXISTS idx_samples_pack ON samples(pack);
CREATE INDEX IF NOT EXISTS idx_samples_note ON samples(note);
CREATE INDEX IF NOT EXISTS idx_samples_deep ON samples(deep);
"""


@dataclass
class ScanResult:
    seen: int = 0
    added: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0
    seconds: float = 0.0

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class Library:
    def __init__(self, path: str = 'F:/reamcp/reamind/.cache/library.db'):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.connection = sqlite3.connect(path, timeout=30.0)
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    # -- scanning -------------------------------------------------------

    def _probe(self, path: Path) -> Optional[dict]:
        import soundfile as sf

        try:
            info = sf.info(str(path))
            if info.frames <= 0:
                return None
            stat = path.stat()
            return {
                'path': str(path).replace('\\', '/'),
                'pack': self._pack_of(path),
                'name': path.name,
                'ext': path.suffix.lower(),
                'size': stat.st_size,
                'mtime': stat.st_mtime,
                'duration': float(info.duration),
                'sample_rate': int(info.samplerate),
                'channels': int(info.channels),
            }
        except Exception:
            return None

    @staticmethod
    def _pack_of(path: Path, root: Optional[Path] = None) -> str:
        parts = path.parts
        for index, part in enumerate(parts):
            if part.lower() == 'packs' and index + 1 < len(parts):
                return parts[index + 1]
        return parts[1] if len(parts) > 2 else (parts[0] if parts else '')

    def scan(self, root: str, limit: Optional[int] = None,
             workers: int = 24, progress_every: int = 5000) -> ScanResult:
        """Walk ``root`` and record tier-1 facts for every audio file."""
        started = time.time()
        result = ScanResult()
        base = Path(root)
        if not base.exists():
            raise FileNotFoundError(root)

        known: Dict[str, tuple] = {
            row[0]: (row[1], row[2]) for row in
            self.connection.execute('SELECT path, size, mtime FROM samples')
        }

        paths: List[Path] = []
        for path in base.rglob('*'):
            if path.suffix.lower() in AUDIO_SUFFIXES:
                paths.append(path)
                if limit and len(paths) >= limit:
                    break

        rows = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for info in pool.map(self._probe, paths, chunksize=64):
                result.seen += 1
                if info is None:
                    result.errors += 1
                    continue
                previous = known.get(info['path'])
                if previous and previous[0] == info['size'] and abs(previous[1] - info['mtime']) < 1e-6:
                    result.skipped += 1
                    continue
                result.updated += 1
                rows.append(info)
                if len(rows) >= 2000:
                    self._upsert(rows)
                    rows.clear()
                if result.seen % progress_every == 0:
                    print(f'  scanned {result.seen}, updated {result.updated}')
            if rows:
                self._upsert(rows)
        result.added = sum(1 for info in [] )  # kept for shape; updated covers both
        result.seconds = round(time.time() - started, 1)
        return result

    def _upsert(self, rows: Sequence[dict]) -> None:
        self.connection.executemany(
            'INSERT INTO samples (path, pack, name, ext, size, mtime, duration,'
            ' sample_rate, channels) VALUES (:path, :pack, :name, :ext, :size,'
            ' :mtime, :duration, :sample_rate, :channels)'
            ' ON CONFLICT(path) DO UPDATE SET pack=excluded.pack, size=excluded.size,'
            ' mtime=excluded.mtime, duration=excluded.duration,'
            ' sample_rate=excluded.sample_rate, channels=excluded.channels',
            rows)
        self.connection.commit()

    # -- measuring ------------------------------------------------------

    def measure(self, paths: Sequence[str]) -> int:
        """Compute tier-2 facts for the given files and store them."""
        from .analysis.preview import describe
        from .analysis.long_preview import analyse_long

        measured = 0
        for path in paths:
            report = describe(path)
            if not report.facts.ok:
                continue
            payload = {
                'path': path.replace('\\', '/'),
                'rms_db': report.facts.rms_db,
                'peak_db': report.facts.peak_db,
                'centroid_hz': report.facts.centroid_hz,
                'onsets': report.onsets,
                'pitch_hz': report.pitch_hz,
                'note': report.note,
                'cents': report.cents,
                'bpm': None,
                'loop_seconds': None,
            }
            if report.facts.duration > 20.0:
                long_report = analyse_long(path)
                if long_report.ok:
                    payload['bpm'] = long_report.bpm
                    payload['loop_seconds'] = long_report.loop_seconds or None
            self.connection.execute(
                'UPDATE samples SET deep=1, rms_db=:rms_db, peak_db=:peak_db,'
                ' centroid_hz=:centroid_hz, onsets=:onsets, pitch_hz=:pitch_hz,'
                ' note=:note, cents=:cents, bpm=:bpm, loop_seconds=:loop_seconds'
                ' WHERE path=:path', payload)
            measured += 1
        self.connection.commit()
        return measured

    # -- querying -------------------------------------------------------

    def search(self, name: Optional[str] = None, pack: Optional[str] = None,
               min_duration: Optional[float] = None,
               max_duration: Optional[float] = None,
               note: Optional[str] = None,
               min_centroid: Optional[float] = None,
               max_centroid: Optional[float] = None,
               min_rms: Optional[float] = None,
               onsets: Optional[str] = None,
               deep_only: bool = False, limit: int = 40,
               order: str = 'duration', dedupe: bool = True) -> List[dict]:
        clauses, params = [], {}
        if name:
            clauses.append('(name LIKE :like OR path LIKE :like)')
            params['like'] = f'%{name}%'
        if pack:
            clauses.append('pack LIKE :pack')
            params['pack'] = f'%{pack}%'
        if min_duration is not None:
            clauses.append('duration >= :min_duration')
            params['min_duration'] = min_duration
        if max_duration is not None:
            clauses.append('duration <= :max_duration')
            params['max_duration'] = max_duration
        if note:
            clauses.append('note = :note')
            params['note'] = note
        if min_centroid is not None:
            clauses.append('centroid_hz >= :min_centroid')
            params['min_centroid'] = min_centroid
        if max_centroid is not None:
            clauses.append('centroid_hz <= :max_centroid')
            params['max_centroid'] = max_centroid
        if min_rms is not None:
            clauses.append('rms_db >= :min_rms')
            params['min_rms'] = min_rms
        if onsets == 'one':
            clauses.append('onsets = 1')
        elif onsets == 'many':
            clauses.append('onsets > 1')
        if deep_only:
            clauses.append('deep = 1')
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        allowed = {'duration', 'size', 'centroid_hz', 'rms_db', 'name', 'note'}
        order_by = order if order in allowed else 'duration'
        # Fetch extra when de-duplicating, so the page still comes back full.
        fetch = limit * 6 if dedupe else limit
        sql = (f'SELECT path, pack, name, duration, sample_rate, channels, rms_db,'
               f' peak_db, centroid_hz, onsets, pitch_hz, note, cents, bpm,'
               f' loop_seconds, deep FROM samples{where}'
               f' ORDER BY {order_by} LIMIT :limit')
        params['limit'] = fetch
        cursor = self.connection.execute(sql, params)
        columns = [description[0] for description in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        if dedupe:
            rows = self._dedupe(rows, limit)
        return rows

    @staticmethod
    def _dedupe(rows: List[dict], limit: int) -> List[dict]:
        """Drop mirror copies.

        Some packs ship both a folder tree and a flat folder of the same files
        (``_FLAT`` mirrors the others here), so a search would otherwise return
        each sound twice - once from the pack and once from its mirror.
        """
        seen = set()
        out: List[dict] = []
        for row in rows:
            key = (row['name'], round(row['duration'] or 0.0, 2))
            if key in seen:
                continue
            seen.add(key)
            out.append(row)
            if len(out) >= limit:
                break
        return out

    def stats(self) -> dict:
        total, packs, deep = self.connection.execute(
            'SELECT COUNT(*), COUNT(DISTINCT pack), SUM(deep) FROM samples').fetchone()
        longest = self.connection.execute(
            'SELECT name, duration FROM samples ORDER BY duration DESC LIMIT 5').fetchall()
        biggest_packs = self.connection.execute(
            'SELECT pack, COUNT(*) FROM samples GROUP BY pack'
            ' ORDER BY COUNT(*) DESC LIMIT 10').fetchall()
        return {
            'files': total, 'packs': packs, 'measured': deep or 0,
            'longest': [{'name': name, 'duration': round(duration, 1)}
                        for name, duration in longest],
            'packs_by_size': [{'pack': pack, 'files': count}
                              for pack, count in biggest_packs],
        }

    def close(self) -> None:
        self.connection.close()
