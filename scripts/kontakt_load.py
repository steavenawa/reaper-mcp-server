"""Load an instrument into a running Kontakt instance, without touching its browser.

Why this exists: the library a Kontakt instance has loaded lives entirely inside
the plugin's own state, and REAPER exposes no setter for it. Kontakt 8 does
expose a Lua API though, and its main menu runs a script from a file (F11). So
the sequence is: bring the Kontakt window forward, press F11, paste the path of a
small script, Enter. Three keystrokes instead of hunting through a browser.

    python scripts/kontakt_load.py                 # loads The Gentleman
    python scripts/kontakt_load.py --script path.lua

The window handling uses ctypes rather than keystroke-shelling so it can attach
its input thread properly - Windows otherwise refuses SetForegroundWindow from a
background process.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wintypes
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

VK_F11 = 0x7A
VK_CONTROL = 0x11
VK_V = 0x56
VK_RETURN = 0x0D
KEYEVENTF_KEYUP = 0x0002


def _windows() -> List[Tuple[int, str]]:
    found: List[Tuple[int, str]] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            found.append((hwnd, buffer.value))
        return True

    user32.EnumWindows(proto(callback), 0)
    return found


def find_window(needle: str) -> Optional[int]:
    for hwnd, title in _windows():
        if needle.lower() in title.lower():
            return hwnd
    return None


def focus(hwnd: int, attempts: int = 3) -> bool:
    """Bring a window to the foreground, and *verify* that it arrived.

    Reporting success because AttachThreadInput returned true was the reason this
    step was flaky: the keystrokes then went to whatever window really had focus.
    Now the result is checked against GetForegroundWindow and retried.
    """
    for attempt in range(attempts):
        foreground = user32.GetForegroundWindow()
        if foreground == hwnd:
            return True
        current_thread = kernel32.GetCurrentThreadId()
        target_thread = user32.GetWindowThreadProcessId(hwnd, None)
        attached = False
        try:
            if target_thread and target_thread != current_thread:
                attached = bool(user32.AttachThreadInput(current_thread, target_thread, True))
            # A minimise/restore cycle is the most reliable way to force the
            # window to the front when Windows refuses SetForegroundWindow.
            user32.ShowWindow(hwnd, 6)      # SW_MINIMIZE
            time.sleep(0.08)
            user32.ShowWindow(hwnd, 9)      # SW_RESTORE
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.25)
            if user32.GetForegroundWindow() == hwnd:
                return True
        finally:
            if attached:
                user32.AttachThreadInput(current_thread, target_thread, False)
        time.sleep(0.3)
    return user32.GetForegroundWindow() == hwnd


def key(vk: int, down: bool) -> None:
    user32.keybd_event(vk, 0, 0 if down else KEYEVENTF_KEYUP, 0)


def press(vk: int, hold: float = 0.06) -> None:
    key(vk, True)
    time.sleep(hold)
    key(vk, False)
    time.sleep(0.05)


def paste(text: str) -> None:
    subprocess.run(['powershell', '-NoProfile', '-Command', f'Set-Clipboard -Value "{text}"'],
                   check=True, capture_output=True)
    key(VK_CONTROL, True)
    press(VK_V)
    key(VK_CONTROL, False)
    time.sleep(0.2)


def load_into_kontakt(script_path: Path, wait: float = 8.0) -> bool:
    hwnd = find_window('Kontakt')
    if hwnd is None:
        print('no Kontakt window found - open its FX window first')
        return False
    print(f'kontakt window {hwnd}')
    if not focus(hwnd):
        print('could not bring Kontakt to the front; keys would go elsewhere')
        return False

    press(VK_F11)          # Kontakt: Run Lua script...
    time.sleep(1.2)        # file dialog opens
    paste(str(script_path).replace('\\', '/'))
    press(VK_RETURN)
    print(f'asked Kontakt to run {script_path.name}; waiting {wait:.0f}s for samples')
    time.sleep(wait)
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--script',
                        default=str(ROOT / 'assets' / 'kontakt' / 'load_the_gentleman.lua'))
    parser.add_argument('--wait', type=float, default=8.0)
    parser.add_argument('--list', action='store_true', help='just list windows')
    args = parser.parse_args()

    if args.list:
        for hwnd, title in _windows():
            print(f'{hwnd:>10}  {title}')
        return 0

    script_path = Path(args.script)
    if not script_path.exists():
        print(f'no such script: {script_path}')
        return 2
    return 0 if load_into_kontakt(script_path, args.wait) else 1


if __name__ == '__main__':
    raise SystemExit(main())
