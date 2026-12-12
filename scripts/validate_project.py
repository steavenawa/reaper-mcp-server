"""Offline validation of a project file: chunk balance, IID uniqueness, media."""

from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

project = Path(sys.argv[1] if len(sys.argv) > 1
               else r'D:\DOCU\REAPER Media\ReaMind_Artcore_Piano_180.rpp')
text = project.read_text(encoding='utf-8', errors='replace')
lines = text.splitlines()

opens = sum(1 for line in lines if line.strip().startswith('<'))
closes = sum(1 for line in lines if line.strip().startswith('>'))
iids = re.findall(r'IID (\d+)', text)
duplicates = [key for key, count in collections.Counter(iids).items() if count > 1]
missing = [path for path in re.findall(r'FILE "(.+?)"', text)
           if not Path(path).exists()]

print(f'lines {len(lines)}')
print(f'chunks {opens} open / {closes} close -> '
      f'{"balanced" if opens == closes else "UNBALANCED"}')
print(f'items {text.count("<ITEM")}  iids {len(iids)}  duplicates {duplicates[:8]}')
print(f'missing media {len(missing)}')
for path in missing[:5]:
    print('  missing:', path)
