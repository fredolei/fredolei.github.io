#!/usr/bin/env python3
"""Extract per-track volume automation from .gp files into a JSON sidecar.

Guitar Pro does not store mixer moves as <Automation><Type>Volume</Type>.
It keeps a 16-slot <ChannelStrip><Parameters> array per track and automates
individual slots as DSPParam_NN. Slot 12 is volume and slot 11 is pan --
confirmed against alphaTab's own gpif writer, which emits
"... {balance/16} {volume/16}" at exactly those indices.

alphaTab has no DSPParam handling at all, so these moves are silently dropped
on import. This script lifts them out at build time so the player can apply
them itself.

Two volume curves are extracted:
  * per-track  -- <Track><RSE><ChannelStrip> slot 12 (DSPParam_12)
  * master     -- <MasterTrack> slot 0 (DSPParam_00)

Slot identification for the master strip is by elimination: DSPParam_01 is a
constant 0.5 in every file (centre pan) while DSPParam_00 sweeps 0.2-0.8 like
a fader.

Pan is deliberately NOT emitted. alphaTab 1.6.3 exposes no balance API
(no changeTrackBalance / setChannelBalance), so there is nothing to apply it to.

Values are left as the raw 0..1 fader positions. The player converts them to a
RELATIVE gesture against whatever base volume a track ends up with, so a
hardcoded volume override still sets the level while the automation supplies
the shape:

    applied_mix_volume = (base_volume / 16) * (value / initial_value)

Usage:
    python3 bin/extract-automations.py [-o assets/tabs/automations.json]
"""

import argparse
import json
import os
import re
import sys
import zipfile

TABS_ROOT = "assets/tabs"
TRACK_VOLUME_SLOT = "DSPParam_12"
MASTER_VOLUME_SLOT = "DSPParam_00"

MASTER_TRACK_RE = re.compile(r"<MasterTrack>.*?</MasterTrack>", re.S)
TRACK_RE = re.compile(r'<Track id="(\d+)">.*?</Track>', re.S)
NAME_RE = re.compile(r"<Name>([^<]*)</Name>")
PARAMS_RE = re.compile(r"<Parameters>([^<]+)</Parameters>")
AUTOMATION_RE = re.compile(r"<Automation>.*?</Automation>", re.S)
TYPE_RE = re.compile(r"<Type>([^<]+)</Type>")
BAR_RE = re.compile(r"<Bar>(\d+)</Bar>")
POSITION_RE = re.compile(r"<Position>([\d.]+)</Position>")
VALUE_RE = re.compile(r"<Value>([-\d.]+)</Value>")
LINEAR_RE = re.compile(r"<Linear>(true|false)</Linear>")


def read_score(gp_path):
    with zipfile.ZipFile(gp_path) as archive:
        members = [n for n in archive.namelist() if n.endswith(".gpif")]
        if not members:
            raise ValueError("no .gpif in %s" % gp_path)
        return archive.read(members[0]).decode("utf-8", "ignore")


def volume_automation(xml, slot, use_parameters=True):
    """Return (initial_value, [points]) for one track, or (None, []).

    initial_value is the track's NOMINAL fader position - Parameters[12], the
    level the strip sits at with no automation. It is the reference the player
    divides by, so a track whose automation never leaves it produces a ratio of
    exactly 1.0 and changes nothing.

    It must NOT be taken from the bar-0 automation point. SR/SS/07's Electric
    Organ opens with a fade-in (0.4 ramping to 0.795 inside bar 0) while its
    strip sits at 0.795. Treating 0.4 as the reference made the rest of the song
    (0.795/0.4)**3 = 7.85x too loud, which clamped the track to full volume and
    looked like track automation overriding the master fade.

    The master strip has no Parameters array, so callers pass
    use_parameters=False and its bar-0 value is used instead.
    """
    points = []
    for raw in AUTOMATION_RE.findall(xml):
        kind = TYPE_RE.search(raw)
        if not kind or kind.group(1) != slot:
            continue
        bar, value = BAR_RE.search(raw), VALUE_RE.search(raw)
        if not (bar and value):
            continue
        position = POSITION_RE.search(raw)
        linear = LINEAR_RE.search(raw)
        points.append({
            "bar": int(bar.group(1)),
            "pos": float(position.group(1)) if position else 0.0,
            "value": float(value.group(1)),
            "linear": bool(linear and linear.group(1) == "true"),
        })

    initial = None
    if use_parameters:
        params = PARAMS_RE.search(xml)
        if params:
            fields = params.group(1).split()
            if len(fields) >= 13:
                initial = float(fields[12])

    points.sort(key=lambda p: (p["bar"], p["pos"]))
    if initial is None:
        at_zero = [p for p in points if p["bar"] == 0 and p["pos"] == 0.0]
        if at_zero:
            initial = at_zero[0]["value"]
    return initial, points


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", default="assets/tabs/automations.json")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    if not os.path.isdir(TABS_ROOT):
        print("error: %s not found (run from the repo root)" % TABS_ROOT)
        return 1

    result = {}
    moves = 0
    for dirpath, _dirnames, filenames in os.walk(TABS_ROOT):
        for name in sorted(filenames):
            if not name.endswith(".gp"):
                continue
            path = os.path.join(dirpath, name)
            key = os.path.relpath(path, TABS_ROOT).replace(os.sep, "/")
            xml = read_score(path)

            entry = {}

            master_xml = MASTER_TRACK_RE.search(xml)
            if master_xml:
                m_initial, m_points = volume_automation(
                    master_xml.group(0), MASTER_VOLUME_SLOT, use_parameters=False)
                m_moving = [p for p in m_points
                            if not (p["bar"] == 0 and p["pos"] == 0.0)]
                if m_moving and m_initial and m_initial > 0:
                    entry["master"] = {"initial": m_initial, "points": m_points}
                    moves += len(m_moving)

            tracks = []
            for order, match in enumerate(TRACK_RE.finditer(xml)):
                body = match.group(0)
                initial, points = volume_automation(body, TRACK_VOLUME_SLOT)
                # Only tracks that actually move are worth shipping; a single
                # bar-0 point is just the mixer setting alphaTab already reads.
                moving = [p for p in points if not (p["bar"] == 0 and p["pos"] == 0.0)]
                if not moving or initial is None or initial <= 0:
                    continue
                track_name = NAME_RE.search(body)
                tracks.append({
                    "index": order,
                    "name": track_name.group(1) if track_name else "",
                    "initial": initial,
                    "points": points,
                })
                moves += len(moving)
            if tracks:
                entry["tracks"] = tracks
            if entry:
                result[key] = entry

    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(result, handle, separators=(",", ":"), sort_keys=True)

    if not args.quiet:
        size = os.path.getsize(args.output)
        print("wrote %s (%d bytes)" % (args.output, size))
        n_master = sum(1 for v in result.values() if "master" in v)
        n_tracks = sum(len(v.get("tracks", [])) for v in result.values())
        print("  %d songs (%d with master volume), %d automated tracks, %d moves"
              % (len(result), n_master, n_tracks, moves))
    return 0


if __name__ == "__main__":
    sys.exit(main())
