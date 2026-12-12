"""The bridge client, exercised against a fake REAPER.

A real REAPER cannot run inside a unit test, but the *protocol* can: a thread
answers request files the way ``ra_bridge.lua`` does. That is enough to pin down
the parts that actually broke during development - stale heartbeats, response id
matching, and the two response shapes.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from reamind.reaper.bridge import (Bridge, BridgeError, BridgeStatus,
                                   _parse_response, default_bridge_root)


class FakeReaper(threading.Thread):
    """Minimal stand-in for the Lua side of the protocol."""

    def __init__(self, root: Path, latency: float = 0.01):
        super().__init__(daemon=True)
        self.root = root
        self.latency = latency
        self.running = True
        self.seen: list = []

    def status(self, ticks: int = 1) -> None:
        (self.root / 'status.tsv').write_text(
            'alive\t1\ntime\t0\nticks\t%d\nproject\tfake\ntracks\t3\ntempo\t128.0\n'
            'play_state\t0\ncursor\t0.0\nversion\t7.86/x64\n' % ticks,
            encoding='utf-8')

    def run(self) -> None:
        self.status()
        last_id = None
        while self.running:
            request = self.root / 'req.json'
            try:
                text = request.read_text(encoding='utf-8')
            except OSError:
                time.sleep(0.005)
                continue
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                time.sleep(0.005)
                continue
            if payload['id'] == last_id:
                time.sleep(0.005)
                continue
            last_id = payload['id']
            self.seen.append(payload)
            time.sleep(self.latency)
            self.status(ticks=len(self.seen))
            ops = payload.get('ops', [])
            if ops and ops[0].get('op') == 'fail':
                body = 'err\nid\t%s\nerror\tdeliberate failure\n' % payload['id']
            elif ops and ops[0].get('op') == 'notes':
                body = ('ok\nid\t%s\n'
                        'track\titem\tstart\tduration\tpitch\tvelocity\tchannel\ttake_midi\n'
                        '0\t0\t0.0\t1.0\t60\t100\t0\t1\n'
                        '0\t0\t1.0\t1.0\t64\t100\t0\t1\n' % payload['id'])
            else:
                body = ('ok\nid\t%s\nkey\tvalue\n'
                        'tempo\t128.0\nname\tfake\n' % payload['id'])
            (self.root / ('res_%s.tsv' % payload['id'])).write_text(
                body, encoding='utf-8')
        return


def _bridge(tmp_path: Path) -> Bridge:
    return Bridge(root=tmp_path, timeout=1.0)


def test_status_is_read_and_expires(tmp_path) -> None:
    reaper = FakeReaper(tmp_path)
    reaper.start()
    time.sleep(0.05)
    bridge = _bridge(tmp_path)
    status = bridge.status
    assert isinstance(status, BridgeStatus)
    assert status.alive and status.tempo == 128.0 and status.tracks == 3
    reaper.running = False


def test_stale_status_is_not_alive(tmp_path) -> None:
    (tmp_path / 'status.tsv').write_text('alive\t1\ntempo\t120\n', encoding='utf-8')
    old = time.time() - 30
    import os
    os.utime(tmp_path / 'status.tsv', (old, old))
    assert not _bridge(tmp_path).status.alive


def test_send_and_receive(tmp_path) -> None:
    reaper = FakeReaper(tmp_path)
    reaper.start()
    time.sleep(0.05)
    bridge = _bridge(tmp_path)
    result = bridge.call('ping')
    assert result['ok']
    assert result['flat']['tempo'] == '128.0'
    reaper.running = False


def test_error_response_surfaces(tmp_path) -> None:
    reaper = FakeReaper(tmp_path)
    reaper.start()
    time.sleep(0.05)
    bridge = _bridge(tmp_path)
    result = bridge.call('fail')
    assert not result['ok']
    assert 'deliberate failure' in result['error']
    reaper.running = False


def test_batch_is_one_round_trip(tmp_path) -> None:
    reaper = FakeReaper(tmp_path, latency=0.02)
    reaper.start()
    time.sleep(0.05)
    bridge = _bridge(tmp_path)
    started = time.perf_counter()
    bridge.send([{'op': 'ping', 'params': {}} for _ in range(25)])
    elapsed = time.perf_counter() - started
    assert len(reaper.seen[-1]['ops']) == 25
    assert elapsed < 0.5, f'one batch should cost one tick, took {elapsed:.2f}s'
    reaper.running = False


def test_timeout_raises(tmp_path) -> None:
    reaper = FakeReaper(tmp_path, latency=0.5)
    reaper.start()
    time.sleep(0.05)
    bridge = Bridge(root=tmp_path, timeout=0.1)
    try:
        bridge.call('ping')
    except BridgeError:
        pass
    else:
        raise AssertionError('expected a timeout')
    reaper.running = False


def test_dead_bridge_reports_clearly(tmp_path) -> None:
    """A bridge with no heartbeat must fail with a message that says why.

    It deliberately does *not* refuse up front any more: REAPER blocks its main
    thread while a plugin window opens, and refusing there made every edit
    during a plugin open fail. The timeout carries the explanation instead.
    """
    bridge = Bridge(root=tmp_path, timeout=0.15)
    try:
        bridge.call('ping')
    except BridgeError as error:
        message = str(error)
        assert 'timed out' in message
        assert 'heartbeat' in message or 'busy' in message
    else:
        raise AssertionError('expected BridgeError')


def test_parse_key_value_response() -> None:
    text = 'ok\nid\t7\nversion\t7.86/x64\nresource\tC:\\REAPER\ntempo\t120.0\n'
    parsed = _parse_response(text)
    assert parsed['ok'] and parsed['id'] == '7'
    assert parsed['flat']['tempo'] == '120.0'
    assert parsed['flat']['resource'] == 'C:\\REAPER'


def test_parse_tabular_response() -> None:
    text = ('ok\nid\t9\ntrack\tstart\tpitch\n0\t0.0\t60\n0\t1.0\t64\n')
    parsed = _parse_response(text)
    assert parsed['columns'] == ['track', 'start', 'pitch']
    assert len(parsed['rows']) == 2
    assert parsed['rows'][1]['pitch'] == '64'


def test_parse_error_response() -> None:
    parsed = _parse_response('err\nid\t3\nerror\tboom\n')
    assert not parsed['ok'] and parsed['error'] == 'boom'


def test_default_root_is_stable() -> None:
    assert default_bridge_root() == default_bridge_root()
