import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))
import sf3lib


def chunk(cid, payload):
    data = cid + struct.pack("<I", len(payload)) + payload
    if len(payload) % 2:
        data += b"\0"
    return data


def lst(list_type, payload):
    return chunk(b"LIST", list_type + payload)


def phdr_rec(name, program, bank, bag):
    return (
        name.encode().ljust(20, b"\0")
        + struct.pack("<HHH", program, bank, bag)
        + struct.pack("<III", 0, 0, 0)
    )


def inst_rec(name, bag):
    return name.encode().ljust(20, b"\0") + struct.pack("<H", bag)


def shdr_rec(name, start, end, sample_type, rate=44100,
             start_loop=None, end_loop=None, link=0):
    """Build a raw shdr record.

    dwStart/dwEnd (start/end) and dwStartloop/dwEndloop (start_loop/end_loop)
    live in different coordinate spaces in SF3: start/end are absolute
    compressed-byte offsets into smpl, while the loop points are decoded-PCM
    -frame offsets relative to the sample's own start. Callers that care
    about loop-point handling must pass start_loop/end_loop explicitly with
    small sample-relative values (as real SF3 data does) rather than relying
    on the start==start_loop default below, which coincidentally makes every
    loop delta 0 and would hide bugs that mix up the two coordinate spaces.
    """
    if start_loop is None:
        start_loop = start
    if end_loop is None:
        end_loop = end
    return (
        name.encode().ljust(20, b"\0")
        + struct.pack("<IIIII", start, end, start_loop, end_loop, rate)
        + struct.pack("<BbHH", 60, 0, link, sample_type)
    )


def bag_rec(gen, mod=0):
    return struct.pack("<HH", gen, mod)


def gen_rec(oper, amount):
    return struct.pack("<HH", oper, amount)


def build_sf(presets, pbags, pgens, insts, ibags, igens, shdrs, smpl):
    """Assemble a minimal but structurally valid soundfont."""
    info = lst(b"INFO", chunk(b"ifil", struct.pack("<HH", 2, 1)))
    sdta = lst(b"sdta", chunk(b"smpl", smpl))
    pdta = lst(
        b"pdta",
        chunk(b"phdr", b"".join(presets))
        + chunk(b"pbag", b"".join(pbags))
        + chunk(b"pmod", b"\0" * 10)
        + chunk(b"pgen", b"".join(pgens))
        + chunk(b"inst", b"".join(insts))
        + chunk(b"ibag", b"".join(ibags))
        + chunk(b"imod", b"\0" * 10)
        + chunk(b"igen", b"".join(igens))
        + chunk(b"shdr", b"".join(shdrs)),
    )
    body = b"sfbk" + info + sdta + pdta
    return b"RIFF" + struct.pack("<I", len(body)) + body


@pytest.fixture
def simple_font():
    """Two presets. Piano -> inst0 -> stereo pair (samples 0,1).
    Guitar -> inst1 -> mono sample 2."""
    smpl = b"A" * 100 + b"B" * 100 + b"C" * 50
    presets = [
        phdr_rec("Piano", 0, 0, 0),
        phdr_rec("Guitar", 27, 0, 1),
        phdr_rec("EOP", 0, 0, 2),
    ]
    pbags = [bag_rec(0), bag_rec(1), bag_rec(2)]
    pgens = [
        gen_rec(sf3lib.GEN_INSTRUMENT, 0),
        gen_rec(sf3lib.GEN_INSTRUMENT, 1),
        gen_rec(0, 0),
    ]
    insts = [inst_rec("PianoI", 0), inst_rec("GuitarI", 2), inst_rec("EOI", 3)]
    ibags = [bag_rec(0), bag_rec(2), bag_rec(4), bag_rec(5)]
    igens = [
        gen_rec(sf3lib.GEN_PAN, 0xFE0C),  # -500 as unsigned, hard left
        gen_rec(sf3lib.GEN_SAMPLE_ID, 0),
        gen_rec(sf3lib.GEN_PAN, 500),  # hard right
        gen_rec(sf3lib.GEN_SAMPLE_ID, 1),
        gen_rec(sf3lib.GEN_SAMPLE_ID, 2),
        gen_rec(0, 0),
    ]
    shdrs = [
        shdr_rec("pianoL", 0, 100, sf3lib.SAMPLE_TYPE_LEFT | sf3lib.SF3_COMPRESSED_FLAG,
                 start_loop=10, end_loop=90, link=1),
        shdr_rec("pianoR", 100, 200, sf3lib.SAMPLE_TYPE_RIGHT | sf3lib.SF3_COMPRESSED_FLAG,
                 start_loop=10, end_loop=90, link=0),
        # start_loop/end_loop are small sample-relative PCM-frame offsets,
        # deliberately nothing like start/end (200/250), matching real SF3
        # data (e.g. a compressed sample with start=0,end=11524 but
        # loopS=8,loopE=24343 -- larger than the compressed byte length).
        shdr_rec("gtr", 200, 250, sf3lib.SAMPLE_TYPE_MONO | sf3lib.SF3_COMPRESSED_FLAG,
                 start_loop=8, end_loop=41),
        shdr_rec("EOS", 0, 0, 0),
    ]
    return build_sf(presets, pbags, pgens, insts, ibags, igens, shdrs, smpl)


def test_parse_reads_presets(simple_font):
    sf = sf3lib.parse(simple_font)
    assert [(p.name, p.bank, p.program) for p in sf.presets] == [
        ("Piano", 0, 0),
        ("Guitar", 0, 27),
    ]


def test_parse_drops_terminal_preset_record(simple_font):
    sf = sf3lib.parse(simple_font)
    assert all(p.name != "EOP" for p in sf.presets)


def test_parse_reads_samples(simple_font):
    sf = sf3lib.parse(simple_font)
    assert [s.name for s in sf.samples] == ["pianoL", "pianoR", "gtr"]
    assert (sf.samples[0].start, sf.samples[0].end) == (0, 100)
    assert sf.samples[2].sample_type & sf3lib.SAMPLE_TYPE_MONO


def test_parse_reads_smpl(simple_font):
    sf = sf3lib.parse(simple_font)
    assert len(sf.smpl) == 250


def test_parse_rejects_non_riff():
    with pytest.raises(sf3lib.SoundFontError):
        sf3lib.parse(b"NOTARIFF" + b"\0" * 40)


def test_preset_instruments(simple_font):
    sf = sf3lib.parse(simple_font)
    assert sf3lib.preset_instruments(sf, 0) == {0}
    assert sf3lib.preset_instruments(sf, 1) == {1}


def test_instrument_samples_stereo_pair(simple_font):
    sf = sf3lib.parse(simple_font)
    assert sf3lib.instrument_samples(sf, 0) == {0, 1}
    assert sf3lib.instrument_samples(sf, 1) == {2}


def test_select_preset_indices_matches_bank_and_program(simple_font):
    sf = sf3lib.parse(simple_font)
    assert sf3lib.select_preset_indices(sf, {(0, 27)}) == [1]


def test_select_preset_indices_ignores_absent(simple_font):
    sf = sf3lib.parse(simple_font)
    assert sf3lib.select_preset_indices(sf, {(0, 99)}) == []


def test_samples_for_presets_unions(simple_font):
    sf = sf3lib.parse(simple_font)
    assert sf3lib.samples_for_presets(sf, [0, 1]) == {0, 1, 2}


def test_plan_monoization_drops_right_samples(simple_font):
    sf = sf3lib.parse(simple_font)
    plan = sf3lib.plan_monoization(sf, {0, 1, 2})
    assert plan.drop == {1}
    assert plan.keep == {0, 2}


def test_plan_monoization_keeps_mono_only_font(simple_font):
    sf = sf3lib.parse(simple_font)
    plan = sf3lib.plan_monoization(sf, {2})
    assert plan.drop == set()
    assert plan.keep == {2}


def test_retype_left_sample_becomes_mono(simple_font):
    sf = sf3lib.parse(simple_font)
    sf3lib.apply_monoization(sf, sf3lib.plan_monoization(sf, {0, 1, 2}))
    assert sf.samples[0].sample_type & sf3lib.SAMPLE_TYPE_MONO
    assert not sf.samples[0].sample_type & sf3lib.SAMPLE_TYPE_LEFT
    assert sf.samples[0].sample_link == 0
    # SF3 compression flag must survive
    assert sf.samples[0].sample_type & sf3lib.SF3_COMPRESSED_FLAG


def test_neutralize_pan_rewrites_generator(simple_font):
    sf = sf3lib.parse(simple_font)
    sf3lib.apply_monoization(sf, sf3lib.plan_monoization(sf, {0, 1, 2}))
    pans = [
        struct.unpack("<HH", g)[1]
        for g in sf.igen
        if struct.unpack("<HH", g)[0] == sf3lib.GEN_PAN
    ]
    assert all(p == 0 for p in pans), pans


def test_build_keeps_only_wanted_presets(simple_font):
    sf = sf3lib.parse(simple_font)
    out = sf3lib.build(sf, {(0, 27)})
    rebuilt = sf3lib.parse(out)
    assert [(p.bank, p.program) for p in rebuilt.presets] == [(0, 27)]


def test_build_preserves_preset_to_sample_mapping(simple_font):
    sf = sf3lib.parse(simple_font)
    out = sf3lib.build(sf, {(0, 27)})
    rebuilt = sf3lib.parse(out)
    samples = sf3lib.samples_for_presets(rebuilt, [0])
    assert len(samples) == 1
    assert rebuilt.samples[list(samples)[0]].name == "gtr"


def test_build_drops_unused_sample_data(simple_font):
    sf = sf3lib.parse(simple_font)
    out = sf3lib.build(sf, {(0, 27)})
    rebuilt = sf3lib.parse(out)
    # Only the 50-byte guitar sample should survive.
    assert len(rebuilt.smpl) == 50
    assert rebuilt.smpl == b"C" * 50


def test_build_monoizes_stereo_preset(simple_font):
    sf = sf3lib.parse(simple_font)
    out = sf3lib.build(sf, {(0, 0)})
    rebuilt = sf3lib.parse(out)
    assert [s.name for s in rebuilt.samples] == ["pianoL"]
    assert rebuilt.samples[0].sample_type & sf3lib.SAMPLE_TYPE_MONO
    assert len(rebuilt.smpl) == 100


def test_build_rewrites_sample_offsets(simple_font):
    sf = sf3lib.parse(simple_font)
    out = sf3lib.build(sf, {(0, 27)})
    rebuilt = sf3lib.parse(out)
    assert (rebuilt.samples[0].start, rebuilt.samples[0].end) == (0, 50)


def test_build_output_is_parseable_riff(simple_font):
    sf = sf3lib.parse(simple_font)
    out = sf3lib.build(sf, {(0, 0), (0, 27)})
    assert out[:4] == b"RIFF"
    assert out[8:12] == b"sfbk"
    assert struct.unpack("<I", out[4:8])[0] == len(out) - 8


# --- Finding 1: loop points must survive build() unchanged -----------------
#
# dwStart/dwEnd are absolute compressed-byte offsets into smpl; dwStartloop/
# dwEndloop are decoded-PCM-frame offsets relative to the sample's own start
# -- a different coordinate space. Trimming only moves where a sample's bytes
# sit inside smpl, never the sample's own data, so the loop points must pass
# through byte-for-byte. The old code computed
#     loop_start = new_start + max(0, sample.start_loop - sample.start)
# which, for "gtr" (start=200, start_loop=8), evaluates max(0, 8 - 200) = 0,
# so loop_start collapsed to new_start (0, since gtr is the only surviving
# sample) instead of the correct 8. This test fails against that old code:
# it asserts 8 and would instead see 0.
def test_build_preserves_loop_points_unchanged(simple_font):
    sf = sf3lib.parse(simple_font)
    out = sf3lib.build(sf, {(0, 27)})
    rebuilt = sf3lib.parse(out)
    assert len(rebuilt.samples) == 1
    sample = rebuilt.samples[0]
    assert sample.name == "gtr"
    assert (sample.start, sample.end) == (0, 50)
    assert (sample.start_loop, sample.end_loop) == (8, 41)


# --- Finding 2: sample_link must be remapped, not zeroed, for monoize=False
def test_build_stereo_remaps_sample_link():
    # Sample 0 is unreferenced by the selected preset and gets dropped,
    # which shifts the surviving samples' new indices (1->0, 2->1) so the
    # remap can't be mistaken for an identity map or a lucky coincidence.
    smpl = b"X" * 50 + b"A" * 100 + b"B" * 100
    presets = [phdr_rec("Piano", 0, 0, 0), phdr_rec("EOP", 0, 0, 1)]
    pbags = [bag_rec(0), bag_rec(1)]
    pgens = [gen_rec(sf3lib.GEN_INSTRUMENT, 0), gen_rec(0, 0)]
    insts = [inst_rec("PianoI", 0), inst_rec("EOI", 2)]
    ibags = [bag_rec(0), bag_rec(1), bag_rec(2)]
    igens = [
        gen_rec(sf3lib.GEN_SAMPLE_ID, 1),
        gen_rec(sf3lib.GEN_SAMPLE_ID, 2),
        gen_rec(0, 0),
    ]
    shdrs = [
        shdr_rec("unused", 0, 50, sf3lib.SAMPLE_TYPE_MONO),
        shdr_rec("pianoL", 50, 150, sf3lib.SAMPLE_TYPE_LEFT, link=2),
        shdr_rec("pianoR", 150, 250, sf3lib.SAMPLE_TYPE_RIGHT, link=1),
        shdr_rec("EOS", 0, 0, 0),
    ]
    raw = build_sf(presets, pbags, pgens, insts, ibags, igens, shdrs, smpl)
    sf = sf3lib.parse(raw)
    out = sf3lib.build(sf, {(0, 0)}, monoize=False)
    rebuilt = sf3lib.parse(out)

    names = [s.name for s in rebuilt.samples]
    assert names == ["pianoL", "pianoR"]
    left = rebuilt.samples[names.index("pianoL")]
    right = rebuilt.samples[names.index("pianoR")]
    # Correct remap: pianoL (new index 0) links to pianoR (new index 1),
    # and vice versa -- not the hardcoded 0 the old code always wrote.
    assert left.sample_link == names.index("pianoR")
    assert right.sample_link == names.index("pianoL")
    assert left.sample_link == 1
    assert left.sample_type & sf3lib.SAMPLE_TYPE_LEFT
    assert right.sample_type & sf3lib.SAMPLE_TYPE_RIGHT


def test_build_clears_link_and_stereo_flag_when_partner_dropped():
    # Only pianoL's preset is selected, so pianoR (its stereo partner) is
    # never referenced and is absent from the trimmed font. pianoL must not
    # be left pointing at a sample_link index that no longer exists, nor
    # claiming a stereo type it can no longer back up.
    smpl = b"A" * 100 + b"B" * 100
    presets = [phdr_rec("PianoL", 0, 0, 0), phdr_rec("EOP", 0, 0, 1)]
    pbags = [bag_rec(0), bag_rec(1)]
    pgens = [gen_rec(sf3lib.GEN_INSTRUMENT, 0), gen_rec(0, 0)]
    insts = [inst_rec("PianoLI", 0), inst_rec("EOI", 1)]
    ibags = [bag_rec(0), bag_rec(1)]
    igens = [gen_rec(sf3lib.GEN_SAMPLE_ID, 0), gen_rec(0, 0)]
    shdrs = [
        shdr_rec("pianoL", 0, 100, sf3lib.SAMPLE_TYPE_LEFT, link=1),
        shdr_rec("pianoR", 100, 200, sf3lib.SAMPLE_TYPE_RIGHT, link=0),
        shdr_rec("EOS", 0, 0, 0),
    ]
    raw = build_sf(presets, pbags, pgens, insts, ibags, igens, shdrs, smpl)
    sf = sf3lib.parse(raw)
    out = sf3lib.build(sf, {(0, 0)}, monoize=False)
    rebuilt = sf3lib.parse(out)
    assert len(rebuilt.samples) == 1
    sample = rebuilt.samples[0]
    assert sample.sample_link == 0
    assert not sample.sample_type & (sf3lib.SAMPLE_TYPE_LEFT | sf3lib.SAMPLE_TYPE_RIGHT)


# --- Finding 3: partial preset misses must raise, not silently drop --------
def test_build_raises_when_requested_preset_missing(simple_font):
    sf = sf3lib.parse(simple_font)
    with pytest.raises(sf3lib.SoundFontError):
        sf3lib.build(sf, {(0, 27), (5, 99)})


# --- Finding 4: an instrument left with zero surviving zones must raise ----
def test_build_raises_when_instrument_has_no_surviving_zones():
    # The instrument's only zone references a right-channel sample that
    # monoize=True discards, leaving the instrument with an empty bag range.
    smpl = b"B" * 100
    presets = [phdr_rec("Piano", 0, 0, 0), phdr_rec("EOP", 0, 0, 1)]
    pbags = [bag_rec(0), bag_rec(1)]
    pgens = [gen_rec(sf3lib.GEN_INSTRUMENT, 0), gen_rec(0, 0)]
    insts = [inst_rec("PianoI", 0), inst_rec("EOI", 1)]
    ibags = [bag_rec(0), bag_rec(1)]
    igens = [gen_rec(sf3lib.GEN_SAMPLE_ID, 0), gen_rec(0, 0)]
    shdrs = [
        shdr_rec("pianoR", 0, 100, sf3lib.SAMPLE_TYPE_RIGHT),
        shdr_rec("EOS", 0, 0, 0),
    ]
    raw = build_sf(presets, pbags, pgens, insts, ibags, igens, shdrs, smpl)
    sf = sf3lib.parse(raw)
    with pytest.raises(sf3lib.SoundFontError):
        sf3lib.build(sf, {(0, 0)}, monoize=True)


# --- SF2 (uncompressed) path -------------------------------------------------
# SF2 differs from SF3 in both coordinate spaces: dwStart/dwEnd are FRAME
# offsets rather than byte offsets, and loop points are ABSOLUTE rather than
# sample-relative. Every fixture above is SF3, which is precisely why the SF2
# path was unexercised.

def shdr_rec_loops(name, start, end, start_loop, end_loop, sample_type, rate=44100):
    return (
        name.encode().ljust(20, b"\0")
        + struct.pack("<IIIII", start, end, start_loop, end_loop, rate)
        + struct.pack("<BbHH", 60, 0, 0, sample_type)
    )


@pytest.fixture
def sf2_font():
    """Uncompressed SF2. Two mono samples; sample B has absolute loop points.
    smpl holds 100 frames (200 bytes): 'A'*100 then 'B'*100."""
    smpl = b"A" * 100 + b"B" * 100          # 50 frames each
    presets = [
        phdr_rec("Piano", 0, 0, 0),
        phdr_rec("Guitar", 27, 0, 1),
        phdr_rec("EOP", 0, 0, 2),
    ]
    pbags = [bag_rec(0), bag_rec(1), bag_rec(2)]
    pgens = [
        gen_rec(sf3lib.GEN_INSTRUMENT, 0),
        gen_rec(sf3lib.GEN_INSTRUMENT, 1),
        gen_rec(0, 0),
    ]
    insts = [inst_rec("PianoI", 0), inst_rec("GuitarI", 1), inst_rec("EOI", 2)]
    ibags = [bag_rec(0), bag_rec(1), bag_rec(2)]
    igens = [
        gen_rec(sf3lib.GEN_SAMPLE_ID, 0),
        gen_rec(sf3lib.GEN_SAMPLE_ID, 1),
        gen_rec(0, 0),
    ]
    shdrs = [
        shdr_rec_loops("pianoA", 0, 50, 10, 40, sf3lib.SAMPLE_TYPE_MONO),
        shdr_rec_loops("gtrB", 50, 100, 60, 90, sf3lib.SAMPLE_TYPE_MONO),
        shdr_rec_loops("EOS", 0, 0, 0, 0, 0),
    ]
    return build_sf(presets, pbags, pgens, insts, ibags, igens, shdrs, smpl)


def test_sf2_samples_are_not_flagged_compressed(sf2_font):
    sf = sf3lib.parse(sf2_font)
    assert not (sf.samples[0].sample_type & sf3lib.SF3_COMPRESSED_FLAG)


def test_sf2_build_copies_correct_pcm_bytes(sf2_font):
    """Frame offsets must be doubled to slice bytes. Treating them as byte
    offsets would copy the first half of sample A instead of sample B."""
    sf = sf3lib.parse(sf2_font)
    out = sf3lib.build(sf, {(0, 27)}, monoize=False)
    rebuilt = sf3lib.parse(out)
    s = rebuilt.samples[0]
    assert s.name == "gtrB"
    assert rebuilt.smpl[s.start * 2:s.end * 2] == b"B" * 100


def test_sf2_build_rebases_absolute_loop_points(sf2_font):
    """SF2 loop points are absolute, so moving the sample to offset 0 must
    shift them by the same delta. Passing them through (the SF3 rule) would
    leave loopS=60 pointing past the end of a 50-frame sample."""
    sf = sf3lib.parse(sf2_font)
    out = sf3lib.build(sf, {(0, 27)}, monoize=False)
    s = sf3lib.parse(out).samples[0]
    assert (s.start, s.end) == (0, 50)
    assert (s.start_loop, s.end_loop) == (10, 40)


def test_sf2_build_pads_between_samples(sf2_font):
    """SF2 requires >=46 zero frames after each sample so a looping voice
    cannot read into its neighbour."""
    sf = sf3lib.parse(sf2_font)
    out = sf3lib.build(sf, {(0, 0), (0, 27)}, monoize=False)
    rebuilt = sf3lib.parse(out)
    first, second = rebuilt.samples[0], rebuilt.samples[1]
    assert second.start - first.end >= sf3lib.SF2_PAD_FRAMES


def test_sf3_loop_points_still_pass_through_unchanged(simple_font):
    """Guard against 'fixing' SF3 the SF2 way."""
    sf = sf3lib.parse(simple_font)
    before = sf.samples[2].start_loop, sf.samples[2].end_loop
    out = sf3lib.build(sf, {(0, 27)})
    s = sf3lib.parse(out).samples[0]
    assert (s.start_loop, s.end_loop) == before
