"""Client for the in-REAPER bridge.

The transport is a directory of files: the client writes ``cmds/<seq>.json`` and
waits for ``res/<seq>.tsv``. That sounds primitive, and it is - deliberately.
ReaScript has no sockets and cannot block, so the only thing that works across
REAPER versions and platforms is the filesystem. Everything else in this module
exists to hide that: batching (one tick for a whole edit), atomic writes (a
half-written command never reaches REAPER), and a hard timeout with a clear
error instead of a hang.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

BRIDGE_VERSION = 1


class BridgeError(RuntimeError):
    pass


class BridgeTimeout(BridgeError):
    pass


def default_bridge_root() -> Path:
    base = os.environ.get('REAMIND_HOME')
    if base:
        return Path(base) / 'bridge'
    if platform.system() == 'Windows':
        local = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
        return Path(local) / 'reamind' / 'bridge'
    return Path(os.path.expanduser('~')) / '.local' / 'share' / 'reamind' / 'bridge'


@dataclass
class BridgeStatus:
    alive: bool = False
    project: str = ''
    tracks: int = 0
    tempo: float = 0.0
    play_state: int = 0
    cursor: float = 0.0
    version: str = ''
    age_seconds: float = 1e9

    @property
    def playing(self) -> bool:
        return bool(self.play_state & 1)


class Bridge:
    """A synchronous client for one running REAPER instance."""

    def __init__(self, root: Optional[Path] = None, timeout: float = 1.5):
        self.root = Path(root or default_bridge_root())
        self.timeout = timeout
        self.request_path = self.root / 'req.json'
        self.response_path = self.root / 'res.tsv'
        self.root.mkdir(parents=True, exist_ok=True)
        self._seq = 0
        self.latencies: List[float] = []

    # -- discovery -----------------------------------------------------

    @property
    def status(self) -> BridgeStatus:
        path = self.root / 'status.tsv'
        if not path.exists():
            return BridgeStatus()
        try:
            data = _parse_tsv(path.read_text(encoding='utf-8', errors='replace'))
        except OSError:
            return BridgeStatus()
        mtime = path.stat().st_mtime
        status = BridgeStatus(
            alive=int(data.get('alive', 0)) == 1,
            project=data.get('project', ''),
            tracks=int(float(data.get('tracks', 0) or 0)),
            tempo=float(data.get('tempo', 0) or 0),
            play_state=int(float(data.get('play_state', 0) or 0)),
            cursor=float(data.get('cursor', 0) or 0),
            version=data.get('version', ''),
            age_seconds=time.time() - mtime,
        )
        if status.age_seconds > 5.0:
            # Opening a plugin window can block REAPER's main thread for a
            # couple of seconds, so a 2 s window produced false "dead bridge"
            # errors mid-edit. Five seconds still fails fast on a real crash.
            status.alive = False
        return status

    def wait_until_alive(self, timeout: float = 25.0, poll: float = 0.1) -> BridgeStatus:
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = self.status
            if status.alive:
                return status
            time.sleep(poll)
        raise BridgeTimeout(
            f'REAPER bridge did not come alive within {timeout:.0f}s '
            f'(looked for {self.root / "status.tsv"})')

    # -- transport -----------------------------------------------------

    def send(self, ops: Sequence[Dict[str, Any]], timeout: Optional[float] = None,
             expect_payload: bool = True) -> Dict[str, Any]:
        """Send a batch and return the parsed response.

        ``ops`` is a list of ``{"op": name, "params": {...}}``. Everything in one
        call executes inside a single ``reaper.defer`` tick, which is what keeps
        a multi-track edit at one round trip instead of one per change.

        The request carries a monotonic id and the response echoes it, so a
        leftover response from a timed-out call can never be read as the answer
        to a new one.
        """
        if not ops:
            return {'ok': True, 'rows': [], 'columns': [], 'latency_ms': 0.0}
        timeout = self.timeout if timeout is None else timeout
        if not self.status.alive:
            # Do not refuse on a stale heartbeat: REAPER blocks its main thread
            # while a plugin window opens, and the request usually still lands.
            # Let the timeout be the judge, and say so if it expires.
            stale = True
        else:
            stale = False

        self._seq += 1
        sequence = int(time.time() * 1000) * 1000 + (self._seq % 1000)
        # "id" is written first so the Lua side can decide whether the request is
        # new by reading 256 bytes instead of the whole payload every tick.
        payload = (f'{{"id":{sequence},"version":{BRIDGE_VERSION},"ops":'
                   + json.dumps(list(ops)) + '}')

        temporary = self.request_path.with_suffix('.tmp')
        temporary.write_text(payload, encoding='utf-8')
        # REAPER may hold req.json open for a few microseconds each tick; a
        # failed replace there is a race, not an error, so retry briefly.
        for attempt in range(20):
            try:
                os.replace(temporary, self.request_path)
                break
            except OSError:
                if attempt == 19:
                    raise
                time.sleep(0.002)

        response_path = self.root / f'res_{sequence}.tsv'
        started = time.perf_counter()
        deadline = started + timeout
        while time.perf_counter() < deadline:
            if response_path.exists():
                try:
                    text = response_path.read_text(encoding='utf-8', errors='replace')
                except OSError:
                    time.sleep(0.002)
                    continue
                result = _parse_response(text, (time.perf_counter() - started) * 1000.0)
                try:
                    response_path.unlink()
                except OSError:
                    pass
                if str(result.get('id', '')) != str(sequence):
                    continue
                self.latencies.append(result['latency_ms'])
                self.latencies = self.latencies[-200:]
                return result
            time.sleep(0.002)
        raise BridgeTimeout(
            f'bridge command timed out after {timeout * 1000:.0f} ms (id {sequence})'
            + ('; heartbeat was stale, so REAPER is busy, blocked by a plugin '
               'window, or closed' if stale else ''))

    def call(self, op: str, **params) -> Dict[str, Any]:
        return self.send([{'op': op, 'params': params}])

    # -- convenience ---------------------------------------------------

    def ping(self) -> Dict[str, Any]:
        return self.call('ping')

    def state(self) -> Dict[str, Any]:
        return self.call('state')

    def tracks(self) -> List[Dict[str, str]]:
        return self.call('tracks')['rows']

    def notes(self, track: Optional[int] = None) -> List[Dict[str, str]]:
        params = {} if track is None else {'track': track}
        return self.call('notes', **params)['rows']

    def markers(self) -> List[Dict[str, str]]:
        return self.call('markers')['rows']

    def latency_stats(self) -> Dict[str, float]:
        if not self.latencies:
            return {}
        values = sorted(self.latencies)
        return {
            'count': len(values),
            'p50_ms': values[len(values) // 2],
            'p95_ms': values[min(len(values) - 1, int(len(values) * 0.95))],
            'max_ms': values[-1],
        }

    def shutdown_marker(self) -> None:
        """Best-effort: leave a note so the next session can tell it crashed."""
        (self.root / 'last_session.txt').write_text(
            time.strftime('%Y-%m-%d %H:%M:%S'), encoding='utf-8')


# -- response parsing -----------------------------------------------------


def _parse_response(text: str, latency_ms: float = 0.0) -> Dict[str, Any]:
    """Parse a response.

    Two shapes are in use: key/value rows (``state``, ``ping``) and a header row
    followed by records (``notes``, ``tracks``). Distinguishing them by "does
    every row have exactly two columns" is what stops a key/value response from
    being read with its first answer as the column names - which produced
    ``columns: ['version', '7.86/x64']`` and lost every other field.
    """
    lines = text.splitlines()
    if not lines:
        raise BridgeError('empty bridge response')
    header = lines[0].strip()
    identifier = ''
    if len(lines) > 1 and lines[1].startswith('id\t'):
        identifier = lines[1].split('\t', 1)[1].strip()
        lines = [lines[0]] + lines[2:]

    body = [line for line in lines[1:] if line]
    rows: List[Dict[str, str]] = []
    columns: List[str] = []
    if body and all(len(line.split('\t')) == 2 for line in body):
        columns = ['key', 'value']
        for line in body:
            key, value = line.split('\t', 1)
            rows.append({'key': key, 'value': value})
    elif body:
        columns = body[0].split('\t')
        for line in body[1:]:
            parts = line.split('\t')
            rows.append(dict(zip(columns, parts)))

    result = {
        'ok': header == 'ok',
        'id': identifier,
        'columns': columns,
        'rows': rows,
        'latency_ms': latency_ms,
        'flat': {row['key']: row['value'] for row in rows if 'key' in row},
    }
    if not result['ok']:
        messages = [row.get('error', '') for row in rows if 'error' in row]
        messages += [row.get('value', '') for row in rows if row.get('key') == 'error']
        result['error'] = '; '.join(messages) or header
    return result


def _parse_tsv(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split('\t')
        if len(parts) >= 2:
            out[parts[0]] = parts[1]
    return out


# -- launching REAPER -----------------------------------------------------

REAPER_CANDIDATES = (
    r'C:\Program Files\REAPER (x64)\reaper.exe',
    r'C:\Program Files\REAPER\reaper.exe',
    r'D:\Program Files\REAPER (x64)\reaper.exe',
    r'D:\REAPER\reaper.exe',
    r'D:\Program Files\REAPER\reaper.exe',
    '/Applications/REAPER.app/Contents/MacOS/REAPER',
    '/usr/bin/reaper',
    '/usr/local/bin/reaper',
    '/opt/REAPER/reaper',
)


def find_reaper() -> Optional[str]:
    """Locate reaper.exe: env var, PATH, then the usual install locations."""
    configured = os.environ.get('REAPER_PATH')
    if configured and Path(configured).exists():
        return configured
    on_path = shutil.which('reaper')
    if on_path:
        return on_path
    for candidate in REAPER_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    if platform.system() == 'Windows':
        try:
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive,
                                        r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\REAPER'
                                        ) as key:
                        location, _ = winreg.QueryValueEx(key, 'InstallLocation')
                        exe = Path(location) / 'reaper.exe'
                        if exe.exists():
                            return str(exe)
                except OSError:
                    continue
        except ImportError:
            pass
    return None


def reaper_resource_dir(exe: Optional[str] = None) -> Path:
    """Where REAPER keeps Scripts/ - derived from the platform convention."""
    if platform.system() == 'Windows':
        appdata = os.environ.get('APPDATA') or os.path.expanduser('~')
        return Path(appdata) / 'REAPER'
    if platform.system() == 'Darwin':
        return Path(os.path.expanduser('~')) / 'Library' / 'Application Support' / 'REAPER'
    return Path(os.path.expanduser('~')) / '.config' / 'REAPER'


def install_script(script_source: Path, root: Optional[Path] = None) -> Path:
    """Copy the Lua bridge into REAPER's Scripts folder and point it at ``root``.

    ReaScript cannot receive arguments, so the directory is handed over through a
    small text file next to the script. That keeps `reaper.exe ra_bridge.lua`
    working with no REAPER-side configuration at all.
    """
    resource = reaper_resource_dir()
    target_dir = resource / 'Scripts' / 'ReaMind'
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / 'ra_bridge.lua'
    target.write_text(Path(script_source).read_text(encoding='utf-8'), encoding='utf-8')
    bridge_root = Path(root or default_bridge_root())
    bridge_root.mkdir(parents=True, exist_ok=True)
    (target_dir / 'reamind_bridge_dir.txt').write_text(
        str(bridge_root).replace('\\', '/'), encoding='utf-8')
    return target


def launch_reaper(script: Path, project: Optional[str] = None,
                  inject: bool = False, exe: Optional[str] = None,
                  wait: bool = True, timeout: float = 30.0) -> BridgeStatus:
    """Start REAPER with the bridge, or inject it into the running instance.

    REAPER processes its positional arguments in order, so a project file and a
    script can both be passed: ``reaper.exe project.rpp bridge.lua`` opens the
    project and then runs the bridge inside it.
    """
    exe = exe or find_reaper()
    if exe is None:
        raise BridgeError(
            'REAPER executable not found. Set REAPER_PATH or pass --reaper.')

    # Clear the heartbeat first. A status file left behind by a previous
    # instance still looks "fresh" for a couple of seconds, which made
    # wait_until_alive return before the new REAPER had loaded the script and
    # every command sent in that window timed out.
    root = default_bridge_root()
    for stale in ('status.tsv', 'res.tsv', 'req.json', 'res.tmp'):
        try:
            (root / stale).unlink()
        except OSError:
            pass

    args = [exe]
    if inject:
        args.append('-nonewinst')
    else:
        args.extend(['-nosplash'])
        if not project:
            args.append('-new')
    if project:
        args.append(str(project))
    args.append(str(script))
    subprocess.Popen(args, close_fds=True)
    if not wait:
        return BridgeStatus()
    return Bridge().wait_until_alive(timeout=timeout)
