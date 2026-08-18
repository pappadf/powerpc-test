"""Integer boundary-value library (the boundary-value rationale, first bullet).

Every set below is named, documented, and carries a ``why`` that states the
**bug class the corner catches** — that is the whole point of the library, and
a corner nobody can justify should be deleted rather than kept "just in case".

Two shapes of set exist:

``ScalarSet``  independent values to drop into one operand slot.  Cross-product
               these with the encoding-derived field values of layer 1.
``TupleSet``   values that only bite *together* — an addend pair that carries
               out of bit 31, a dividend/divisor pair that overflows.  A
               cross-product of scalar sets would eventually produce them, but
               only at cost 32²; naming them makes them cheap and makes the
               intent reviewable.

All values are unsigned 32-bit integers (0 … 0xFFFFFFFF), the same encoding the
vector format uses.  ``signed32``/``unsigned32`` convert.

Model facts these corners were chosen against (powerpc-sail @ 676ef93):

* ``add_with_carry`` in ``model/ppc_insts_int.sail`` computes carry as bit 32 of
  a 33-bit zero-extended sum and overflow as ``(a[31]==b[31]) & (a[31]!=res[31])``
  — pure bit arithmetic, **no branch**, hence invisible to coverage.
* ``exec_sra`` sets XER[CA] from "negative AND a 1-bit was shifted out" — again
  no branch on the data.
* ``divw``/``divwu`` branch only on the undefined condition, not on the sign
  combinations of the quotient.
* The register-form shifts consult ``rB[5]`` ("32 or more") and ``rB[4:0]``;
  everything above bit 5 of rB must be ignored.
"""

from dataclasses import dataclass, field
from typing import Dict, Iterable, Iterator, Sequence, Tuple

MASK32 = 0xFFFFFFFF
SIGN_BIT = 0x80000000


def unsigned32(value: int) -> int:
    """Reduce any Python int to its unsigned 32-bit representation."""
    return value & MASK32


def signed32(value: int) -> int:
    """Interpret an unsigned 32-bit value as a signed one."""
    value &= MASK32
    return value - 0x100000000 if value & SIGN_BIT else value


@dataclass(frozen=True)
class ScalarSet:
    """A named set of 32-bit corner values."""

    name: str
    why: str
    values: Tuple[int, ...]

    def __post_init__(self) -> None:
        for v in self.values:
            if not 0 <= v <= MASK32:
                raise ValueError("%s: value out of 32-bit range: %r" % (self.name, v))

    def __iter__(self) -> Iterator[int]:
        return iter(self.values)

    def __len__(self) -> int:
        return len(self.values)


@dataclass(frozen=True)
class TupleSet:
    """A named set of operand tuples that only exercise the corner together."""

    name: str
    why: str
    labels: Tuple[str, ...]
    tuples: Tuple[Tuple[int, ...], ...]
    notes: Tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        for t in self.tuples:
            if len(t) != len(self.labels):
                raise ValueError("%s: tuple %r does not match labels %r"
                                 % (self.name, t, self.labels))
            for v in t:
                if not 0 <= v <= MASK32:
                    raise ValueError("%s: value out of 32-bit range: %r" % (self.name, v))
        if self.notes and len(self.notes) != len(self.tuples):
            raise ValueError("%s: notes must be empty or one per tuple" % self.name)

    def __iter__(self) -> Iterator[Tuple[int, ...]]:
        return iter(self.tuples)

    def __len__(self) -> int:
        return len(self.tuples)

    def as_dicts(self) -> Iterator[Dict[str, int]]:
        """Yield each tuple as a ``{label: value}`` mapping."""
        for t in self.tuples:
            yield dict(zip(self.labels, t))


# ---------------------------------------------------------------------------
# Scalar sets
# ---------------------------------------------------------------------------

EXTREMES = ScalarSet(
    name="extremes",
    why=("The classic word corners.  Catches sign-extension slips, off-by-one "
         "in signed/unsigned range checks, and result-vs-flag disagreement at "
         "the two-complement extremes (neg/abs of 0x80000000, mullw overflow)."),
    values=(
        0x00000000,   # zero: CR0[EQ], divide-by-zero divisor, shift-of-zero
        0x00000001,   # +1: identity for mul, the increment that overflows 0x7FFFFFFF
        0x00000002,   # +2: smallest value with a carry chain of length 2
        0x7FFFFFFE,   # largest positive minus one: srawi rounding-toward-zero edge
        0x7FFFFFFF,   # largest positive: +1 overflows, negation is exact
        0x80000000,   # most negative: neg/abs/divw overflow, |x| unrepresentable
        0x80000001,   # most negative plus one: negation is 0x7FFFFFFF, no overflow
        0xFFFFFFFE,   # -2: exercises borrow out of the low bits
        0xFFFFFFFF,   # -1: divisor of the divw overflow case, all-ones mask
    ),
)

WALKING_ONES = ScalarSet(
    name="walking_ones",
    why=("One bit set in each of the 32 positions.  Catches bit-index errors in "
         "rotates, masks, shifts and cntlzw, and — crossed with itself in an add "
         "— walks the carry chain through every position."),
    values=tuple(1 << i for i in range(32)),
)

WALKING_ZEROS = ScalarSet(
    name="walking_zeros",
    why=("One bit clear in each of the 32 positions.  The dual of walking ones: "
         "catches stuck-at-one faults in and/andc/nand paths and mask "
         "complementation errors (rlwimi's ¬m term)."),
    values=tuple(MASK32 ^ (1 << i) for i in range(32)),
)

BYTE_PATTERNS = ScalarSet(
    name="byte_patterns",
    why=("Byte- and halfword-aligned patterns.  Catches endianness and "
         "byte-lane errors in loads/stores, extsb/extsh boundaries, and "
         "byte-reverse instructions; the alternating patterns catch "
         "shift-direction and mask-polarity mistakes."),
    values=(
        0x000000FF,   # low byte only: extsb boundary (sign bit of the byte clear/set)
        0x0000FF00,   # second byte: lhbrx/sthbrx lane checks
        0x00FF0000,
        0xFF000000,   # top byte: sign byte for extsb after a rotate
        0x0000FFFF,   # low halfword: extsh boundary, andi. immediate range
        0xFFFF0000,   # high halfword: addis/oris immediate placement
        0xFF00FF00,   # alternating bytes: byte-lane crossing
        0x00FF00FF,
        0xAAAAAAAA,   # alternating bits, odd positions: shift-by-one errors
        0x55555555,   # alternating bits, even positions
        0x12345678,   # asymmetric marker: makes a transposed operand obvious
        0xDEADBEEF,   # asymmetric marker with the sign bit set
    ),
)

SIGN_BOUNDARY = ScalarSet(
    name="sign_boundary",
    why=("Values straddling the signed/unsigned interpretation boundary.  "
         "Catches cmp-vs-cmpl confusion, srawi's sign fill, and mulhw-vs-mulhwu "
         "using the wrong signedness — a bug invisible to any operand pair that "
         "stays below 0x80000000."),
    values=(0x00000000, 0x00000001, 0x7FFFFFFF, 0x80000000, 0x80000001, 0xFFFFFFFF),
)

SHIFT_AMOUNTS = ScalarSet(
    name="shift_amounts",
    why=("Shift/rotate counts including the architecture's three discontinuities: "
         "0 (no shift — sraw must then clear XER[CA]), 31 (last in-word position), "
         "32 (the rB[26] 'shift by 32 or more' case, which zeroes or sign-fills), "
         "and 63 (the top of the 6-bit field).  Catches shift-by-zero UB, "
         "off-by-one at 31/32 and truncation of the count to 5 bits."),
    values=(0, 1, 15, 16, 30, 31, 32, 33, 62, 63),
)

SHIFT_COUNT_REGISTERS = ScalarSet(
    name="shift_count_registers",
    why=("Whole rB values for the register-form shifts.  The 601 uses only "
         "rB[26:31] (manual) — six bits — and *ignores everything above*.  "
         "These values carry garbage in the ignored bits, so an implementation "
         "that masks with the wrong width, or consults the ch.10 slw page's "
         "erroneous 'bit 16', fails immediately."),
    values=(
        0x00000000,   # count 0
        0x0000001F,   # count 31, the largest in-word shift
        0x00000020,   # count 32 via rB[26]: result zeroed / sign-filled
        0x0000003F,   # count 63: rB[26] set, low five bits all ones
        0xFFFFFFC0,   # count 0 with every ignored bit set — must behave as 0
        0xFFFFFFDF,   # count 31 with every ignored bit set
        0xFFFFFFFF,   # count 63 with every ignored bit set
        0x00010020,   # count 32 with a bit in the manual-bit-16 position set
        0x00008000,   # only manual bit 16 set: count 0, but nonzero if bit 16 is used
    ),
)

ROTATE_AMOUNTS = ScalarSet(
    name="rotate_amounts",
    why=("Every SH value 0-31 for the M-form rotates.  Rotation is a pure "
         "bit permutation with no branch anywhere in the model, so only "
         "enumeration finds an off-by-one in the rotate direction."),
    values=tuple(range(32)),
)

MQ_CORNERS = ScalarSet(
    name="mq_corners",
    why=("MQ values for the POWER ops (601-only).  MQ is the low half of the "
         "64-bit dividend of div, the destination of mul's low word, and the "
         "merge source of the *q shifts, so its corners are the same word "
         "corners plus the patterns that make a merge visible.  Also the input "
         "state that proves an instruction left MQ *undefined* rather than "
         "writing it (see generator/undefined)."),
    values=(
        0x00000000,   # zero: div's dividend is then exactly rA<<32
        0x00000001,   # smallest nonzero low half: quotient rounding edge
        0x7FFFFFFF,
        0x80000000,   # sign bit of the low half — not a sign for the 64-bit dividend
        0xFFFFFFFF,   # all ones: (rA||MQ) = rA*2^32 - 1
        0xAAAAAAAA,   # merge marker: shows which half of a *q shift result came from MQ
        0x55555555,
    ),
)

XER_CA = ScalarSet(
    name="xer_ca",
    why=("XER[CA] both ways.  adde/subfe/addme/addze read it as a carry-in, so "
         "a vector that never sets it cannot distinguish adde from addc."),
    values=(0, 1),
)

XER_SO = ScalarSet(
    name="xer_so",
    why=("XER[SO] both ways.  Every Rc=1 instruction copies SO into CR0[SO] and "
         "every compare copies it into the target CR field, so SO=1 is the only "
         "way to see that copy happen at all; and SO is sticky, so a vector must "
         "check it is *not* cleared by an OE=1 instruction that does not overflow."),
    values=(0, 1),
)

XER_OV = ScalarSet(
    name="xer_ov",
    why=("XER[OV] both ways as an input.  OV is *not* sticky: an OE=1 "
         "instruction that does not overflow must clear it.  Starting from OV=1 "
         "is the only way to observe that clearing."),
    values=(0, 1),
)

XER_BC = ScalarSet(
    name="xer_bc",
    why=("XER[BC] byte counts for lswx/stswx/lscbx.  0 is the POWER no-op case "
         "(no memory reference at all, and CR0 undefined for lscbx), 1-3 fill a "
         "register partially, 4 fills exactly one, 5 starts a second, 32 wraps "
         "the register sequence past r31, and 127 is the field maximum."),
    values=(0, 1, 2, 3, 4, 5, 8, 31, 32, 33, 126, 127),
)

XER_CMPB = ScalarSet(
    name="xer_cmpb",
    why=("XER[CMPB] compare bytes for lscbx.  0x00 and 0xFF are the two "
         "patterns most likely to be present in test data by accident, and the "
         "sign-bit byte 0x80 catches a signed comparison where the manual "
         "specifies an equality test."),
    values=(0x00, 0x01, 0x7F, 0x80, 0xAA, 0xFF),
)

CR_FIELD_VALUES = ScalarSet(
    name="cr_field_values",
    why=("All sixteen values of a 4-bit CR field.  CR-logical instructions and "
         "the branch BI/BO decode index single bits, so only full enumeration "
         "catches a field-index or bit-order slip (the model stores CR field 0 "
         "in sail bits 31..28 — a reversal is silent otherwise)."),
    values=tuple(range(16)),
)

SPRG_MARKERS = ScalarSet(
    name="spr_markers",
    why=("Distinct markers for SPR round-trip tests (mtspr/mfspr).  Values with "
         "every bit set catch registers that silently mask reserved bits, which "
         "is exactly the SDR1/HID0/PIR divergence recorded in the undefined-SPR-bit divergence in spec/FORMAT.md."),
    values=(0x00000000, 0xFFFFFFFF, 0xAAAAAAAA, 0x55555555, 0x0000FFFF, 0xFFFF0000),
)

SCALAR_SETS: Dict[str, ScalarSet] = {
    s.name: s for s in (
        EXTREMES, WALKING_ONES, WALKING_ZEROS, BYTE_PATTERNS, SIGN_BOUNDARY,
        SHIFT_AMOUNTS, SHIFT_COUNT_REGISTERS, ROTATE_AMOUNTS, MQ_CORNERS,
        XER_CA, XER_SO, XER_OV, XER_BC, XER_CMPB, CR_FIELD_VALUES, SPRG_MARKERS,
    )
}


# ---------------------------------------------------------------------------
# Tuple sets — the corners that only bite in combination
# ---------------------------------------------------------------------------

CARRY_ACROSS_BIT31 = TupleSet(
    name="carry_across_bit31",
    why=("Addend triples (a, b, carry-in) that drive the carry chain into and "
         "out of bit 31 — the corner the boundary-value rationale names explicitly, because "
         "add_with_carry computes both XER[CA] and XER[OV] with branch-free bit "
         "arithmetic that no amount of branch coverage can reach.  Each tuple "
         "pins a different combination of {carry out of bit 30 into 31} x "
         "{carry out of bit 31} x {signed overflow}, including the two cases "
         "where CA and OV disagree, which is where implementations that compute "
         "one from the other break."),
    labels=("a", "b", "ca_in"),
    tuples=(
        (0x7FFFFFFF, 0x00000001, 0),   # carry INTO bit 31 only: OV=1, CA=0
        (0x80000000, 0x80000000, 0),   # carry OUT of bit 31 only: CA=1, OV=1, result 0
        (0xFFFFFFFF, 0x00000001, 0),   # carry out with zero result: CA=1, OV=0
        (0xFFFFFFFF, 0x00000000, 1),   # carry out produced solely by the carry-in
        (0x7FFFFFFF, 0x00000000, 1),   # carry-in alone overflows into bit 31
        (0x7FFFFFFF, 0x7FFFFFFF, 0),   # two largest positives: OV=1, CA=0
        (0x80000000, 0xFFFFFFFF, 0),   # most negative + -1: OV=1, CA=1
        (0xFFFFFFFF, 0xFFFFFFFF, 1),   # -1 + -1 + 1: CA=1, OV=0, result -1
        (0x00000000, 0x00000000, 1),   # carry-in with zero addends: result 1, CA=0
        (0x80000000, 0x7FFFFFFF, 1),   # exactly wraps to zero via the carry-in: CA=1
        (0x40000000, 0x40000000, 0),   # carry into bit 31 from bit 30: OV=1, CA=0
        (0xC0000000, 0xC0000000, 0),   # carry out of 31 with a negative result: CA=1, OV=0
    ),
    notes=(
        "carry into bit 31 without carry out (signed overflow, no carry)",
        "carry out of bit 31 with a zero result",
        "carry out with no signed overflow (the -1 + 1 case)",
        "carry produced only by XER[CA] as carry-in (adde/addze)",
        "carry-in turns the largest positive into the most negative",
        "both addends positive, sum exceeds 2^31-1",
        "0x80000000 + -1: both CA and OV set",
        "all-ones plus all-ones plus carry-in: CA set, no signed overflow",
        "carry-in is the entire result (addze with CA=1)",
        "sum is exactly 2^32: result zero, CA set",
        "carry from bit 30 into bit 31 sets OV but never CA",
        "two large negatives: carry out, result still negative, no OV",
    ),
)

SUBTRACT_BORROW = TupleSet(
    name="subtract_borrow",
    why=("Operand pairs for the subtract-from family, which the model computes "
         "as ¬a + b + 1 — so subf records a *carry*, not a borrow.  These pairs "
         "pin the cases where a borrow-based implementation gets XER[CA] exactly "
         "inverted, plus the a == b case where the carry is 1 and the result 0."),
    labels=("a", "b"),
    tuples=(
        (0x00000000, 0x00000000),   # 0 - 0: result 0, CA=1 (¬0 + 0 + 1 carries)
        (0x00000001, 0x00000000),   # 0 - 1: result -1, CA=0 (a true borrow)
        (0x00000000, 0x00000001),   # 1 - 0: result 1, CA=1
        (0x12345678, 0x12345678),   # a == b: result 0, CA=1
        (0x80000000, 0x7FFFFFFF),   # 0x7FFFFFFF - 0x80000000: signed overflow
        (0x7FFFFFFF, 0x80000000),   # 0x80000000 - 0x7FFFFFFF: signed overflow the other way
        (0xFFFFFFFF, 0x00000000),   # 0 - (-1) = 1: CA=0
        (0x00000000, 0xFFFFFFFF),   # -1 - 0: CA=1, result -1
    ),
)

MULTIPLY_CORNERS = TupleSet(
    name="multiply_corners",
    why=("Operand pairs whose 64-bit product straddles the 32-bit boundary.  "
         "mullw keeps the low word and reports overflow from the *full* product; "
         "mulhw/mulhwu keep the high word with opposite signedness.  These pairs "
         "make the three instructions disagree, so an implementation that shares "
         "one multiplier with the wrong signedness or the wrong half fails."),
    labels=("a", "b"),
    tuples=(
        (0x00010000, 0x00010000),   # 2^16 * 2^16 = 2^32: low word 0, high word 1
        (0x0000FFFF, 0x0000FFFF),   # largest product still fitting in 32 bits
        (0x00010000, 0x00010001),   # smallest product that overflows into bit 32
        (0x7FFFFFFF, 0x00000002),   # 2^32-2: signed overflow, unsigned fits
        (0x40000000, 0x00000002),   # exactly 2^31: signed overflow, unsigned does not
        (0x80000000, 0xFFFFFFFF),   # -2^31 * -1 = 2^31: signed overflow, high word 0
        (0x80000000, 0x80000000),   # -2^31 squared = 2^62: high word differs by signedness
        (0xFFFFFFFF, 0xFFFFFFFF),   # -1 * -1 signed = 1; unsigned = 2^64-2^33+1
        (0xFFFFFFFF, 0x00000002),   # -2 signed vs 2^33-2 unsigned: high word 0xFFFFFFFF vs 1
        (0x00000000, 0x80000000),   # zero times the sign bit: result and OV both zero
    ),
)

DIVIDE_SIGNED = TupleSet(
    name="divide_signed",
    why=("Dividend/divisor pairs for divw, including both architecturally "
         "undefined cases (see generator/undefined) and the four sign "
         "combinations of truncation toward zero — the direction C's '/' and "
         "Python's '//' disagree on, which is the single most common divide bug "
         "in an emulator."),
    labels=("dividend", "divisor"),
    tuples=(
        (0x00000007, 0x00000002),   # +7 / +2 = 3 remainder 1
        (0xFFFFFFF9, 0x00000002),   # -7 / +2 = -3 (toward zero), NOT -4
        (0x00000007, 0xFFFFFFFE),   # +7 / -2 = -3 (toward zero)
        (0xFFFFFFF9, 0xFFFFFFFE),   # -7 / -2 = +3
        (0x80000000, 0xFFFFFFFF),   # UNDEFINED: -2^31 / -1 overflows; OV set with OE=1
        (0x80000000, 0x00000001),   # -2^31 / 1: the largest defined magnitude
        (0x00000001, 0x00000000),   # UNDEFINED: divide by zero
        (0x00000000, 0x00000000),   # UNDEFINED: 0 / 0
        (0x80000000, 0x00000000),   # UNDEFINED: most negative over zero
        (0x00000000, 0x00000001),   # 0 / 1 = 0: CR0[EQ] with Rc=1
        (0x7FFFFFFF, 0xFFFFFFFF),   # largest positive / -1: exactly representable
        (0xFFFFFFFF, 0xFFFFFFFF),   # -1 / -1 = 1
    ),
)

DIVIDE_UNSIGNED = TupleSet(
    name="divide_unsigned",
    why=("Dividend/divisor pairs for divwu.  The pairs with the sign bit set "
         "give a quotient no signed divide can produce, so an implementation "
         "that reuses divw's signed path fails; divide-by-zero is the only "
         "undefined case."),
    labels=("dividend", "divisor"),
    tuples=(
        (0xFFFFFFFF, 0x00000001),   # 2^32-1 / 1: quotient needs all 32 bits unsigned
        (0xFFFFFFFF, 0xFFFFFFFF),   # 2^32-1 / 2^32-1 = 1 (signed would be -1/-1)
        (0x80000000, 0x00000002),   # 2^31 / 2 = 2^30: signed would divide a negative
        (0xFFFFFFFF, 0x80000000),   # quotient 1, large remainder
        (0x00000001, 0x00000000),   # UNDEFINED: divide by zero
        (0x00000000, 0x00000000),   # UNDEFINED: 0 / 0
        (0x00000000, 0x00000001),   # 0 / 1 = 0
        (0x0000FFFF, 0x00000010),   # ordinary small case for a sanity anchor
    ),
)

POWER_DIVIDE = TupleSet(
    name="power_divide",
    why=("(rA, MQ, rB) triples for the POWER div/divs (601-only).  div's "
         "dividend is the 64-bit (rA||MQ), so MQ is a real operand and not "
         "scratch; the triples cover a quotient that just fits, one that just "
         "does not (overflow → rD, MQ and CR0 all undefined), the one overflow "
         "the manual *defines* (-2^31 / -1 → rD = -2^31, MQ = 0), and the "
         "remainder-sign rule (remainder takes the dividend's sign)."),
    labels=("ra", "mq", "rb"),
    tuples=(
        (0x00000000, 0x00000007, 0x00000002),   # 7 / 2: quotient 3, remainder 1 in MQ
        (0x00000000, 0x00000007, 0xFFFFFFFE),   # 7 / -2: quotient -3, remainder +1
        (0xFFFFFFFF, 0xFFFFFFF9, 0x00000002),   # -7 / 2: remainder takes the dividend's sign
        (0x00000000, 0x80000000, 0x00000001),   # dividend 2^31 / 1: quotient does NOT fit
        (0x00000000, 0x7FFFFFFF, 0x00000001),   # dividend 2^31-1 / 1: largest that fits
        (0xFFFFFFFF, 0x80000000, 0xFFFFFFFF),   # -2^31 / -1: the DEFINED overflow
        (0x00000001, 0x00000000, 0x00000001),   # dividend 2^32 / 1: overflow, undefined
        (0x00000000, 0x00000001, 0x00000000),   # divide by zero: overflow, undefined
        (0x80000000, 0x00000000, 0x00000002),   # very negative 64-bit dividend / 2
    ),
)

COMPARE_SIGNEDNESS = TupleSet(
    name="compare_signedness",
    why=("Pairs on which a signed and an unsigned comparison disagree.  cmp and "
         "cmpl differ only in this, and no branch in the model separates them "
         "for operands that stay below 0x80000000 — so a suite without these "
         "pairs cannot tell the two instructions apart at all."),
    labels=("a", "b"),
    tuples=(
        (0x7FFFFFFF, 0x80000000),   # signed a > b; unsigned a < b
        (0x80000000, 0x7FFFFFFF),   # signed a < b; unsigned a > b
        (0xFFFFFFFF, 0x00000000),   # signed -1 < 0; unsigned max > 0
        (0x00000000, 0xFFFFFFFF),   # mirror of the above
        (0x80000000, 0x80000000),   # equal, sign bit set: EQ in both readings
        (0xFFFFFFFF, 0xFFFFFFFE),   # signed -1 > -2; unsigned max > max-1 (agreeing case)
        (0x00000000, 0x00000000),   # equal zeros: the EQ anchor
    ),
)

MASK_FIELDS = TupleSet(
    name="mask_fields",
    why=("(MB, ME) pairs for the M-form rotates.  MASK(MB, ME) wraps when "
         "MB > ME, which is the only way to specify a mask with ones at both "
         "ends, and MB = ME + 1 specifies *all* ones — so an implementation "
         "that builds the mask by subtraction rather than by the wrap rule "
         "produces zero exactly where the architecture produces ones."),
    labels=("mb", "me"),
    tuples=(
        (0, 31),    # every bit: rlwinm degenerates to a rotate
        (0, 0),     # the sign bit alone
        (31, 31),   # the low bit alone
        (0, 15),    # high halfword
        (16, 31),   # low halfword
        (1, 0),     # MB = ME + 1: the all-ones wrap case
        (31, 0),    # wraps around: bits 31 and 0 only
        (24, 7),    # wraps: low byte and high byte
        (16, 15),   # MB = ME + 1 again, at the halfword boundary
        (8, 23),    # middle run, neither end at a boundary
    ),
)

SRA_CARRY = TupleSet(
    name="sra_carry",
    why=("(value, shift) pairs for sraw/srawi, whose XER[CA] rule — set iff the "
         "value is negative AND a 1-bit is shifted out — is branch-free bit "
         "arithmetic.  A shift of zero must always clear CA, a negative value "
         "with only zeros below the shift point must clear it, and the "
         "'32 or more' case must consult the whole value rather than the low "
         "bits."),
    labels=("value", "shift"),
    tuples=(
        (0xFFFFFFFF, 0),    # negative, shift 0: CA must be 0 (nothing shifted out)
        (0xFFFFFFFF, 1),    # negative with a 1 shifted out: CA=1
        (0xFFFFFF00, 8),    # negative but only zeros shifted out: CA=0
        (0xFFFFFF01, 8),    # negative with a 1 just inside the shifted-out field: CA=1
        (0x7FFFFFFF, 31),   # positive: CA always 0 whatever falls off
        (0x80000000, 31),   # negative, only the sign bit set: nothing shifted out, CA=0
        (0x80000001, 31),   # negative with a low 1: CA=1
        (0xFFFFFFFF, 32),   # "32 or more": result all ones, CA=1
        (0x80000000, 32),   # "32 or more" on a nonzero negative: CA=1 (whole value tested)
        (0x00000000, 32),   # zero: result 0, CA=0
    ),
)

TUPLE_SETS: Dict[str, TupleSet] = {
    s.name: s for s in (
        CARRY_ACROSS_BIT31, SUBTRACT_BORROW, MULTIPLY_CORNERS, DIVIDE_SIGNED,
        DIVIDE_UNSIGNED, POWER_DIVIDE, COMPARE_SIGNEDNESS, MASK_FIELDS, SRA_CARRY,
    )
}


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------

def scalar_set(name: str) -> ScalarSet:
    """Look a scalar set up by name, with a helpful error for typos."""
    try:
        return SCALAR_SETS[name]
    except KeyError:
        raise KeyError("no scalar set %r; known: %s"
                       % (name, ", ".join(sorted(SCALAR_SETS)))) from None


def tuple_set(name: str) -> TupleSet:
    """Look a tuple set up by name, with a helpful error for typos."""
    try:
        return TUPLE_SETS[name]
    except KeyError:
        raise KeyError("no tuple set %r; known: %s"
                       % (name, ", ".join(sorted(TUPLE_SETS)))) from None


def union(*names: str) -> Tuple[int, ...]:
    """Deduplicated union of the named scalar sets, in first-seen order."""
    seen: Dict[int, None] = {}
    for n in names:
        for v in scalar_set(n):
            seen.setdefault(v, None)
    return tuple(seen)


#: The default operand pool for a general 32-bit GPR slot: the word corners,
#: the walking bits and the byte patterns.  111 distinct values.
GENERAL_POOL: Tuple[int, ...] = union(
    "extremes", "walking_ones", "walking_zeros", "byte_patterns", "sign_boundary")


def cross(*sets: Iterable[int]) -> Iterator[Tuple[int, ...]]:
    """Cartesian product of any number of value iterables.

    Materializes each iterable once, so generators are safe to pass.
    """
    pools: Sequence[Tuple[int, ...]] = [tuple(s) for s in sets]
    if not pools:
        return iter(())

    def rec(i: int, acc: Tuple[int, ...]) -> Iterator[Tuple[int, ...]]:
        if i == len(pools):
            yield acc
            return
        for v in pools[i]:
            yield from rec(i + 1, acc + (v,))

    return rec(0, ())


def summary() -> Dict[str, int]:
    """``{set name: number of entries}`` for every set, for coverage reports."""
    out = {n: len(s) for n, s in SCALAR_SETS.items()}
    out.update({n: len(s) for n, s in TUPLE_SETS.items()})
    return out
