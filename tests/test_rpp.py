"""RPP tokenizer and structural parser."""

from __future__ import annotations

from reamind.core.rpp import RppChunk, RppDoc, split_tokens


SAMPLE = """<REAPER_PROJECT 0.1 "7.86/win64" 0 0
  TEMPO 128 3 4
  <TRACK {GUID-A}
    NAME "lead track"
    VOLPAN 0.5 -0.25 -1 -1 1
    MUTESOLO 1 0 0
    ISBUS 0 0
    <ITEM
      POSITION 1.5
      LENGTH 4
      <SOURCE MIDI
        HASDATA 1 960 QN
        E 0 90 3c 64
        E 960 80 3c 40
        IGNTEMPO 0 128 3 4
      >
    >
  >
  <TRACK {GUID-B}
    NAME "bass"
  >
>
"""


def test_split_tokens_handles_quotes() -> None:
    assert split_tokens('NAME "my track"') == ['NAME', 'my track']
    assert split_tokens("NAME 'it\"s'") == ['NAME', 'it"s']
    assert split_tokens('E 0 90 3c 64') == ['E', '0', '90', '3c', '64']


def test_tree_structure_and_line_ranges() -> None:
    doc = RppDoc.from_text(SAMPLE)
    project = doc.project
    assert project is not None and project.name == 'REAPER_PROJECT'
    tracks = project.find_all('TRACK')
    assert len(tracks) == 2
    assert tracks[0].args == ['{GUID-A}']
    # Own lines exclude nested chunks.
    assert tracks[1].tokens('NAME') == ['bass']
    assert tracks[0].find('ITEM') is not None


def test_token_access_reads_scalars() -> None:
    doc = RppDoc.from_text(SAMPLE)
    track = doc.project.find_all('TRACK')[0]
    assert track.value_str('NAME') == 'lead track'
    assert track.value('VOLPAN', 0) == 0.5
    assert track.value('VOLPAN', 1) == -0.25
    assert track.value_int('MUTESOLO', 0) == 1
    assert track.value('TEMPO', 0) == 0.0   # TEMPO lives on the project, not here
    assert doc.project.value_int('TEMPO', 1) == 3


def test_body_preserves_order_for_fx_bypass() -> None:
    text = """<REAPER_PROJECT 0.1 "7" 0 0
  <TRACK {G}
    <FXCHAIN
      BYPASS 1 0 0
      <VST "VST3i: Synth" synth.vst3 0 "" 1
        AAAA
      >
      <VST "VST: ReaEQ" eq.dll 0 "" 0
        BBBB
      >
    >
  >
>
"""
    doc = RppDoc.from_text(text)
    chain = doc.project.find('TRACK').find('FXCHAIN')
    kinds = [entry.name if isinstance(entry, RppChunk) else 'line'
             for entry in chain.body]
    assert kinds[0] == 'line'
    assert kinds[1] == 'VST'
    assert kinds[2] == 'VST'


def test_splice_rebuilds_tree() -> None:
    doc = RppDoc.from_text(SAMPLE)
    track = doc.project.find_all('TRACK')[1]
    line = track.line_of('NAME')
    doc.splice(line, line + 1, ['    NAME "renamed"'])
    assert doc.project.find_all('TRACK')[1].value_str('NAME') == 'renamed'


def test_save_roundtrip(tmp_path) -> None:
    doc = RppDoc.from_text(SAMPLE)
    path = tmp_path / 'sample.rpp'
    doc.save(path)
    assert RppDoc.load(path).to_text() == doc.to_text()
