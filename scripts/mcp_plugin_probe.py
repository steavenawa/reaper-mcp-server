"""Drive a plugin's parameters through the MCP server, end to end.

Proves the loop the workstation is supposed to give a model: discover the chain,
read a plugin's parameters, change one by its displayed value, read it back.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def start() -> subprocess.Popen:
    return subprocess.Popen([sys.executable, '-m', 'reamind.mcp.server'],
                            cwd=str(ROOT), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding='utf-8')


def send(proc, payload) -> None:
    proc.stdin.write(json.dumps(payload) + '\n')
    proc.stdin.flush()


def read(proc, timeout: float = 30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            continue
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return None


def call(proc, name: str, arguments: dict) -> dict:
    send(proc, {'jsonrpc': '2.0', 'id': 99, 'method': 'tools/call',
                'params': {'name': name, 'arguments': arguments}})
    result = read(proc) or {}
    content = result.get('result', {}).get('content', [])
    if not content:
        return {'ok': False, 'raw': result}
    return json.loads(content[0]['text'])


def main() -> int:
    proc = start()
    try:
        send(proc, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                    'params': {'protocolVersion': '2024-11-05', 'capabilities': {},
                               'clientInfo': {'name': 'probe', 'version': '1'}}})
        read(proc)
        send(proc, {'jsonrpc': '2.0', 'method': 'notifications/initialized'})

        tools = call(proc, 'reaper_status', {})
        print('bridge:', tools.get('alive'), 'tracks', tools.get('tracks'))
        if not tools.get('alive'):
            print('start REAPER first: reamind reaper start')
            return 1

        chain = call(proc, 'plugins', {'track': 10})
        print('arp chain:', [(p['index'], p['name']) for p in chain.get('plugins', [])])

        vital = next((int(p['index']) for p in chain.get('plugins', [])
                      if 'Vital' in p['name']), None)
        if vital is None:
            print('no Vital on track 10')
            return 1

        params = call(proc, 'plugin_params',
                      {'track': 10, 'fx': vital, 'search': 'Filter 1', 'limit': 12})
        print(f"filter params: {params.get('matched')} of {params.get('total')}")
        for row in params.get('params', [])[:6]:
            print(f"  {row['name']:<28} {row['formatted']}")

        before = call(proc, 'plugin_params',
                      {'track': 10, 'fx': vital, 'search': 'Filter 1 Cutoff'})
        current = before.get('params', [{}])[0].get('formatted')
        print('cutoff before:', current)

        changed = call(proc, 'plugin_set_text',
                       {'track': 10, 'fx': vital, 'param': 'Filter 1 Cutoff',
                        'value': 33})
        print('set ->', changed.get('value'), 'ok', changed.get('ok'))

        after = call(proc, 'plugin_params',
                     {'track': 10, 'fx': vital, 'search': 'Filter 1 Cutoff'})
        print('cutoff after:', after.get('params', [{}])[0].get('formatted'))

        label = call(proc, 'plugin_set_label',
                     {'track': 10, 'fx': vital, 'param': 'Reverb Switch',
                      'label': 'On'})
        print('reverb switch ->', label.get('value'))
        return 0
    finally:
        proc.terminate()


if __name__ == '__main__':
    raise SystemExit(main())
