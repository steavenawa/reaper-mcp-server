"""ReaMind - AI-assisted MIDI composition workstation on top of REAPER.

The package is split along one axis: *what the music is* (``core``, ``theory``),
*how good it is* (``analysis``, ``critic``) and *how it gets into REAPER*
(``reaper``, ``synth``). The MCP server and the CLI are thin shells over those.

Lineage: this project started as a fork of dschuler36/reaper-mcp-server (MIT).
The RPP tokenizer and the mixing-analysis idea come from there; everything else
- the note model, the theory engine, the style classifier, the critic/repair
loop and the live REAPER bridge - is new.
"""

__version__ = "0.1.0"

from .core.model import Note, Part, Project, TempoMap, Track  # noqa: F401
