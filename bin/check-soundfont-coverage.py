#!/usr/bin/env python3
"""Fail if any transcription uses a GM program absent from the shipped bank.

The shipped soundfont is trimmed to preset set B (see
docs/superpowers/specs/2026-08-02-tab-player-improvements-design.md). Adding a
tab that uses an instrument outside that set would play silently in the
browser, so CI blocks it here instead.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gplib
from preset_set import COVERED_PROGRAMS

TABS_ROOT = "assets/tabs"


def main():
    if not os.path.isdir(TABS_ROOT):
        print("error: %s not found (run from the repo root)" % TABS_ROOT)
        return 1

    missing = {}
    for path in gplib.iter_gp_files(TABS_ROOT):
        for program, is_percussion in gplib.track_programs(path):
            if is_percussion or program in COVERED_PROGRAMS:
                continue
            missing.setdefault(program, []).append(path)

    if not missing:
        print("soundfont coverage OK - all programs present in the bank")
        return 0

    print("soundfont coverage FAILED - uncovered GM programs:")
    for program in sorted(missing):
        print("  program %d used by:" % program)
        for path in sorted(set(missing[program])):
            print("    %s" % path)
    print(
        "\nAdd these programs to COVERED_PROGRAMS in bin/preset_set.py,"
        "\nthen rebuild the font with bin/build-soundfont.py."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
