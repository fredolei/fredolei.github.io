"""Parse, trim, and rewrite SoundFont2 / SoundFont3 banks.

Layout notes that matter for correctness:

* A soundfont is RIFF: "RIFF <size> sfbk" wrapping three LIST chunks - INFO,
  sdta (containing smpl), and pdta (nine record arrays).
* Every record array ends with a terminal sentinel (EOP / EOI / EOS) whose
  only purpose is to bound the previous record's range. It is not an entry.
* Indices are implicit and range-based: preset i owns pbag[bag_i:bag_{i+1}].
  Deleting any record therefore invalidates every later index, which is why
  trimming means rebuilding all arrays rather than splicing them.
* In SF3, shdr start/end are BYTE offsets into the Ogg-compressed smpl chunk,
  and sample_type carries the 0x10 flag. In SF2 they are sample-frame counts.
"""

import struct

PHDR_SIZE = 38
PBAG_SIZE = 4
PMOD_SIZE = 10
PGEN_SIZE = 4
INST_SIZE = 22
IBAG_SIZE = 4
IMOD_SIZE = 10
IGEN_SIZE = 4
SHDR_SIZE = 46

SAMPLE_TYPE_MONO = 1
SAMPLE_TYPE_RIGHT = 2
SAMPLE_TYPE_LEFT = 4
SF3_COMPRESSED_FLAG = 0x10

# SF2 requires at least 46 zero sample-frames between consecutive samples so a
# looping voice cannot read into its neighbour. SF3 needs no such padding.
SF2_PAD_FRAMES = 46

GEN_PAN = 17
GEN_INSTRUMENT = 41
GEN_SAMPLE_ID = 53


class SoundFontError(Exception):
    """Raised when the input is not a usable soundfont."""


class Preset(object):
    __slots__ = ("name", "program", "bank", "bag_index")

    def __init__(self, name, program, bank, bag_index):
        self.name = name
        self.program = program
        self.bank = bank
        self.bag_index = bag_index


class Sample(object):
    __slots__ = (
        "name", "start", "end", "start_loop", "end_loop", "sample_rate",
        "original_pitch", "pitch_correction", "sample_link", "sample_type",
    )

    def __init__(self, **kwargs):
        for key in self.__slots__:
            setattr(self, key, kwargs[key])


class SoundFont(object):
    def __init__(self):
        self.info = b""
        self.presets = []
        self.pbag = []
        self.pmod = []
        self.pgen = []
        self.inst = []
        self.ibag = []
        self.imod = []
        self.igen = []
        self.samples = []
        self.smpl = b""
        # Terminal sentinel records, preserved verbatim for rewriting.
        self.term_phdr = b""
        self.term_inst = b""
        self.term_shdr = b""


def _split_chunks(data, offset, end):
    """Map chunk id -> (start, end) for one level of a RIFF container."""
    found = {}
    while offset < end - 8:
        cid = data[offset:offset + 4]
        size = struct.unpack("<I", data[offset + 4:offset + 8])[0]
        body = offset + 8
        if cid == b"LIST":
            found[data[body:body + 4]] = (body + 4, body + size)
        else:
            found[cid] = (body, body + size)
        offset = body + size + (size & 1)
    return found


def _records(data, span, size):
    start, end = span
    count = (end - start) // size
    return [data[start + i * size:start + (i + 1) * size] for i in range(count)]


def _decode_name(raw):
    return raw.split(b"\0")[0].decode("latin1")


def parse(data):
    if data[:4] != b"RIFF" or data[8:12] != b"sfbk":
        raise SoundFontError("not a RIFF/sfbk soundfont")

    top = _split_chunks(data, 12, len(data))
    if b"pdta" not in top:
        raise SoundFontError("missing pdta chunk")

    sf = SoundFont()
    if b"INFO" in top:
        sf.info = data[top[b"INFO"][0]:top[b"INFO"][1]]

    if b"sdta" in top:
        sdta = _split_chunks(data, top[b"sdta"][0], top[b"sdta"][1])
        if b"smpl" in sdta:
            sf.smpl = data[sdta[b"smpl"][0]:sdta[b"smpl"][1]]

    pdta = _split_chunks(data, top[b"pdta"][0], top[b"pdta"][1])
    for required in (b"phdr", b"pbag", b"pgen", b"inst", b"ibag", b"igen", b"shdr"):
        if required not in pdta:
            raise SoundFontError("missing %s chunk" % required.decode())

    phdr_raw = _records(data, pdta[b"phdr"], PHDR_SIZE)
    sf.term_phdr = phdr_raw[-1]
    for raw in phdr_raw[:-1]:
        program, bank, bag = struct.unpack("<HHH", raw[20:26])
        sf.presets.append(Preset(_decode_name(raw[:20]), program, bank, bag))

    sf.pbag = _records(data, pdta[b"pbag"], PBAG_SIZE)
    sf.pgen = _records(data, pdta[b"pgen"], PGEN_SIZE)
    sf.pmod = _records(data, pdta[b"pmod"], PMOD_SIZE)
    sf.igen = _records(data, pdta[b"igen"], IGEN_SIZE)
    sf.ibag = _records(data, pdta[b"ibag"], IBAG_SIZE)
    sf.imod = _records(data, pdta[b"imod"], IMOD_SIZE)

    inst_raw = _records(data, pdta[b"inst"], INST_SIZE)
    sf.term_inst = inst_raw[-1]
    sf.inst = inst_raw[:-1]

    shdr_raw = _records(data, pdta[b"shdr"], SHDR_SIZE)
    sf.term_shdr = shdr_raw[-1]
    for raw in shdr_raw[:-1]:
        start, end, start_loop, end_loop, rate = struct.unpack("<IIIII", raw[20:40])
        pitch, correction, link, stype = struct.unpack("<BbHH", raw[40:46])
        sf.samples.append(Sample(
            name=_decode_name(raw[:20]), start=start, end=end,
            start_loop=start_loop, end_loop=end_loop, sample_rate=rate,
            original_pitch=pitch, pitch_correction=correction,
            sample_link=link, sample_type=stype,
        ))

    return sf


def instrument_bag_index(sf, index):
    return struct.unpack("<H", sf.inst[index][20:22])[0]


def _bag_range(bags, start, stop):
    """Yield generator-index ranges for bags[start:stop]."""
    for i in range(start, stop):
        gen_start = struct.unpack("<H", bags[i][:2])[0]
        if i + 1 < len(bags):
            gen_stop = struct.unpack("<H", bags[i + 1][:2])[0]
        else:
            gen_stop = gen_start
        yield gen_start, gen_stop


def preset_instruments(sf, preset_index):
    """Instrument indices referenced by a preset's zones."""
    start = sf.presets[preset_index].bag_index
    if preset_index + 1 < len(sf.presets):
        stop = sf.presets[preset_index + 1].bag_index
    else:
        stop = struct.unpack("<H", sf.term_phdr[24:26])[0]

    found = set()
    for gen_start, gen_stop in _bag_range(sf.pbag, start, stop):
        for g in range(gen_start, min(gen_stop, len(sf.pgen))):
            oper, amount = struct.unpack("<HH", sf.pgen[g])
            if oper == GEN_INSTRUMENT:
                found.add(amount)
    return found


def instrument_samples(sf, inst_index):
    """Sample indices referenced by an instrument's zones."""
    start = instrument_bag_index(sf, inst_index)
    if inst_index + 1 < len(sf.inst):
        stop = instrument_bag_index(sf, inst_index + 1)
    else:
        stop = struct.unpack("<H", sf.term_inst[20:22])[0]

    found = set()
    for gen_start, gen_stop in _bag_range(sf.ibag, start, stop):
        for g in range(gen_start, min(gen_stop, len(sf.igen))):
            oper, amount = struct.unpack("<HH", sf.igen[g])
            if oper == GEN_SAMPLE_ID:
                found.add(amount)
    return found


def select_preset_indices(sf, wanted):
    """Indices of presets whose (bank, program) is in wanted, in file order."""
    return [
        i for i, preset in enumerate(sf.presets)
        if (preset.bank, preset.program) in wanted
    ]


def samples_for_presets(sf, preset_indices):
    found = set()
    for preset_index in preset_indices:
        for inst_index in preset_instruments(sf, preset_index):
            if inst_index < len(sf.inst):
                found |= instrument_samples(sf, inst_index)
    return found


class MonoPlan(object):
    __slots__ = ("keep", "drop")

    def __init__(self, keep, drop):
        self.keep = keep
        self.drop = drop


def plan_monoization(sf, sample_indices):
    """Split samples into those to keep and the right-channel ones to drop."""
    keep, drop = set(), set()
    for index in sample_indices:
        if sf.samples[index].sample_type & SAMPLE_TYPE_RIGHT:
            drop.add(index)
        else:
            keep.add(index)
    return MonoPlan(keep, drop)


def apply_monoization(sf, plan):
    """Retype surviving stereo-left samples as mono and centre all panning.

    Panning must be neutralised: a left sample whose zone still carries
    pan -500 would play only in the left ear once its right twin is gone.
    """
    for index in plan.keep:
        sample = sf.samples[index]
        compressed = sample.sample_type & SF3_COMPRESSED_FLAG
        sample.sample_type = SAMPLE_TYPE_MONO | compressed
        sample.sample_link = 0

    for i, raw in enumerate(sf.igen):
        oper, _amount = struct.unpack("<HH", raw)
        if oper == GEN_PAN:
            sf.igen[i] = struct.pack("<HH", GEN_PAN, 0)


def _chunk(cid, payload):
    data = cid + struct.pack("<I", len(payload)) + payload
    if len(payload) % 2:
        data += b"\0"
    return data


def _list(list_type, payload):
    return _chunk(b"LIST", list_type + payload)


def _encode_name(name):
    return name.encode("latin1", "replace")[:20].ljust(20, b"\0")


def _instrument_zones(sf, inst_index):
    """[(gen_start, gen_stop)] for each zone of an instrument."""
    start = instrument_bag_index(sf, inst_index)
    if inst_index + 1 < len(sf.inst):
        stop = instrument_bag_index(sf, inst_index + 1)
    else:
        stop = struct.unpack("<H", sf.term_inst[20:22])[0]
    return list(_bag_range(sf.ibag, start, stop))


def _preset_zones(sf, preset_index):
    start = sf.presets[preset_index].bag_index
    if preset_index + 1 < len(sf.presets):
        stop = sf.presets[preset_index + 1].bag_index
    else:
        stop = struct.unpack("<H", sf.term_phdr[24:26])[0]
    return list(_bag_range(sf.pbag, start, stop))


def build(sf, wanted, monoize=True):
    """Return a new soundfont containing only the wanted (bank, program) presets."""
    preset_indices = select_preset_indices(sf, wanted)
    if not preset_indices:
        raise SoundFontError("no presets matched the requested set")

    found_pairs = {(sf.presets[i].bank, sf.presets[i].program) for i in preset_indices}
    missing_pairs = wanted - found_pairs
    if missing_pairs:
        raise SoundFontError(
            "requested presets not found in source: %s"
            % ", ".join("(bank %d, program %d)" % pair for pair in sorted(missing_pairs))
        )

    inst_indices = sorted({
        i for p in preset_indices for i in preset_instruments(sf, p)
        if i < len(sf.inst)
    })
    sample_indices = samples_for_presets(sf, preset_indices)

    if monoize:
        plan = plan_monoization(sf, sample_indices)
        apply_monoization(sf, plan)
        kept_samples = plan.keep
    else:
        kept_samples = set(sample_indices)

    # --- samples ---------------------------------------------------------
    # Build the old-index -> new-index map first: sample_link remapping
    # (below) needs to know the full membership before assigning any one
    # sample's record, since a link may point to a sample later in order.
    sample_map = {old_index: new_index
                  for new_index, old_index in enumerate(sorted(kept_samples))}

    new_smpl = bytearray()
    new_shdr = []
    for old_index in sorted(kept_samples):
        sample = sf.samples[old_index]

        # SF2 and SF3 use DIFFERENT coordinate spaces, and getting this wrong
        # produces a font that loads fine and plays garbage or silence:
        #
        #   SF3 (Ogg-compressed):  dwStart/dwEnd are BYTE offsets into smpl;
        #     dwStartloop/dwEndloop are frame offsets RELATIVE to the sample,
        #     so they pass through untouched.
        #   SF2 (uncompressed):    dwStart/dwEnd are FRAME offsets (x2 for
        #     bytes); dwStartloop/dwEndloop are ABSOLUTE frame offsets, so they
        #     must be rebased onto the sample's new position. SF2 also requires
        #     at least 46 zero frames of padding between samples.
        if sample.sample_type & SF3_COMPRESSED_FLAG:
            blob = sf.smpl[sample.start:sample.end]
            new_start = len(new_smpl)
            new_smpl += blob
            new_end = len(new_smpl)
            loop_start = sample.start_loop
            loop_end = sample.end_loop
        else:
            blob = sf.smpl[sample.start * 2:sample.end * 2]
            new_start = len(new_smpl) // 2
            new_smpl += blob + b"\0" * (SF2_PAD_FRAMES * 2)
            new_end = new_start + (sample.end - sample.start)
            loop_start = new_start + max(0, sample.start_loop - sample.start)
            loop_end = new_start + max(0, sample.end_loop - sample.start)

        sample_type = sample.sample_type
        if monoize:
            # apply_monoization() already cleared sample_link to 0 and
            # retyped surviving samples as mono; keep it zeroed here.
            sample_link = 0
        elif sample.sample_link in sample_map:
            sample_link = sample_map[sample.sample_link]
        else:
            # The linked partner did not survive trimming: don't leave this
            # sample claiming a stereo partner that doesn't exist.
            sample_link = 0
            sample_type &= ~(SAMPLE_TYPE_LEFT | SAMPLE_TYPE_RIGHT)
            sample_type |= SAMPLE_TYPE_MONO

        new_shdr.append(
            _encode_name(sample.name)
            + struct.pack("<IIIII", new_start, new_end, loop_start, loop_end,
                          sample.sample_rate)
            + struct.pack("<BbHH", sample.original_pitch, sample.pitch_correction,
                          sample_link, sample_type)
        )
    new_shdr.append(_encode_name("EOS") + b"\0" * 26)

    # --- instruments -----------------------------------------------------
    inst_map = {}
    new_inst = []
    new_ibag = []
    new_igen = []
    for old_index in inst_indices:
        inst_map[old_index] = len(new_inst)
        new_inst.append(sf.inst[old_index][:20] + struct.pack("<H", len(new_ibag)))
        ibag_start = len(new_ibag)
        for gen_start, gen_stop in _instrument_zones(sf, old_index):
            zone = sf.igen[gen_start:min(gen_stop, len(sf.igen))]
            sample_ids = [
                struct.unpack("<HH", g)[1] for g in zone
                if struct.unpack("<HH", g)[0] == GEN_SAMPLE_ID
            ]
            # Drop zones whose sample was discarded (right channel).
            if sample_ids and sample_ids[0] not in sample_map:
                continue
            bag_start = len(new_igen)
            for raw in zone:
                oper, amount = struct.unpack("<HH", raw)
                if oper == GEN_SAMPLE_ID:
                    amount = sample_map[amount]
                new_igen.append(struct.pack("<HH", oper, amount))
            new_ibag.append(struct.pack("<HH", bag_start, 0))
        if len(new_ibag) == ibag_start:
            # Every zone referenced a discarded (right-channel) sample: the
            # instrument would build "successfully" but play silently. This
            # means the mono-isation logic mishandled it.
            raise SoundFontError(
                "instrument %s has no surviving zones after trimming"
                % _decode_name(sf.inst[old_index][:20])
            )
    new_inst.append(_encode_name("EOI") + struct.pack("<H", len(new_ibag)))
    new_ibag.append(struct.pack("<HH", len(new_igen), 0))
    new_igen.append(struct.pack("<HH", 0, 0))

    # --- presets ---------------------------------------------------------
    new_phdr = []
    new_pbag = []
    new_pgen = []
    for old_index in preset_indices:
        preset = sf.presets[old_index]
        new_phdr.append(
            _encode_name(preset.name)
            + struct.pack("<HHH", preset.program, preset.bank, len(new_pbag))
            + struct.pack("<III", 0, 0, 0)
        )
        for gen_start, gen_stop in _preset_zones(sf, old_index):
            zone = sf.pgen[gen_start:min(gen_stop, len(sf.pgen))]
            inst_ids = [
                struct.unpack("<HH", g)[1] for g in zone
                if struct.unpack("<HH", g)[0] == GEN_INSTRUMENT
            ]
            if inst_ids and inst_ids[0] not in inst_map:
                continue
            bag_start = len(new_pgen)
            for raw in zone:
                oper, amount = struct.unpack("<HH", raw)
                if oper == GEN_INSTRUMENT:
                    amount = inst_map[amount]
                new_pgen.append(struct.pack("<HH", oper, amount))
            new_pbag.append(struct.pack("<HH", bag_start, 0))
    new_phdr.append(
        _encode_name("EOP") + struct.pack("<HHH", 0, 0, len(new_pbag))
        + struct.pack("<III", 0, 0, 0)
    )
    new_pbag.append(struct.pack("<HH", len(new_pgen), 0))
    new_pgen.append(struct.pack("<HH", 0, 0))

    # --- assemble --------------------------------------------------------
    info = sf.info if sf.info else _chunk(b"ifil", struct.pack("<HH", 2, 1))
    pdta = (
        _chunk(b"phdr", b"".join(new_phdr))
        + _chunk(b"pbag", b"".join(new_pbag))
        + _chunk(b"pmod", b"\0" * PMOD_SIZE)
        + _chunk(b"pgen", b"".join(new_pgen))
        + _chunk(b"inst", b"".join(new_inst))
        + _chunk(b"ibag", b"".join(new_ibag))
        + _chunk(b"imod", b"\0" * IMOD_SIZE)
        + _chunk(b"igen", b"".join(new_igen))
        + _chunk(b"shdr", b"".join(new_shdr))
    )
    body = (
        b"sfbk"
        + _list(b"INFO", info)
        + _list(b"sdta", _chunk(b"smpl", bytes(new_smpl)))
        + _list(b"pdta", pdta)
    )
    return b"RIFF" + struct.pack("<I", len(body)) + body
