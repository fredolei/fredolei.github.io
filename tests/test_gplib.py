import io
import os
import zipfile

import pytest

import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))
import gplib


def make_gp(tmp_path, name, tracks):
    """tracks: list of (program:int, percussion:bool)"""
    parts = []
    for i, (program, perc) in enumerate(tracks):
        instrument_set = (
            "<InstrumentSet><Type>drumKit</Type></InstrumentSet>" if perc else ""
        )
        channel = 9 if perc else i
        parts.append(
            f'<Track id="{i}"><Name>T{i}</Name>{instrument_set}'
            f"<GeneralMidi><Program>{program}</Program>"
            f"<PrimaryChannel>{channel}</PrimaryChannel></GeneralMidi></Track>"
        )
    xml = "<GPIF><Tracks>" + "".join(parts) + "</Tracks></GPIF>"
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Content/score.gpif", xml)
    return str(path)


def test_track_programs_reads_melodic_track(tmp_path):
    path = make_gp(tmp_path, "a.gp", [(27, False)])
    assert gplib.track_programs(path) == [(27, False)]


def test_track_programs_flags_percussion_by_drumkit(tmp_path):
    path = make_gp(tmp_path, "b.gp", [(0, True)])
    assert gplib.track_programs(path) == [(0, True)]


def test_track_programs_multiple_tracks(tmp_path):
    path = make_gp(tmp_path, "c.gp", [(30, False), (33, False), (0, True)])
    assert gplib.track_programs(path) == [(30, False), (33, False), (0, True)]


def test_melodic_programs_excludes_percussion(tmp_path):
    make_gp(tmp_path, "d.gp", [(30, False), (0, True)])
    make_gp(tmp_path, "e.gp", [(53, False)])
    assert gplib.melodic_programs(str(tmp_path)) == {30, 53}


def test_iter_gp_files_finds_nested(tmp_path):
    sub = tmp_path / "MM"
    sub.mkdir()
    make_gp(sub, "01.gp", [(0, False)])
    found = list(gplib.iter_gp_files(str(tmp_path)))
    assert len(found) == 1
    assert found[0].endswith("01.gp")


def test_track_programs_raises_on_missing_gpif(tmp_path):
    path = tmp_path / "bad.gp"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("nothing.txt", "x")
    with pytest.raises(gplib.GpParseError):
        gplib.track_programs(str(path))


def make_gp_with_raw_xml(tmp_path, name, xml):
    """Create a .gp file with raw XML content (for out-of-track elements)."""
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Content/score.gpif", xml)
    return str(path)


def test_melodic_programs_excludes_percussion_with_drumkit(tmp_path):
    """Regression test: percussion tracks with drumKit should be excluded.

    Real tab library has tracks like Tambourine (program 54) marked with
    drumKit as percussion tracks. Their program value is meaningless and
    should not appear in melodic_programs output.
    """
    path = make_gp(tmp_path, "tamb.gp", [(54, True)])  # program 54, marked percussion with drumKit
    assert gplib.track_programs(path) == [(54, True)]
    assert gplib.melodic_programs(str(tmp_path)) == set()


def test_melodic_programs_ignores_programs_outside_tracks(tmp_path):
    """Regression test: <Program> elements outside <Track> blocks are ignored.

    A <Program> that genuinely sits outside every <Track> block (e.g. a
    stray top-level element) must not be picked up by melodic_programs.
    """
    xml = "<GPIF><Tracks><Track id=\"0\"><Name>Melody</Name>" \
          "<GeneralMidi><Program>30</Program><PrimaryChannel>0</PrimaryChannel>" \
          "</GeneralMidi></Track></Tracks>" \
          "<StrayTopLevel><Program>62</Program></StrayTopLevel></GPIF>"
    path = make_gp_with_raw_xml(tmp_path, "auto.gp", xml)
    # track_programs should only extract from Track elements, not siblings of Tracks
    assert gplib.track_programs(path) == [(30, False)]
    assert gplib.melodic_programs(str(tmp_path)) == {30}


def test_track_programs_reports_every_program_in_a_track(tmp_path):
    """Regression test: a track's <Sounds> list can declare multiple programs.

    Real .gp files carry several <Sound><MIDI><Program> entries per track
    (one per patch used via mid-song sound automations). Every declared
    program must be reported, not just the first.
    """
    xml = (
        "<GPIF><Tracks>"
        '<Track id="0"><Name><![CDATA[Electric Organ]]></Name>'
        "<InstrumentSet><Type>electricOrgan</Type></InstrumentSet>"
        "<Sounds>"
        "<Sound><MIDI><LSB>0</LSB><MSB>10</MSB><Program>19</Program></MIDI></Sound>"
        "<Sound><MIDI><LSB>0</LSB><MSB>0</MSB><Program>62</Program></MIDI></Sound>"
        "</Sounds>"
        "<MidiConnection><Port>0</Port><PrimaryChannel>6</PrimaryChannel>"
        "<SecondaryChannel>7</SecondaryChannel></MidiConnection>"
        "</Track>"
        "</Tracks></GPIF>"
    )
    path = make_gp_with_raw_xml(tmp_path, "multi.gp", xml)
    assert gplib.track_programs(path) == [(19, False), (62, False)]
    assert gplib.melodic_programs(str(tmp_path)) == {19, 62}


def test_track_programs_real_gp_structure_with_percussion(tmp_path):
    """A fixture modeling the real <Sounds>/<Sound>/<MIDI>/<Program> shape,
    alongside a percussion track using the same structure, to confirm
    multi-program extraction and percussion filtering both work on it.
    """
    xml = (
        "<GPIF><Tracks>"
        '<Track id="0"><Name><![CDATA[Electric Organ]]></Name>'
        "<InstrumentSet><Type>electricOrgan</Type></InstrumentSet>"
        "<Sounds>"
        "<Sound><MIDI><LSB>0</LSB><MSB>10</MSB><Program>19</Program></MIDI></Sound>"
        "<Sound><MIDI><LSB>0</LSB><MSB>0</MSB><Program>62</Program></MIDI></Sound>"
        "</Sounds>"
        "<MidiConnection><Port>0</Port><PrimaryChannel>6</PrimaryChannel>"
        "<SecondaryChannel>7</SecondaryChannel></MidiConnection>"
        "</Track>"
        '<Track id="1"><Name><![CDATA[Drumkit]]></Name>'
        "<InstrumentSet><Type>drumKit</Type></InstrumentSet>"
        "<Sounds>"
        "<Sound><MIDI><LSB>0</LSB><MSB>0</MSB><Program>54</Program></MIDI></Sound>"
        "</Sounds>"
        "<MidiConnection><Port>0</Port><PrimaryChannel>9</PrimaryChannel>"
        "<SecondaryChannel>10</SecondaryChannel></MidiConnection>"
        "</Track>"
        "</Tracks></GPIF>"
    )
    path = make_gp_with_raw_xml(tmp_path, "real.gp", xml)
    assert gplib.track_programs(path) == [(19, False), (62, False), (54, True)]
    assert gplib.melodic_programs(str(tmp_path)) == {19, 62}
