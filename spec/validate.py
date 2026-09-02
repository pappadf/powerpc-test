#!/usr/bin/env python3
"""Structural validator for powerpc-test vector files, format 1.0.

Checks a vector file (``.json`` or ``.json.gz``) against spec/FORMAT.md.  It is
deliberately **dependency-free**: it implements the whole of FORMAT.md itself,
including the constraints JSON Schema cannot express (``count`` agreement,
exception/final consistency, opcode bytes absent from ``initial.mem``, memory
window confinement, ``undefined``/``final`` disjointness, ``flags.timing``
agreement).

If the third-party ``jsonschema`` package happens to be importable it is used
as an *additional* cross-check against spec/vector.schema.json; if it is not,
validation still runs to completion and nothing is skipped silently.

Usage:
    validate.py FILE_OR_DIR [FILE_OR_DIR ...]
    validate.py --selftest [DIR]        # default DIR: spec/examples
    validate.py --lenient FILE          # apply reader tolerances (lower-case
                                        # hex, "_" separators) instead of the
                                        # strict emitter rules

Exit status: 0 if every file validated, non-zero otherwise.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys

FORMAT_MAJOR = 1

# --------------------------------------------------------------------------
# The closed vocabulary (FORMAT.md section 3 / DECISIONS.md section 3).
# --------------------------------------------------------------------------

# THE VOCABULARY IS PER-CORE, because the state is.  Everything the 32-bit
# PowerPC architecture defines is common to all five cores the oracle models;
# what differs is the implementation-specific tail -- the 601's MQ, RTC and
# single unified BAT array against the later cores' time base, split
# IBAT/DBAT arrays and their own HID, breakpoint, performance monitor and
# thermal registers.  A vector is only meaningful against the core it was
# generated from, which is why provenance.model.core names it; see core_of().
#
# Keep in step with generator/core/state.py, which is the generator's copy of
# the same vocabulary, and with powerpc-sail c/harness.c, which is what the
# harness will actually name.

# name -> width in bits, for the plain 32-bit scalar keys, common to all cores
SCALAR32_COMMON = [
    "cia", "nia", "lr", "ctr", "msr", "srr0", "srr1", "dar", "dsisr",
    "dec", "sdr1", "ear",
]

# The implementation-specific scalar tail, per core.
SCALAR32_CORE = {
    "p601": ["rtcu", "rtcl", "mq", "hid0", "hid1", "iabr", "dabr", "pir"],
    "p603": ["tbu", "tbl", "hid0", "iabr", "hid1",
             "dmiss", "imiss", "dcmp", "icmp", "hash1", "hash2", "rpa"],
    "p604": ["tbu", "tbl", "hid0", "iabr", "dabr", "pir",
             "mmcr0", "pmc1", "pmc2", "sia", "sda"],
    "p604e": ["tbu", "tbl", "hid0", "iabr", "dabr", "hid1", "pir",
              "mmcr0", "mmcr1", "pmc1", "pmc2", "pmc3", "pmc4", "sia", "sda"],
    "p750": ["tbu", "tbl", "hid0", "iabr", "dabr", "hid1",
             "mmcr0", "mmcr1", "pmc1", "pmc2", "pmc3", "pmc4", "sia",
             "l2cr", "thrm1", "thrm2", "thrm3", "ictc"],
}

# key -> (max index, width in bits), common to all cores
INDEXED_COMMON = {
    "gpr": (31, 32),
    "fpr": (31, 64),
    "cr": (7, 4),
    "sprg": (3, 32),
    "sr": (15, 32),
}

# The BAT arrays: ONE unified array on the 601, split instruction and data
# arrays on every later core (MPCFPE32B section 7.5 against MPC601UM 6.7).
INDEXED_CORE = {
    "p601": {"batu": (3, 32), "batl": (3, 32)},
    "_ppc32": {"ibatu": (3, 32), "ibatl": (3, 32),
               "dbatu": (3, 32), "dbatl": (3, 32)},
}

CORES = tuple(SCALAR32_CORE)

#: The core a file is taken to describe when provenance does not say.  Vectors
#: released before provenance.model.core existed are all 601 vectors, and the
#: field stays optional so that they keep validating.
DEFAULT_CORE = "p601"


def _scalars(core):
    return SCALAR32_COMMON + SCALAR32_CORE[core]


def _indexed(core):
    d = dict(INDEXED_COMMON)
    d.update(INDEXED_CORE["p601" if core == "p601" else "_ppc32"])
    return d


def core_of(prov):
    """Which core a vector file describes, from its provenance."""
    if isinstance(prov, dict):
        model = prov.get("model")
        if isinstance(model, dict):
            c = model.get("core")
            if isinstance(c, str) and c in SCALAR32_CORE:
                return c
    return DEFAULT_CORE


# The 601's tables, kept under the original names: they are what the
# module-level derived constants below are built from, and the 601 remains the
# default core.
SCALAR32 = _scalars(DEFAULT_CORE)
INDEXED = _indexed(DEFAULT_CORE)

XER_FIELDS = {"so": 1, "ov": 1, "ca": 1, "cmpb": 8, "bc": 7}

# The 601's FPSCR fields. VXSOFT (manual bit 21), VXSQRT (22) and NI (29)
# are unimplemented there (MPC601UM Table 2-1) but exist on every later core
# (MPCFPE32B Table 2-4), so the vocabulary is per-core -- fpscr_fields()
# splices them in, in bit order (FORMAT.md 3.3).
FPSCR_FIELDS = {
    "fx": 1, "fex": 1, "vx": 1, "ox": 1, "ux": 1, "zx": 1, "xx": 1,
    "vxsnan": 1, "vxisi": 1, "vxidi": 1, "vxzdz": 1, "vximz": 1, "vxvc": 1,
    "fr": 1, "fi": 1, "fprf": 5, "vxcvi": 1,
    "ve": 1, "oe": 1, "ue": 1, "ze": 1, "xe": 1, "rn": 2,
}


def fpscr_fields(core=DEFAULT_CORE):
    if core == "p601":
        return FPSCR_FIELDS
    out = {}
    for f, w in FPSCR_FIELDS.items():
        if f == "vxcvi":
            out["vxsoft"] = 1
            out["vxsqrt"] = 1
        if f == "rn":
            out["ni"] = 1
        out[f] = w
    return out

def state_keys(core=DEFAULT_CORE):
    return (set(_scalars(core)) | set(_indexed(core))
            | {"xer", "fpscr", "reservation", "mem"})


STATE_KEYS = state_keys(DEFAULT_CORE)

VECTOR_KEYS_REQUIRED = {"name", "opcode", "initial", "final",
                        "undefined", "exception", "flags"}
VECTOR_KEYS_OPTIONAL = {"asm", "reads", "writes", "accesses"}

PROV_KEYS_REQUIRED = {"generator", "model", "seed", "generated", "mem_window",
                      "tier", "normative", "instruction", "count"}

TIERS = {"smoke", "full", "mmu", "model-choice", "soak"}
CORE_TIERS = {"smoke", "full"}

EXC_KEYS = {"vector", "srr0", "srr1", "dar", "dsisr", "msr_after"}

# Canonical ordering of the flat vocabulary, used for deterministic reporting
# and mirrored by RUNNING.md section 10.
def flat_order(core=DEFAULT_CORE):
    """Canonical ordering of one core's flat vocabulary."""
    bats = ([f"{p}{i}" for p in ("batu", "batl") for i in range(4)]
            if core == "p601"
            else [f"{p}{i}"
                  for p in ("ibatu", "ibatl", "dbatu", "dbatl")
                  for i in range(4)])
    return (
        [f"gpr{i}" for i in range(32)]
        + [f"fpr{i}" for i in range(32)]
        + [f"cr{i}" for i in range(8)]
        + [f"xer.{f}" for f in ("so", "ov", "ca", "cmpb", "bc")]
        + [f"fpscr.{f}" for f in fpscr_fields(core)]
        + ["cia", "nia", "lr", "ctr", "msr", "srr0", "srr1", "dar", "dsisr"]
        + [f"sprg{i}" for i in range(4)]
        + ["dec", "sdr1", "ear"]
        + [f"sr{i}" for i in range(16)]
        + bats
        + SCALAR32_CORE[core]
        + ["reservation"]
    )


FLAT_ORDER = flat_order(DEFAULT_CORE)
FLAT_SET = set(FLAT_ORDER)

MEM_FLAT_RE = re.compile(r"^mem:0x([0-9A-Fa-f_]{1,16})\+([1-9][0-9]*)$")

# Which MSR bits each core implements (core_msr_implemented in
# powerpc-sail model/cores/*/): the 601 has no POW, TGPR, ILE, BE, PM, RI or
# LE; the 603 adds all but PM; the 604, 604e and 750 add all but TGPR.
MSR_IMPLEMENTED_BY_CORE = {
    "p601":  0x0000FD70,
    "p603":  0x0007FF73,
    "p604":  0x0005FF77,
    "p604e": 0x0005FF77,
    "p750":  0x0005FF77,
}
MSR_IMPLEMENTED = MSR_IMPLEMENTED_BY_CORE[DEFAULT_CORE]
MSR_IT = 1 << 5
MSR_DT = 1 << 4
MSR_EP = 1 << 6

RESERVED_LOW = (0x00000000, 0x00002FFF)   # exception vector page(s)

# Each core's implemented exception vector offsets (core_exception_vector in
# powerpc-sail model/cores/*/).  The 601 is the odd one out at both ends: it
# adds 0x00A00 (I/O controller interface error) and 0x02000 (run mode, which
# is also where it sends MSR[SE] tracing), and it does not use the
# architecture's 0x00D00 trace vector at all.
_EXC_ARCH = {0x00100, 0x00200, 0x00300, 0x00400, 0x00500, 0x00600,
             0x00700, 0x00800, 0x00900, 0x00C00}
EXC_OFFSETS_BY_CORE = {
    "p601":  _EXC_ARCH | {0x00A00, 0x02000},
    "p603":  _EXC_ARCH | {0x00D00, 0x01000, 0x01100, 0x01200, 0x01300, 0x01400},
    "p604":  _EXC_ARCH | {0x00D00, 0x00F00, 0x01300, 0x01400},
    "p604e": _EXC_ARCH | {0x00D00, 0x00F00, 0x01300, 0x01400},
    "p750":  _EXC_ARCH | {0x00D00, 0x00F00, 0x01300, 0x01400, 0x01700},
}
EXC_OFFSETS = EXC_OFFSETS_BY_CORE[DEFAULT_CORE]

TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
MNEMONIC_RE = re.compile(r"^[a-z][a-z0-9]*\.?$")
STEM_RE = re.compile(r"^[a-z][a-z0-9]*(_dot)?$")


# --------------------------------------------------------------------------


class Report:
    def __init__(self, path):
        self.path = path
        self.errors = []

    def err(self, where, msg):
        self.errors.append(f"{where}: {msg}")

    @property
    def ok(self):
        return not self.errors


def load(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rb") as fh:
        raw = fh.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError("file starts with a UTF-8 BOM; FORMAT.md 1.4 forbids it")
    text = raw.decode("utf-8")
    if b"\r\n" in raw:
        raise ValueError("file contains CRLF line endings; FORMAT.md 1.4 requires LF")
    return json.loads(text)


# ---- value checking -------------------------------------------------------


def check_hex(rep, where, value, bits, lenient):
    """Validate one hex string of the given bit width. Returns int or None."""
    if not isinstance(value, str):
        rep.err(where, f"expected a hex string, got {type(value).__name__}")
        return None
    digits = (bits + 3) // 4
    body = value[2:] if value[:2] == "0x" else None
    if body is None:
        rep.err(where, f"{value!r} is missing the '0x' prefix")
        return None
    if lenient:
        body = body.replace("_", "")
    if not body:
        rep.err(where, f"{value!r} has no hex digits")
        return None
    allowed = "0123456789ABCDEFabcdef" if lenient else "0123456789ABCDEF"
    bad = [c for c in body if c not in allowed]
    if bad:
        rep.err(where, f"{value!r} contains illegal character {bad[0]!r}"
                       + ("" if lenient else " (emitted files use upper-case hex"
                                             " and no underscores)"))
        return None
    if len(body) != digits:
        rep.err(where, f"{value!r} must be zero-padded to exactly {digits} "
                       f"hex digit(s) for a {bits}-bit element")
        return None
    n = int(body, 16)
    if n >= (1 << bits):
        rep.err(where, f"{value!r} exceeds the {bits}-bit field range")
        return None
    return n


def check_bytes(rep, where, value, lenient):
    if not isinstance(value, str):
        rep.err(where, "mem 'bytes' must be a string")
        return None
    body = value.replace("_", "") if lenient else value
    allowed = "0123456789ABCDEFabcdef" if lenient else "0123456789ABCDEF"
    if not body or any(c not in allowed for c in body):
        rep.err(where, f"{value!r} is not a run of hex digit pairs")
        return None
    if len(body) % 2:
        rep.err(where, f"{value!r} has an odd number of hex digits")
        return None
    return len(body) // 2


# ---- state objects --------------------------------------------------------


def check_state(rep, where, state, lenient, core=DEFAULT_CORE):
    """Validate a state object. Returns (flat_names_present, mem_ranges)."""
    present = set()
    mem_ranges = []
    if not isinstance(state, dict):
        rep.err(where, "must be an object")
        return present, mem_ranges

    scalars = _scalars(core)
    indexed = _indexed(core)
    keys = state_keys(core)

    for key, val in state.items():
        sub = f"{where}.{key}"
        if key not in keys:
            rep.err(sub, f"unknown state key {key!r} for core {core}; the "
                         f"vocabulary is closed (FORMAT.md 3)")
            continue

        if key in scalars:
            check_hex(rep, sub, val, 32, lenient)
            present.add(key)

        elif key in indexed:
            maxidx, bits = indexed[key]
            if not isinstance(val, dict):
                rep.err(sub, "must be an object keyed by decimal index")
                continue
            for idx, v in val.items():
                if not re.fullmatch(r"0|[1-9][0-9]*", idx) or int(idx) > maxidx:
                    rep.err(f"{sub}.{idx}", f"index must be a decimal 0..{maxidx} "
                                            f"with no leading zeros")
                    continue
                check_hex(rep, f"{sub}.{idx}", v, bits, lenient)
                present.add(f"{key}{int(idx)}")

        elif key in ("xer", "fpscr"):
            table = XER_FIELDS if key == "xer" else fpscr_fields(core)
            if not isinstance(val, dict):
                rep.err(sub, "must be an object of named fields")
                continue
            if not val:
                rep.err(sub, "must not be empty; omit the key instead")
            for f, v in val.items():
                if f not in table:
                    extra = (" (fpcc is not a name: it is fprf[3:0])"
                             if key == "fpscr" and f == "fpcc" else "")
                    rep.err(f"{sub}.{f}", f"unknown {key} field {f!r}"
                                          f"{extra}; see FORMAT.md 3.{2 if key == 'xer' else 3}")
                    continue
                check_hex(rep, f"{sub}.{f}", v, table[f], lenient)
                present.add(f"{key}.{f}")

        elif key == "reservation":
            if not isinstance(val, dict):
                rep.err(sub, "must be an object")
                continue
            for k in val:
                if k == "addr":
                    rep.err(f"{sub}.addr", "the reservation has NO address in v1: "
                                           "the 601's stwcx. succeeds on the flag "
                                           "alone, so the reserved address is not "
                                           "observable from one processor "
                                           "(FORMAT.md 3.4)")
                elif k != "valid":
                    rep.err(f"{sub}.{k}", f"unknown reservation key {k!r}")
            if "valid" not in val:
                rep.err(sub, "missing required key 'valid'")
            elif not isinstance(val["valid"], bool):
                rep.err(f"{sub}.valid", "must be a JSON boolean")
            present.add("reservation")

        elif key == "mem":
            if not isinstance(val, list):
                rep.err(sub, "must be an array")
                continue
            for i, ent in enumerate(val):
                esub = f"{sub}[{i}]"
                if not isinstance(ent, dict):
                    rep.err(esub, "must be an object")
                    continue
                for k in ent:
                    if k not in ("addr", "bytes"):
                        rep.err(f"{esub}.{k}", f"unknown mem entry key {k!r}")
                if "addr" not in ent or "bytes" not in ent:
                    rep.err(esub, "requires both 'addr' and 'bytes'")
                    continue
                a = check_hex(rep, f"{esub}.addr", ent["addr"], 32, lenient)
                n = check_bytes(rep, f"{esub}.bytes", ent["bytes"], lenient)
                if a is not None and n is not None:
                    mem_ranges.append((a, n, esub))

    # overlap check
    ordered = sorted(mem_ranges)
    for (a1, n1, s1), (a2, _n2, s2) in zip(ordered, ordered[1:]):
        if a1 + n1 > a2:
            rep.err(s2, f"mem entry at 0x{a2:08X} overlaps {s1} "
                        f"(0x{a1:08X}+{n1}); entries must be disjoint")

    return present, mem_ranges


# ---- flat names -----------------------------------------------------------


def check_flat_list(rep, where, names, lenient, core=DEFAULT_CORE):
    """Validate a reads/writes/undefined array. Returns the set of names."""
    out = set()
    if not isinstance(names, list):
        rep.err(where, "must be an array of flat element names")
        return out
    for i, nm in enumerate(names):
        sub = f"{where}[{i}]"
        if not isinstance(nm, str):
            rep.err(sub, "must be a string")
            continue
        if nm in out:
            rep.err(sub, f"duplicate element name {nm!r}")
            continue
        if nm in set(flat_order(core)):
            out.add(nm)
            continue
        m = MEM_FLAT_RE.match(nm)
        if m:
            body = m.group(1).replace("_", "") if lenient else m.group(1)
            if len(body) != 8 or (not lenient and body != body.upper()):
                rep.err(sub, f"{nm!r}: the address must be 8 upper-case hex "
                             f"digits, e.g. mem:0x00100010+4")
            else:
                out.add(nm)
            continue
        rep.err(sub, f"unknown element name {nm!r}; the flat vocabulary is "
                     f"closed (FORMAT.md 3.1)")
    return out


# ---- one vector -----------------------------------------------------------


def check_vector(rep, where, vec, prov, lenient):
    if not isinstance(vec, dict):
        rep.err(where, "must be an object")
        return

    for k in vec:
        if k not in VECTOR_KEYS_REQUIRED | VECTOR_KEYS_OPTIONAL:
            rep.err(f"{where}.{k}", f"unknown vector key {k!r}")
    for k in sorted(VECTOR_KEYS_REQUIRED - set(vec)):
        rep.err(where, f"missing required key {k!r}")

    if "name" in vec and (not isinstance(vec["name"], str) or not vec["name"]):
        rep.err(f"{where}.name", "must be a non-empty string")
    if "asm" in vec and not isinstance(vec["asm"], str):
        rep.err(f"{where}.asm", "must be a string")

    opcode = check_hex(rep, f"{where}.opcode", vec.get("opcode"), 32, lenient) \
        if "opcode" in vec else None

    base = size = None
    win = prov.get("mem_window") if isinstance(prov, dict) else None
    if isinstance(win, dict):
        b = win.get("base")
        s = win.get("size")
        if isinstance(b, str) and isinstance(s, str):
            try:
                base = int(b.replace("_", "")[2:], 16)
                size = int(s.replace("_", "")[2:], 16)
            except ValueError:
                base = size = None

    def in_window(addr, n=1):
        if base is None:
            return True
        return base <= addr and addr + n <= base + size

    core = core_of(prov)
    order = flat_order(core)
    flat_set = set(order)

    ini_present, ini_mem = check_state(rep, f"{where}.initial",
                                       vec.get("initial", {}), lenient, core)
    fin_present, fin_mem = check_state(rep, f"{where}.final",
                                       vec.get("final", {}), lenient, core)

    ini = vec.get("initial") if isinstance(vec.get("initial"), dict) else {}
    fin = vec.get("final") if isinstance(vec.get("final"), dict) else {}

    # --- cia / nia asymmetry (FORMAT.md 4.2)
    if "cia" not in ini:
        rep.err(f"{where}.initial", "must list 'cia'")
    if "msr" not in ini:
        rep.err(f"{where}.initial", "must list 'msr' (it is read by every step)")
    if "nia" in ini:
        rep.err(f"{where}.initial.nia", "'nia' is a final-only key: the pre-step "
                                        "NIA is consumed as the fetch pointer and "
                                        "cannot influence the result (FORMAT.md 4.2)")
    if "nia" not in fin:
        rep.err(f"{where}.final", "must list 'nia'")
    if "cia" in fin:
        rep.err(f"{where}.final.cia", "'cia' is an initial-only key: after the step "
                                      "CIA tautologically equals initial.cia "
                                      "(FORMAT.md 4.2)")

    cia = None
    if isinstance(ini.get("cia"), str):
        cia = check_hex(rep, f"{where}.initial.cia", ini["cia"], 32, lenient)
    if cia is not None:
        if cia % 4:
            rep.err(f"{where}.initial.cia", f"0x{cia:08X} is not 4-byte aligned")
        if not in_window(cia, 4):
            rep.err(f"{where}.initial.cia",
                    f"0x{cia:08X}..+4 is outside the declared memory window "
                    f"(FORMAT.md 7.2)")

    # --- address-derived outputs (FORMAT.md 7.2 names `dar` explicitly).
    # A written DAR carries the faulting access's effective address, so a
    # value outside the window proves the vector computed an address the
    # window contract says no vector touches. Checked at width 1: the
    # ACCESS's span is the accesses list's business (above); the DAR itself
    # is one address. `final` is the authority; the redundant exception
    # object is cross-checked against it elsewhere.
    if isinstance(fin.get("dar"), str):
        dar = check_hex(rep, f"{where}.final.dar", fin["dar"], 32, lenient)
        if dar is not None and not in_window(dar):
            rep.err(f"{where}.final.dar",
                    f"0x{dar:08X} is outside the declared memory window -- an "
                    f"address-derived output must lie inside it (FORMAT.md 7.2)")

    msr = None
    if isinstance(ini.get("msr"), str):
        msr = check_hex(rep, f"{where}.initial.msr", ini["msr"], 32, lenient)
    msr_implemented = MSR_IMPLEMENTED_BY_CORE[core]
    if msr is not None and msr & ~msr_implemented:
        rep.err(f"{where}.initial.msr",
                f"0x{msr:08X} sets bits outside {core}'s implemented MSR "
                f"(0x{msr_implemented:08X}); "
                f"reserved MSR bits read as zero on the 601")

    tier = prov.get("tier") if isinstance(prov, dict) else None
    if tier in CORE_TIERS and msr is not None:
        if msr & (MSR_IT | MSR_DT):
            rep.err(f"{where}.initial.msr",
                    f"core-family vectors run with MSR[IT]=MSR[DT]=0 "
                    f"(translation off); 0x{msr:08X} enables translation "
                    f"(FORMAT.md 7.3)")

    # --- memory window / reserved region / opcode placement
    #
    # `undefined` may name a memory range too (`mem:0xADDR+N`), and those names
    # were previously unchecked -- a generator that fabricated an address for a
    # store that never happened could name the exception-vector page here and
    # pass every other rule. A location the vector declares undefined is a
    # location it claims the instruction wrote, so it is bound by exactly the
    # same window and reserved-range rules as `final.mem`.
    undef_mem = []
    for nm in (vec.get("undefined") or []):
        m = re.match(r"^mem:0x([0-9A-Fa-f]{8})\+([1-9][0-9]*)$", nm) \
            if isinstance(nm, str) else None
        if m:
            undef_mem.append((int(m.group(1), 16), int(m.group(2)),
                              f"{where}.undefined"))

    # A byte range may not be stated in `final.mem` and declared undefined at
    # the same time: a value and "no value is defined" are contradictory. The
    # register form of this rule is checked above; the memory form was missing,
    # and a generator emitted a contradictory `stfs` vector that every check
    # here passed. The reference runner caught it, which is the right outcome
    # but the wrong place -- a vector file should not need a runner to be
    # judged well-formed.
    for ua, un, _ in undef_mem:
        for fa, fn, fsub in fin_mem:
            if fa < ua + un and ua < fa + fn:
                rep.err(f"{where}.undefined",
                        f"0x{ua:08X}+{un} is declared undefined but "
                        f"{fsub} states bytes at 0x{fa:08X}+{fn}; a value and "
                        f"'no value is defined' are contradictory "
                        f"(FORMAT.md 4.8)")

    for a, n, sub in ini_mem + fin_mem + undef_mem:
        if not in_window(a, n):
            rep.err(sub, f"0x{a:08X}+{n} lies outside the declared memory window")
        if a <= RESERVED_LOW[1] and a + n - 1 >= RESERVED_LOW[0]:
            rep.err(sub, f"0x{a:08X}+{n} targets the reserved exception-vector "
                         f"range 0x{RESERVED_LOW[0]:08X}-0x{RESERVED_LOW[1]:08X} "
                         f"(FORMAT.md 7.2)")
    if cia is not None:
        for a, n, sub in ini_mem:
            if a < cia + 4 and cia < a + n:
                rep.err(sub, f"initial.mem covers 0x{a:08X}+{n}, which overlaps the "
                             f"4 opcode bytes at cia (0x{cia:08X}); the runner places "
                             f"the opcode itself (decision D1, FORMAT.md 5)")

    # --- accesses
    if "accesses" in vec:
        acc = vec["accesses"]
        if not isinstance(acc, list):
            rep.err(f"{where}.accesses", "must be an array")
        else:
            for i, a in enumerate(acc):
                sub = f"{where}.accesses[{i}]"
                if not isinstance(a, dict):
                    rep.err(sub, "must be an object")
                    continue
                for k in a:
                    if k not in ("kind", "addr", "width"):
                        rep.err(f"{sub}.{k}", f"unknown access key {k!r}")
                if set(a) < {"kind", "addr", "width"}:
                    rep.err(sub, "requires 'kind', 'addr' and 'width'")
                    continue
                if a.get("kind") not in ("read", "write"):
                    rep.err(f"{sub}.kind", "must be 'read' or 'write'; instruction "
                                           "fetch is never listed (FORMAT.md 4.5)")
                if a.get("width") not in (1, 2, 4, 8):
                    rep.err(f"{sub}.width", "must be 1, 2, 4 or 8")
                addr = check_hex(rep, f"{sub}.addr", a.get("addr"), 32, lenient)
                w = a.get("width") if a.get("width") in (1, 2, 4, 8) else 1
                if addr is not None:
                    if not in_window(addr, w):
                        rep.err(sub, f"0x{addr:08X}+{w} lies outside the memory window")
                    if addr <= RESERVED_LOW[1]:
                        rep.err(sub, f"0x{addr:08X} targets the reserved "
                                     f"exception-vector range")

    # --- flat lists
    reads = check_flat_list(rep, f"{where}.reads", vec["reads"], lenient, core) \
        if "reads" in vec else None
    writes = check_flat_list(rep, f"{where}.writes", vec["writes"], lenient, core) \
        if "writes" in vec else None
    undef = check_flat_list(rep, f"{where}.undefined", vec["undefined"], lenient, core) \
        if "undefined" in vec else set()

    overlap = undef & fin_present
    for nm in sorted(overlap, key=lambda n: order.index(n) if n in flat_set else 1 << 30):
        rep.err(f"{where}.undefined",
                f"{nm!r} is listed in both 'final' and 'undefined': a value and "
                f"'no value is defined' are contradictory (FORMAT.md 4.8)")

    if writes is not None:
        # memory names are excluded: a generator may coalesce byte ranges
        # differently between final.mem and the flat write-set.
        stated = {n for n in (fin_present | undef) if n in flat_set}
        for nm in sorted(stated - writes, key=order.index):
            rep.err(f"{where}.writes",
                    f"{nm!r} is stated as an output but is absent from 'writes'; "
                    f"a value can only be stated if it was written (FORMAT.md 4.4)")

    # --- exception
    if "exception" in vec:
        exc = vec["exception"]
        if exc is None:
            pass
        elif not isinstance(exc, dict):
            rep.err(f"{where}.exception", "must be null or an object")
        else:
            for k in exc:
                if k not in EXC_KEYS:
                    rep.err(f"{where}.exception.{k}", f"unknown exception key {k!r}")
            for k in sorted(EXC_KEYS - set(exc)):
                rep.err(f"{where}.exception", f"missing required key {k!r}")

            vecaddr = check_hex(rep, f"{where}.exception.vector",
                                exc.get("vector"), 32, lenient)
            if vecaddr is not None:
                prefix = vecaddr & 0xFFF00000
                offset = vecaddr & 0x000FFFFF
                if prefix not in (0x00000000, 0xFFF00000):
                    rep.err(f"{where}.exception.vector",
                            f"0x{vecaddr:08X} is neither in the EP=0 (0x000n_nnnn) "
                            f"nor the EP=1 (0xFFFn_nnnn) vector space")
                elif offset not in EXC_OFFSETS_BY_CORE[core]:
                    rep.err(f"{where}.exception.vector",
                            f"offset 0x{offset:05X} is not an exception vector the "
                            f"601 implements (FORMAT.md 4.7)")
                if tier in CORE_TIERS and prefix == 0xFFF00000:
                    rep.err(f"{where}.exception.vector",
                            "MSR[EP]=1 exception vectors are model-only "
                            "(0xFFF0_xxxx is ROM on real hardware) and belong in "
                            "the model-choice tier (FORMAT.md 7.3)")
                if msr is not None:
                    want = 0xFFF00000 if (msr & MSR_EP) else 0x00000000
                    if prefix != want:
                        rep.err(f"{where}.exception.vector",
                                f"prefix 0x{prefix:08X} disagrees with "
                                f"initial MSR[EP]={1 if msr & MSR_EP else 0}")

            # redundancy consistency with final (FORMAT.md 4.6)
            for ekey, fkey in (("vector", "nia"), ("srr0", "srr0"),
                               ("srr1", "srr1"), ("msr_after", "msr")):
                ev = exc.get(ekey)
                fv = fin.get(fkey)
                if fv is None:
                    rep.err(f"{where}.final",
                            f"an exception-taking vector must list {fkey!r} "
                            f"(it is written by take_exception)")
                elif isinstance(ev, str) and _norm(ev, lenient) != _norm(fv, lenient):
                    rep.err(f"{where}.exception.{ekey}",
                            f"{ev} disagrees with final.{fkey} = {fv}; the "
                            f"exception object is redundant with 'final' and must "
                            f"agree with it (FORMAT.md 4.6)")
            for ekey in ("dar", "dsisr"):
                ev = exc.get(ekey)
                fv = fin.get(ekey)
                if ev is None and fv is not None:
                    rep.err(f"{where}.final.{ekey}",
                            f"exception.{ekey} is null but final.{ekey} is present")
                elif isinstance(ev, str):
                    if fv is None:
                        rep.err(f"{where}.final",
                                f"exception.{ekey} is {ev} but final.{ekey} is absent")
                    elif _norm(ev, lenient) != _norm(fv, lenient):
                        rep.err(f"{where}.exception.{ekey}",
                                f"{ev} disagrees with final.{ekey} = {fv}")
                elif ev is not None:
                    rep.err(f"{where}.exception.{ekey}", "must be a hex string or null")

            resv = ini.get("reservation")
            if isinstance(resv, dict) and resv.get("valid") is True:
                fres = fin.get("reservation")
                if not (isinstance(fres, dict) and fres.get("valid") is False):
                    rep.err(f"{where}.final.reservation",
                            "take_exception() clears the reservation "
                            "unconditionally, so a vector that starts with a "
                            "reservation and takes an exception must list "
                            '{"valid": false} in final (FORMAT.md 4.6)')

    # --- flags
    if "flags" in vec:
        flags = vec["flags"]
        if not isinstance(flags, dict):
            rep.err(f"{where}.flags", "must be an object")
        elif "timing" not in flags:
            rep.err(f"{where}.flags", "missing required key 'timing'")
        elif not isinstance(flags["timing"], bool):
            rep.err(f"{where}.flags.timing", "must be a JSON boolean")
        else:
            pins_time = bool({"dec", "rtcu", "rtcl"} & (ini_present | fin_present))
            if pins_time and not flags["timing"]:
                rep.err(f"{where}.flags.timing",
                        "must be true: the vector pins dec/rtcu/rtcl, which "
                        "free-run on real silicon (FORMAT.md 4.9)")

    return opcode


def _norm(h, lenient):
    s = h.replace("_", "") if lenient else h
    return s.lower()


# ---- provenance -----------------------------------------------------------


def check_provenance(rep, prov, nvectors, path, lenient):
    if not isinstance(prov, dict):
        rep.err("provenance", "must be an object")
        return
    for k in prov:
        if k not in PROV_KEYS_REQUIRED:
            rep.err(f"provenance.{k}", f"unknown provenance key {k!r}")
    for k in sorted(PROV_KEYS_REQUIRED - set(prov)):
        rep.err("provenance", f"missing required key {k!r}")

    gen = prov.get("generator")
    if isinstance(gen, dict):
        for k in gen:
            if k not in ("repo", "commit", "version"):
                rep.err(f"provenance.generator.{k}", f"unknown key {k!r}")
        if gen.get("repo") != "powerpc-test":
            rep.err("provenance.generator.repo", "must be 'powerpc-test'")
        if not SHA_RE.match(str(gen.get("commit", ""))):
            rep.err("provenance.generator.commit", "must be a 40-digit lower-case sha")
        if not isinstance(gen.get("version"), str) or not gen.get("version"):
            rep.err("provenance.generator.version", "must be a non-empty string")
    elif gen is not None:
        rep.err("provenance.generator", "must be an object")

    mod = prov.get("model")
    if isinstance(mod, dict):
        for k in mod:
            if k not in ("repo", "commit", "core"):
                rep.err(f"provenance.model.{k}", f"unknown key {k!r}")
        # OPTIONAL, and absence means p601: every file released before the
        # model covered more than one core is a 601 file, and making the key
        # required would invalidate all of them.  When present it must name a
        # core this validator knows, because it selects the state vocabulary,
        # the implemented MSR mask and the exception vector table.
        if "core" in mod and mod["core"] not in CORES:
            rep.err("provenance.model.core",
                    f"unknown core {mod['core']!r}; known: {', '.join(CORES)}")
        if mod.get("repo") != "powerpc-sail":
            rep.err("provenance.model.repo", "must be 'powerpc-sail'")
        if not SHA_RE.match(str(mod.get("commit", ""))):
            rep.err("provenance.model.commit", "must be a 40-digit lower-case sha")
    elif mod is not None:
        rep.err("provenance.model", "must be an object")

    if "seed" in prov:
        s = prov["seed"]
        if not isinstance(s, str) or not s.startswith("0x") or not s[2:]:
            rep.err("provenance.seed", "must be a hex string with a '0x' prefix")

    if "generated" in prov and not TIMESTAMP_RE.match(str(prov["generated"])):
        rep.err("provenance.generated",
                "must be an RFC 3339 timestamp, e.g. '2026-08-17T00:00:00Z'")

    win = prov.get("mem_window")
    if isinstance(win, dict):
        for k in win:
            if k not in ("base", "size"):
                rep.err(f"provenance.mem_window.{k}", f"unknown key {k!r}")
        b = check_hex(rep, "provenance.mem_window.base", win.get("base"), 32, lenient)
        s = check_hex(rep, "provenance.mem_window.size", win.get("size"), 32, lenient)
        if b is not None and s is not None:
            if s == 0:
                rep.err("provenance.mem_window.size", "must be non-zero")
            if b <= RESERVED_LOW[1]:
                rep.err("provenance.mem_window.base",
                        f"0x{b:08X} overlaps the reserved exception-vector range "
                        f"0x00000000-0x00002FFF (FORMAT.md 7.2)")
    elif win is not None:
        rep.err("provenance.mem_window", "must be an object")

    tier = prov.get("tier")
    if tier not in TIERS:
        rep.err("provenance.tier", f"must be one of {sorted(TIERS)}")

    norm = prov.get("normative")
    if not isinstance(norm, bool):
        rep.err("provenance.normative", "must be a JSON boolean")
    elif tier == "model-choice" and norm is not False:
        rep.err("provenance.normative",
                "must be false for the model-choice tier (decision D6)")
    elif tier in TIERS and tier != "model-choice" and norm is not True:
        rep.err("provenance.normative", f"must be true for the {tier!r} tier")

    mnem = prov.get("instruction")
    if not isinstance(mnem, str) or not MNEMONIC_RE.match(mnem):
        rep.err("provenance.instruction",
                "must be an unescaped base mnemonic, e.g. 'addic.'")
    else:
        stem = os.path.basename(path)
        for suffix in (".json.gz", ".json"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        if STEM_RE.match(stem):
            want = mnem[:-1] + "_dot" if mnem.endswith(".") else mnem
            if stem != want:
                rep.err("provenance.instruction",
                        f"{mnem!r} escapes to {want!r} but the file is named "
                        f"{stem!r} (FORMAT.md 1.2)")

    if "count" in prov:
        if not isinstance(prov["count"], int) or isinstance(prov["count"], bool):
            rep.err("provenance.count", "must be an integer")
        elif prov["count"] != nvectors:
            rep.err("provenance.count",
                    f"declares {prov['count']} but the file holds {nvectors} vectors")


# ---- file -----------------------------------------------------------------


def validate_file(path, lenient=False, schema=None):
    rep = Report(path)
    try:
        doc = load(path)
    except Exception as exc:                                 # noqa: BLE001
        rep.err("<file>", f"cannot be read as a vector file: {exc}")
        return rep

    if not isinstance(doc, dict):
        rep.err("<root>", "must be a JSON object {format, provenance, vectors}, "
                          "not a bare array (FORMAT.md 1.3)")
        return rep

    for k in doc:
        if k not in ("format", "provenance", "vectors"):
            rep.err(f"<root>.{k}", f"unknown top-level key {k!r}")
    for k in ("format", "provenance", "vectors"):
        if k not in doc:
            rep.err("<root>", f"missing required key {k!r}")

    fmt = doc.get("format")
    if not isinstance(fmt, str) or not re.fullmatch(r"\d+\.\d+", fmt):
        rep.err("<root>.format", "must be a 'MAJOR.MINOR' string, e.g. '1.0'")
    elif int(fmt.split(".")[0]) != FORMAT_MAJOR:
        rep.err("<root>.format",
                f"major version {fmt} is not supported by this validator "
                f"(expected {FORMAT_MAJOR}.x)")

    vectors = doc.get("vectors")
    if not isinstance(vectors, list):
        rep.err("<root>.vectors", "must be an array")
        vectors = []

    check_provenance(rep, doc.get("provenance"), len(vectors), path, lenient)

    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}
    names = set()
    for i, vec in enumerate(vectors):
        where = f"vectors[{i}]"
        check_vector(rep, where, vec, prov, lenient)
        if isinstance(vec, dict) and isinstance(vec.get("name"), str):
            if vec["name"] in names:
                rep.err(f"{where}.name",
                        f"duplicate vector name {vec['name']!r} within the file")
            names.add(vec["name"])

    # vector.schema.json encodes the STRICT emitter contract (upper-case hex,
    # no separators), so it is not applicable when the reader tolerances are in
    # force. See FORMAT.md section 2 and section 10.
    if schema is not None and not lenient:
        try:
            import jsonschema                                # noqa: PLC0415
            v = jsonschema.Draft202012Validator(schema)
            for e in v.iter_errors(doc):
                loc = "/".join(str(p) for p in e.absolute_path) or "<root>"
                rep.err(f"schema:{loc}", e.message)
        except Exception as exc:                             # noqa: BLE001
            rep.err("<schema>", f"jsonschema cross-check failed to run: {exc}")

    return rep


def load_schema():
    """Return the parsed schema if jsonschema is importable, else None."""
    try:
        import jsonschema                                    # noqa: F401,PLC0415
    except ImportError:
        return None
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "vector.schema.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except OSError:
        return None


def gather(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for root, _dirs, files in os.walk(p):
                for f in sorted(files):
                    if f.endswith(".json") or f.endswith(".json.gz"):
                        out.append(os.path.join(root, f))
        else:
            out.append(p)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="*", help="vector files or directories")
    ap.add_argument("--lenient", action="store_true",
                    help="apply the reader tolerances (lower-case hex, '_' "
                         "separators) instead of the strict emitter rules; "
                         "this also disables the jsonschema cross-check, which "
                         "encodes the strict emitter contract")
    ap.add_argument("--selftest", nargs="?", const="", metavar="DIR",
                    help="validate DIR (default: spec/examples) expecting files "
                         "named invalid-* to FAIL and all others to PASS")
    ap.add_argument("-q", "--quiet", action="store_true",
                    help="print only failures")
    args = ap.parse_args(argv)

    schema = load_schema()

    if args.selftest is not None:
        directory = args.selftest or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "examples")
        files = gather([directory])
        if not files:
            print(f"validate.py: no example files under {directory}", file=sys.stderr)
            return 2
        bad = 0
        for path in files:
            expect_fail = os.path.basename(path).startswith("invalid-")
            rep = validate_file(path, args.lenient, schema)
            got_fail = not rep.ok
            verdict = "OK " if got_fail == expect_fail else "BAD"
            if verdict == "BAD":
                bad += 1
            label = "rejected" if got_fail else "accepted"
            want = "rejection" if expect_fail else "acceptance"
            print(f"[{verdict}] {os.path.basename(path):34s} "
                  f"{label:8s} (expected {want})")
            if got_fail:
                for e in rep.errors[:4]:
                    print(f"        - {e}")
                if len(rep.errors) > 4:
                    print(f"        - ... and {len(rep.errors) - 4} more")
        if schema is None:
            print("note: the 'jsonschema' package is not installed; the "
                  "structural checks above ran standalone.")
        if bad:
            print(f"\nselftest FAILED: {bad} file(s) behaved unexpectedly",
                  file=sys.stderr)
            return 1
        print(f"\nselftest passed: {len(files)} file(s) behaved as expected")
        return 0

    files = gather(args.paths)
    if not files:
        ap.error("no input files; give a path or use --selftest")

    failures = 0
    for path in files:
        rep = validate_file(path, args.lenient, schema)
        if rep.ok:
            if not args.quiet:
                print(f"PASS {path}")
        else:
            failures += 1
            print(f"FAIL {path}", file=sys.stderr)
            for e in rep.errors:
                print(f"  {e}", file=sys.stderr)
    if failures:
        print(f"\n{failures} of {len(files)} file(s) failed validation",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
