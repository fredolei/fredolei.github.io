"""The single source of truth for which presets the shipped soundfont contains.

Imported by build-soundfont.py, verify-soundfont.py, and
check-soundfont-coverage.py. Duplicating this set would let the shipped font
and the CI guard drift apart. See
docs/superpowers/specs/2026-08-02-tab-player-improvements-design.md for why
these presets were chosen.
"""

# Preset set B, bank 0 melodic programs: every GM piano/EP (0-7), every organ
# (16-21), every guitar and bass (24-39), plus the remaining instruments the
# current transcriptions use.
#
# NOTE: this is what the shipped FONT CONTAINS. Do not confuse it with
# gplib.melodic_programs(), which reports what the TAB FILES USE. The guard's
# whole job is to assert the second is a subset of the first.
COVERED_PROGRAMS = (
    set(range(0, 8))
    | set(range(16, 22))
    | set(range(24, 40))
    | {40, 53, 54, 56, 62, 71, 86}
)

# Full (bank, program) set including the standard drum kit. Percussion is not
# coverage-checked, because drum tracks select a kit rather than a GM program.
PRESET_SET_B = {(0, program) for program in COVERED_PROGRAMS} | {(128, 0)}
