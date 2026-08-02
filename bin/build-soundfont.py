#!/usr/bin/env python3
"""Trim the site's soundfont to the presets it actually needs.

Usage:
    python3 bin/build-soundfont.py assets/soundfonts/font.sf2 [-o assets/soundfonts/tabs.sf2]

Produces a 38-preset bank (~13.3 MB) from the site's 31.7 MB JNSGM font by
dropping the ~100 presets nothing references. Sample data is copied verbatim,
so the instruments the tabs use sound EXACTLY as they did before.

Defaults to stereo: the source is already ~95%% mono, so mono-isation would
save almost nothing while changing the sound.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sf3lib
from preset_set import PRESET_SET_B

MAX_OUTPUT_BYTES = 20 * 1024 * 1024


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="path to the full source soundfont (SF2 or SF3)")
    parser.add_argument("-o", "--output", default="assets/soundfonts/tabs.sf2")
    parser.add_argument("--mono", action="store_true",
                        help="drop right-channel samples (JNSGM is already 95%% mono, "
                             "so this saves almost nothing and alters the sound)")
    args = parser.parse_args()

    with open(args.source, "rb") as handle:
        data = handle.read()
    print("source: %s (%.2f MB)" % (args.source, len(data) / 1048576.0))

    sf = sf3lib.parse(data)
    print("parsed: %d presets, %d instruments, %d samples"
          % (len(sf.presets), len(sf.inst), len(sf.samples)))

    out = sf3lib.build(sf, PRESET_SET_B, monoize=args.mono)
    print("output: %d presets, %.2f MB" % (len(PRESET_SET_B), len(out) / 1048576.0))

    if len(out) > MAX_OUTPUT_BYTES:
        print("error: output exceeds the %d MB budget"
              % (MAX_OUTPUT_BYTES // 1048576))
        return 1

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    with open(args.output, "wb") as handle:
        handle.write(out)
    print("wrote %s" % args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
