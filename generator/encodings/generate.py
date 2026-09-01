"""Seeded candidate-opcode generation from the per-instruction field models.

This is the rule the whole pipeline hangs on (the encoding-model rule):

    **Never sample uniform-random 32-bit words.**  Every candidate opcode is
    built from a specific instruction's field model, with values chosen from
    that field's own domain.

What this module produces is *opcode words*, plus the model's spelling of
them and a set of routing tags.  It deliberately does **not** choose register
contents, memory contents, or FP operands — that is ``generator/values/``'s
job, and the generator core cross-products the two.  Keeping the split sharp
means a boundary-value library can be swapped in without touching encodings,
and an encoding fix cannot silently change operand data.

Tags
----
Every candidate carries a frozenset of tags.  Two are load-bearing:

``tier:normative``
    An architecturally defined form.  Safe for ``smoke/`` and ``full/``.
``tier:model-choice``
    An *invalid form*, or an encoding whose behaviour the architecture leaves
    undefined.  the invalid-form divergence in spec/FORMAT.md: the model traps on invalid forms where the
    manual says boundedly-undefined, so these must be routed to
    ``model-choice/`` and never treated as normative.  The generator core
    should filter on this tag alone; the more specific ``invalid:*`` tags say
    *why*.

The rest are informative: ``phase:*`` (how the candidate was chosen),
``corner:<field>`` (which field was being swept), ``ra0`` (an rA-or-0 field is
zero — the r0-means-literal-zero corner), ``timing`` (reads or writes RTC/DEC,
The hidden- and timing-state rules in spec/FORMAT.md), and ``decodes:illegal`` (this model says the word does not decode
to the intended instruction at all, which is the trap divergence in action).

Determinism
-----------
Same ``(mnemonic, seed, n, tiers)`` always yields the same candidates in the
same order, on any machine and any Python 3 build: every random draw comes
from a ``random.Random`` seeded with a string derived from those inputs, never
from global state or ``hash()``.

Import contract: this package shares its name with the Python standard
library's ``encodings`` package, which cannot be shadowed.  Import it only
as ``generator.encodings`` (repository root on ``sys.path``); run entry
points as ``python3 -m generator.encodings.<module>``.  See README.md.
"""

from __future__ import annotations

import random
from typing import Iterable, Iterator, NamedTuple

from . import fieldkinds
from .table import EncodingTable, Field, Instruction, load, spr_field, spr_number

NORMATIVE = "tier:normative"
MODEL_CHOICE = "tier:model-choice"

#: How many random candidates the structured phases are topped up with when
#: the caller does not ask for a specific count.
DEFAULT_RANDOM = 32

#: Attempts per accepted candidate before the random phase gives up (a small
#: encoding such as ``sync`` has only one legal word).
_RANDOM_ATTEMPT_FACTOR = 20

#: Instructions with at most this many legal encodings are enumerated in full
#: when the caller asks for that many candidates, instead of being sampled.
EXHAUSTIVE_LIMIT = 4096


class Candidate(NamedTuple):
    """One generated opcode."""

    opcode: int
    asm: str
    tags: frozenset
    mnemonic: str
    fields: dict

    @property
    def normative(self) -> bool:
        return NORMATIVE in self.tags

    @property
    def hexword(self) -> str:
        return f"0x{self.opcode:08X}"


# --------------------------------------------------------------------------
# Field value domains
# --------------------------------------------------------------------------
#
# Corner sets are ordered: the most interesting value comes first, so a caller
# that truncates a sweep still gets the corners that matter.  Register indices
# always include 0, because r0 is read as a literal zero by many address forms
# (the encoding-model rule calls this out as an important corner).

_CORNERS: dict[str, tuple[int, ...]] = {
    "gpr": (0, 1, 31, 2, 30, 15, 16),
    "fpr": (0, 1, 31, 2, 30, 13, 14),
    "crf": tuple(range(8)),
    "crbit": (0, 1, 2, 3, 4, 7, 28, 31),
    "sr": tuple(range(16)),
    "bi": (0, 1, 2, 3, 4, 5, 6, 7, 28, 29, 30, 31),
    "to": (0, 1, 2, 4, 8, 16, 31),
    "sh": (0, 1, 31, 30, 16, 15, 2),
    "mb": (0, 1, 31, 30, 16, 15),
    "me": (0, 1, 31, 30, 16, 15),
    "nb": (0, 1, 2, 4, 8, 16, 31),
    "imm4": tuple(range(16)),
    "fm": (0x00, 0xFF, 0x01, 0x80, 0xAA, 0x55, 0x0F, 0xF0),
    "crm": (0x00, 0xFF, 0x01, 0x80, 0xAA, 0x55, 0x0F, 0xF0),
    "flag": (0, 1),
    "lbit": (0,),
    "sc_lo": (fieldkinds.SC_LO_VALID,),
    # signed immediates: both sides of every sign boundary
    "simm": (0x0000, 0x0001, 0xFFFF, 0x7FFF, 0x8000, 0xFFFE, 0x8001, 0x0002,
             0x4000, 0x0100),
    "disp": (0x0000, 0x0001, 0xFFFF, 0x7FFF, 0x8000, 0xFFFE, 0x8001, 0x0004,
             0x0100, 0x1000),
    "uimm": (0x0000, 0x0001, 0xFFFF, 0x8000, 0x7FFF, 0x00FF, 0xFF00, 0x8001),
    "li": (0x000000, 0x000001, 0xFFFFFF, 0x7FFFFF, 0x800000, 0xFFFFFE,
           0x400000),
    "bd": (0x0000, 0x0001, 0x3FFF, 0x1FFF, 0x2000, 0x3FFE),
}


def field_domain(inst: Instruction, f: Field, table: EncodingTable) -> range | tuple:
    """Every architecturally legal value of one field, in ascending order.

    The single source of truth for what a field may hold: the corner sweep,
    the random fill and the exhaustive walk all defer to it, so a constraint
    added here cannot be forgotten in one of the three.  A ``range`` result
    means "the field's full width"; a tuple means the domain is restricted.
    """
    if (inst.mnemonic, f.name) in INVALID_WHEN_SET:
        # the model decodes this field but the architecture reserves it:
        # only zero is a defined encoding
        return (0,)
    if f.kind == "lbit":
        # L selects a 64-bit compare; a 32-bit 601 defines only L = 0
        return (0,)
    if f.kind == "sc_lo":
        return (fieldkinds.SC_LO_VALID,)
    if f.kind == "bo":
        return tuple(sorted(fieldkinds.VALID_BO))
    if f.kind == "spr":
        return tuple(sorted(spr_field(n) for n in _spr_numbers(inst, table)))
    if f.kind == "tbr":
        return tuple(sorted(spr_field(n) for n in TBR_NUMBERS))
    return range(f.max + 1)


def corner_values(inst: Instruction, f: Field, table: EncodingTable) -> tuple[int, ...]:
    """The architecturally interesting values of one field, in priority order.

    When the field's domain is already restricted (BO, the SPR field, ``L``),
    *every* legal value is a corner and the whole domain is returned.
    """
    domain = field_domain(inst, f, table)
    if not isinstance(domain, range):
        return tuple(domain)
    try:
        return _CORNERS[f.kind]
    except KeyError:  # pragma: no cover - guarded by fieldkinds' registry
        raise KeyError(f"no corner set defined for field kind {f.kind!r}") from None


def random_value(rng: random.Random, inst: Instruction, f: Field,
                 table: EncodingTable) -> int:
    """A random *architecturally valid* value for one field.

    Over a restricted domain, uniform over that domain.  Over a full-width
    field, corner values are drawn about a third of the time so that a purely
    random stream still hits them, and the rest is uniform.
    """
    domain = field_domain(inst, f, table)
    if not isinstance(domain, range):
        return rng.choice(domain)
    corners = _CORNERS.get(f.kind, ())
    if corners and rng.random() < 0.34:
        return rng.choice(corners)
    return rng.randrange(f.max + 1)


def normative_space(inst: Instruction, table: EncodingTable) -> int:
    """How many architecturally defined encodings this instruction has.

    The product of each field's legal domain size.  Most fields span their
    full width, but BO has 17 legal values, the SPR field only names
    implemented registers, and ``L`` / ``sc``'s low half-word / a reserved
    operand have exactly one.  Used to stop generating once the space is
    exhausted — ``sync`` has precisely one encoding and asking for a thousand
    candidates must not spin.
    """
    total = 1
    for f in inst.fields:
        total *= len(field_domain(inst, f, table))
    return total


def _spr_numbers(inst: Instruction, table: EncodingTable) -> list[int]:
    """SPR numbers this instruction implements, including 601 dual numbers.

    ``mfspr`` and ``mtspr`` do not name the same set: 4/5/6 are user reads of
    RTCU/RTCL/DEC and 20/21 are the supervisor write-only encodings of
    RTCU/RTCL (MPC601UM §2.2.5.3).
    """
    if inst.mnemonic.startswith("mf"):
        return table.spr_readable
    return table.spr_writable


#: The only TBR numbers ``mftb`` defines: 268 is TBL and 269 is TBU
#: (MPC750UM Table 2-48 note 2).  The field is encoded like an SPR field, so
#: spr_field/spr_number convert both.  Every other value is unimplemented and
#: no-ops in the model, which is why the domain is these two rather than the
#: readable-SPR set: an ``mftb`` naming SPR 22 is not a decrementer read.
TBR_NUMBERS = (268, 269)


#: SPR numbers whose value moves on its own; vectors reading or writing them
#: need the ``timing`` flag of the hidden- and timing-state rules in spec/FORMAT.md.
#: 4/5/6 and 20/21 are the 601's RTC and its user-readable decrementer;
#: 22 is the decrementer on every core; 268/269 and 284/285 are the time base
#: read and write numbers on the four post-601 cores.
_TIMING_SPRS = frozenset({4, 5, 6, 20, 21, 22, 268, 269, 284, 285})


# --------------------------------------------------------------------------
# Invalid-form variants (routed to model-choice/, never normative)
# --------------------------------------------------------------------------

#: Fields the encoding treats as an operand but the architecture reserves.
#: The model decodes them and gives them a spelling; the manual does not.
#: Each entry is (mnemonic, field, reason) and is a deliberate, cited
#: judgement rather than something derivable from the encdec clause.
INVALID_WHEN_SET: dict[tuple[str, str], str] = {
    # ppc_assembly.sail: "a field the 601 DECODES BUT IGNORES still has to
    # appear in the text ... (`mcrfl` for mcrf with LK set)".  Manual bit 31
    # of mcrf is reserved.
    ("mcrf", "lk"): "invalid:reserved-operand",
}


def invalid_field_values(inst: Instruction, f: Field,
                         table: EncodingTable) -> list[tuple[int, str]]:
    """Architecturally invalid values of one field, with a reason tag."""
    out: list[tuple[int, str]] = []
    if f.kind == "lbit":
        # L=1 selects a 64-bit compare, which a 32-bit 601 does not have.
        out.append((1, "invalid:l-bit"))
    elif f.kind == "bo":
        out.extend((v, "invalid:bo") for v in sorted(fieldkinds.INVALID_BO))
    elif f.kind == "sc_lo":
        for v in (0x0000, 0x0001, 0x0003, 0x0006, 0xFFFF):
            out.append((v, "invalid:sc-lo"))
    elif f.kind == "tbr":
        # Everything outside the two defined TBRs, including SPR numbers that
        # ARE readable through mfspr -- 22 (the decrementer) most pointedly,
        # since routing it through mftb would be a privilege escape.
        for n in (0, 1, 8, 9, 22, 267, 270, 284, 285, 1023):
            if n not in TBR_NUMBERS:
                out.append((spr_field(n), "invalid:tbr"))
    elif f.kind == "spr":
        implemented = set(_spr_numbers(inst, table))
        # a spread of unimplemented numbers, including the ones the 601
        # specifically does not have (Table 10-7/10-9) and the far end of the
        # number space
        probes = [2, 3, 7, 10, 16, 17, 23, 24, 28, 268, 269, 280, 284, 285,
                  536, 543, 1007, 1011, 1012, 1014, 1022]
        for n in probes:
            if n not in implemented:
                out.append((spr_field(n), "invalid:spr"))
    key = (inst.mnemonic, f.name)
    if key in INVALID_WHEN_SET:
        out.append((f.max, INVALID_WHEN_SET[key]))
    return out


# --------------------------------------------------------------------------
# Candidate construction
# --------------------------------------------------------------------------

def _rng(seed, mnemonic: str, phase: str, index: int) -> random.Random:
    return random.Random(f"powerpc-test|{seed}|{mnemonic}|{phase}|{index}")


def _base_assignment(inst: Instruction, table: EncodingTable,
                     rng: random.Random) -> dict[str, int]:
    return {f.name: random_value(rng, inst, f, table) for f in inst.fields}


def _semantic_tags(inst: Instruction, values: dict[str, int],
                   table: EncodingTable) -> set[str]:
    """Tags that follow from the field values themselves."""
    tags: set[str] = set()
    for name in inst.ra_or_zero:
        if values.get(name) == 0:
            tags.add("ra0")
    for f in inst.fields:
        if f.kind in ("spr", "tbr"):
            n = spr_number(values[f.name])
            tags.add(f"spr:{n}")
            if n in _TIMING_SPRS:
                tags.add("timing")
    return tags


def _make(inst: Instruction, values: dict[str, int], tags: Iterable[str],
          table: EncodingTable) -> Candidate:
    word = inst.encode(values)
    tagset = set(tags) | _semantic_tags(inst, values, table)
    if inst.matches(word):
        asm = inst.disassemble(values)
    else:
        # Reserved bits were set: this model sends the word to ILLEGAL, and
        # the emulator disassembles it the way ppc_insts_end.sail says.
        asm = f".long 0x{word:x}"
        tagset.add("decodes:illegal")
    return Candidate(word, asm, frozenset(tagset), inst.mnemonic, dict(values))


def _update_form_invalids(inst: Instruction) -> list[tuple[dict, str]]:
    """rA constraints that make a load/store-with-update an invalid form.

    ``model/ppc_insts_loadstore.sail``: "the architecture calls a load with
    update invalid when rA = 0 or rA = rD".  Stores are invalid with rA = 0.
    """
    if not inst.update_form:
        return []
    names = inst.field_names
    if "rA" not in names:
        return []
    out: list[tuple[dict, str]] = [({"rA": 0}, "invalid:update-ra0")]
    if "rD" in names:
        out.append(({"rA": 7, "rD": 7}, "invalid:update-ra-eq-rd"))
    return out


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def instructions(table: EncodingTable | None = None) -> list[str]:
    """Every mnemonic that has an encoding model."""
    return (table or load()).mnemonics()


def fields(mnemonic: str, table: EncodingTable | None = None) -> list[Field]:
    """The operand fields of *mnemonic*, in bit order (most significant first)."""
    return list((table or load())[mnemonic].fields)


def candidates(mnemonic: str, seed=0, n: int | None = None, *,
               tiers: Iterable[str] = (NORMATIVE,),
               table: EncodingTable | None = None) -> Iterator[Candidate]:
    """Yield deterministic candidate opcodes for one instruction.

    Parameters
    ----------
    mnemonic
        A key from :func:`instructions`.
    seed
        Anything stringifiable.  The same seed always yields the same stream.
    n
        Stop after *n* distinct opcodes.  ``None`` yields the structured
        phases (a full corner sweep of every field, plus the full
        cross-product of the flag bits) followed by :data:`DEFAULT_RANDOM`
        random draws.
    tiers
        Which tiers to emit.  ``(NORMATIVE,)`` (the default) never emits an
        invalid form.  Include :data:`MODEL_CHOICE` to get the deliberate
        invalid-form variants, which are always tagged as such.

    Yields
    ------
    :class:`Candidate` — ``(opcode, asm, tags, mnemonic, fields)``.
    """
    tbl = table or load()
    inst = tbl[mnemonic]
    want = set(tiers)
    seen: set[int] = set()
    emitted = 0
    if n is not None and NORMATIVE in want and MODEL_CHOICE not in want:
        # never ask for more distinct opcodes than the instruction has
        n = min(n, normative_space(inst, tbl))

    def _emit(cand: Candidate):
        nonlocal emitted
        if cand.opcode in seen:
            return None
        seen.add(cand.opcode)
        emitted += 1
        return cand

    for cand in _stream(inst, tbl, seed, want, n):
        c = _emit(cand)
        if c is None:
            continue
        yield c
        if n is not None and emitted >= n:
            return


def _stream(inst: Instruction, tbl: EncodingTable, seed, want: set[str],
            n: int | None) -> Iterator[Candidate]:
    if NORMATIVE in want:
        yield from _corner_phase(inst, tbl, seed)
        yield from _flag_phase(inst, tbl, seed)
        space = normative_space(inst, tbl)
        if n is not None and n >= space and space <= EXHAUSTIVE_LIMIT:
            # the caller asked for at least the whole space and it is small
            # enough to walk: give them all of it, not a random sample of it
            yield from _exhaustive_phase(inst, tbl)
    if MODEL_CHOICE in want:
        yield from _invalid_phase(inst, tbl, seed)
    if NORMATIVE in want:
        yield from _random_phase(inst, tbl, seed, n)


def _corner_phase(inst: Instruction, tbl: EncodingTable, seed) -> Iterator[Candidate]:
    """Sweep every field through its corner values, one field at a time."""
    idx = 0
    for f in inst.fields:
        for value in corner_values(inst, f, tbl):
            rng = _rng(seed, inst.mnemonic, "corner", idx)
            idx += 1
            values = _base_assignment(inst, tbl, rng)
            values[f.name] = value
            yield _make(inst, values, {NORMATIVE, "phase:corner",
                                       f"corner:{f.name}"}, tbl)


def _flag_phase(inst: Instruction, tbl: EncodingTable, seed) -> Iterator[Candidate]:
    """Full cross-product of the Rc / OE / AA / LK bits.

    These select the mnemonic and the side effects, so every combination is
    worth a vector even though each is only one bit.
    """
    flags = [f for f in inst.flag_fields
             if (inst.mnemonic, f.name) not in INVALID_WHEN_SET]
    if not flags:
        return
    for combo in range(1 << len(flags)):
        rng = _rng(seed, inst.mnemonic, "flags", combo)
        values = _base_assignment(inst, tbl, rng)
        for i, f in enumerate(flags):
            values[f.name] = (combo >> i) & 1
        yield _make(inst, values, {NORMATIVE, "phase:flags"}, tbl)


def _exhaustive_phase(inst: Instruction, tbl: EncodingTable) -> Iterator[Candidate]:
    """Walk the instruction's whole legal encoding space, in bit order."""
    import itertools

    domains = [field_domain(inst, f, tbl) for f in inst.fields]
    for combo in itertools.product(*domains):
        values = dict(zip(inst.field_names, combo))
        yield _make(inst, values, {NORMATIVE, "phase:exhaustive"}, tbl)


def _random_phase(inst: Instruction, tbl: EncodingTable, seed,
                  n: int | None) -> Iterator[Candidate]:
    """Constrained-random fill: every field valid, independently drawn."""
    attempts = (DEFAULT_RANDOM if n is None
                else max(n * _RANDOM_ATTEMPT_FACTOR, 64))
    attempts = min(attempts, max(normative_space(inst, tbl) * 4, 8))
    for i in range(attempts):
        rng = _rng(seed, inst.mnemonic, "random", i)
        yield _make(inst, _base_assignment(inst, tbl, rng),
                    {NORMATIVE, "phase:random"}, tbl)


def _invalid_phase(inst: Instruction, tbl: EncodingTable, seed) -> Iterator[Candidate]:
    """Deliberate invalid forms, every one tagged ``tier:model-choice``.

    Three sources, in order:

    1. reserved bits (fixed-zero spans in the encdec pattern) driven to 1 —
       individually, then all at once.  In this model these decode to
       ``ILLEGAL``; the manual says boundedly undefined (the invalid-form divergence in spec/FORMAT.md).
    2. fields with architecturally invalid values (BO, the compare ``L`` bit,
       unimplemented SPR numbers, ``sc``'s low half-word).
    3. rA constraints that make an update form invalid.
    """
    idx = 0
    reserved = inst.reserved
    for span in reserved:
        rng = _rng(seed, inst.mnemonic, "invalid-reserved", idx)
        idx += 1
        values = _base_assignment(inst, tbl, rng)
        word = inst.encode(values) | (((1 << span["width"]) - 1) << span["sail_lo"])
        yield _make_raw(inst, values, word,
                        {MODEL_CHOICE, "phase:invalid", "invalid:reserved",
                         f"invalid:reserved@{span['manual_hi']}-{span['manual_lo']}"},
                        tbl)
    if len(reserved) > 1:
        rng = _rng(seed, inst.mnemonic, "invalid-reserved", idx)
        idx += 1
        values = _base_assignment(inst, tbl, rng)
        word = inst.encode(values)
        for span in reserved:
            word |= ((1 << span["width"]) - 1) << span["sail_lo"]
        yield _make_raw(inst, values, word,
                        {MODEL_CHOICE, "phase:invalid", "invalid:reserved",
                         "invalid:reserved-all"}, tbl)

    for f in inst.fields:
        for value, reason in invalid_field_values(inst, f, tbl):
            rng = _rng(seed, inst.mnemonic, "invalid-field", idx)
            idx += 1
            values = _base_assignment(inst, tbl, rng)
            values[f.name] = value
            yield _make(inst, values,
                        {MODEL_CHOICE, "phase:invalid", reason,
                         f"invalid:field:{f.name}"}, tbl)

    for overrides, reason in _update_form_invalids(inst):
        rng = _rng(seed, inst.mnemonic, "invalid-update", idx)
        idx += 1
        values = _base_assignment(inst, tbl, rng)
        values.update(overrides)
        yield _make(inst, values,
                    {MODEL_CHOICE, "phase:invalid", reason}, tbl)


def _make_raw(inst: Instruction, values: dict[str, int], word: int,
              tags: Iterable[str], tbl: EncodingTable) -> Candidate:
    """Build a candidate from a word that has already had bits forced in."""
    tagset = set(tags) | _semantic_tags(inst, values, tbl)
    if inst.matches(word):  # pragma: no cover - reserved forcing always breaks it
        asm = inst.disassemble(values)
    else:
        asm = f".long 0x{word:x}"
        tagset.add("decodes:illegal")
    return Candidate(word, asm, frozenset(tagset), inst.mnemonic, dict(values))
