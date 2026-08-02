"""Read GM program numbers out of Guitar Pro (.gp) files.

A .gp file is a ZIP archive whose Content/*.gpif member is an XML score.
Percussion tracks carry a <Program> value too, but it is meaningless - drum
tracks select a kit, not a GM program - so callers filter them out.
"""

import os
import re
import zipfile

TRACK_RE = re.compile(r"<Track\b.*?</Track>", re.S)
PROGRAM_RE = re.compile(r"<Program>(\d+)</Program>")
PRIMARY_CHANNEL_RE = re.compile(r"<PrimaryChannel>(\d+)</PrimaryChannel>")

# MIDI reserves channel 9 (0-based) for percussion.
PERCUSSION_CHANNEL = 9


class GpParseError(Exception):
    """Raised when a .gp file has no readable score."""


def iter_gp_files(root):
    """Yield every .gp path under root, sorted for deterministic output."""
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            if name.endswith(".gp"):
                yield os.path.join(dirpath, name)


def _read_score_xml(gp_path):
    try:
        with zipfile.ZipFile(gp_path) as archive:
            members = [n for n in archive.namelist() if n.endswith(".gpif")]
            if not members:
                raise GpParseError("no .gpif member in %s" % gp_path)
            return archive.read(members[0]).decode("utf-8", "ignore")
    except zipfile.BadZipFile as exc:
        raise GpParseError("not a zip archive: %s" % gp_path) from exc


def _is_percussion(track_xml):
    if "drumKit" in track_xml or "Percussion" in track_xml:
        return True
    channel = PRIMARY_CHANNEL_RE.search(track_xml)
    return bool(channel) and int(channel.group(1)) == PERCUSSION_CHANNEL


def track_programs(gp_path):
    """Return [(program, is_percussion)] for every program declared in each track.

    A track's <Sounds> list can carry several <Sound><MIDI><Program> entries
    (one per patch used via mid-song <Automations Type="Sound"> changes), so a
    single track yields one entry per declared program, not just the first.
    """
    xml = _read_score_xml(gp_path)
    result = []
    for track_xml in TRACK_RE.findall(xml):
        programs = PROGRAM_RE.findall(track_xml)
        if not programs:
            continue
        is_percussion = _is_percussion(track_xml)
        for program in programs:
            result.append((int(program), is_percussion))
    return result


def melodic_programs(root):
    """Union of GM programs used by non-percussion tracks under root."""
    programs = set()
    for path in iter_gp_files(root):
        for program, is_percussion in track_programs(path):
            if not is_percussion:
                programs.add(program)
    return programs
