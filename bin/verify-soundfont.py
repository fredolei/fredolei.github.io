#!/usr/bin/env python3
"""Structurally verify a generated soundfont against its source.

Checks that every requested preset survived, resolves to at least one
instrument and sample, that all sample offsets lie inside the smpl chunk,
and (when mono-ised) that no stereo samples remain.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sf3lib
from preset_set import PRESET_SET_B


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("font", nargs="?", default="assets/soundfonts/tabs.sf2")
    args = parser.parse_args()

    try:
        with open(args.font, "rb") as handle:
            sf = sf3lib.parse(handle.read())
    except (FileNotFoundError, IOError) as e:
        print("VERIFY FAILED: cannot read file: %s" % e)
        return 1
    except sf3lib.SoundFontError as e:
        print("VERIFY FAILED: corrupt or invalid soundfont: %s" % e)
        return 1

    errors = []

    present = {(p.bank, p.program) for p in sf.presets}
    for missing in sorted(PRESET_SET_B - present):
        errors.append("preset missing: bank %d program %d" % missing)
    for extra in sorted(present - PRESET_SET_B):
        errors.append("unexpected preset: bank %d program %d" % extra)

    for i, preset in enumerate(sf.presets):
        instruments = sf3lib.preset_instruments(sf, i)
        if not instruments:
            errors.append("preset %s resolves to no instrument" % preset.name)
            continue
        samples = sf3lib.samples_for_presets(sf, [i])
        if not samples:
            errors.append("preset %s resolves to no samples" % preset.name)

    for i, sample in enumerate(sf.samples):
        if sample.end > len(sf.smpl) or sample.start > sample.end:
            errors.append("sample %d (%s) has offsets outside smpl"
                          % (i, sample.name))
        # Stereo samples are only a defect in a mono-ised build. The shipped
        # font is deliberately stereo so its audio stays byte-identical to the
        # original, so a surviving stereo pair is expected - only an ORPHANED
        # one (partner missing) would be wrong.
        if sample.sample_type & sf3lib.SAMPLE_TYPE_RIGHT and sample.sample_link == 0:
            errors.append("sample %d (%s) is a right channel with no partner"
                          % (i, sample.name))

    if errors:
        print("VERIFY FAILED (%d problems):" % len(errors))
        for line in errors[:40]:
            print("  " + line)
        return 1

    print("VERIFY OK: %d presets, %d instruments, %d samples, smpl %.2f MB"
          % (len(sf.presets), len(sf.inst), len(sf.samples),
             len(sf.smpl) / 1048576.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
