"""Floating-point operand library: Berkeley TestFloat cases + directed hard cases.

The boundary-value rationale says of floating point: *"do not invent operands — import Berkeley
TestFloat operand sets"*.  TestFloat has no operand data files: it generates its
cases algorithmically in ``source/genCases_f32.c`` / ``genCases_f64.c`` from four
constant tables per format.  This module therefore

* carries those constant tables **verbatim** in :mod:`values.testfloat_tables`
  (extracted mechanically from TestFloat 3e — see that module's header and the
  README for provenance and the retained BSD notice), and
* reimplements the case *sequences* — ``genCases_f{32,64}_a``, ``_ab``, ``_abc``
  at test levels 1 and 2 — in :func:`cases_a`, :func:`cases_ab`, :func:`cases_abc`,
  including TestFloat's subcase interleaving of enumerated and random operands.

On top of that it adds what TestFloat cannot know about: the PowerPC 601
specifics (operands live in 64-bit FPRs even for single-precision instructions,
all four FPSCR[RN] modes, the FPSCR enable bits, the 601's unimplemented FPSCR
bits) and a set of **directed hard cases** whose defining property is checked by
exact rational arithmetic in the test-suite rather than asserted in a comment.

601 constraints observed here (``model/ppc_regs.sail``, ``model/ppc_insts_fp.sail``):

* FPSCR VXSOFT (manual 21) and VXSQRT (22) are **not implemented**, nor is
  manual bit 20 or 29 — ``fpscr_implemented = 0xFFFFF1FB``.  No case below
  depends on them, and :data:`ENABLE_SETTINGS` never sets them.
* ``fp_exceptions_enabled()`` is ``(MSR[FE0] | MSR[FE1]) & FPSCR[FEX]``; the
  601 has no imprecise modes, so the only MSR axis is "enabled or not".
* ``fsqrt``, ``fres``, ``frsqrte``, ``fsel`` and ``stfiwx`` do not exist on the
  601, so no case targets them.
"""

from dataclasses import dataclass, field
from fractions import Fraction
from enum import Enum
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from . import testfloat_tables as tf


# ---------------------------------------------------------------------------
# Formats
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Format:
    """An IEEE 754 binary interchange format."""

    name: str
    width: int
    exp_bits: int
    frac_bits: int

    @property
    def precision(self) -> int:
        """Significand bits including the implicit leading one (24 / 53)."""
        return self.frac_bits + 1

    @property
    def bias(self) -> int:
        return (1 << (self.exp_bits - 1)) - 1

    @property
    def emin(self) -> int:
        """Exponent of the smallest normal number (-126 / -1022)."""
        return 1 - self.bias

    @property
    def emax(self) -> int:
        """Exponent of the largest finite number (127 / 1023)."""
        return self.bias

    @property
    def frac_mask(self) -> int:
        return (1 << self.frac_bits) - 1

    @property
    def exp_mask(self) -> int:
        return (1 << self.exp_bits) - 1

    @property
    def sign_bit(self) -> int:
        return 1 << (self.width - 1)

    @property
    def quiet_bit(self) -> int:
        """The fraction MSB: set = quiet NaN, clear = signaling NaN."""
        return 1 << (self.frac_bits - 1)

    # -- canonical encodings ------------------------------------------------

    def encode(self, sign: int, biased_exp: int, frac: int) -> int:
        if not 0 <= biased_exp <= self.exp_mask:
            raise ValueError("biased exponent %d out of range for %s" % (biased_exp, self.name))
        if not 0 <= frac <= self.frac_mask:
            raise ValueError("fraction 0x%X out of range for %s" % (frac, self.name))
        return ((sign & 1) << (self.width - 1)) | (biased_exp << self.frac_bits) | frac

    def decode(self, bits: int) -> Tuple[int, int, int]:
        """``(sign, biased_exp, frac)``."""
        return ((bits >> (self.width - 1)) & 1,
                (bits >> self.frac_bits) & self.exp_mask,
                bits & self.frac_mask)

    def zero(self, sign: int = 0) -> int:
        return self.encode(sign, 0, 0)

    def infinity(self, sign: int = 0) -> int:
        return self.encode(sign, self.exp_mask, 0)

    def default_qnan(self, sign: int = 0) -> int:
        """The QNaN a disabled invalid operation generates (§2.5.2.7)."""
        return self.encode(sign, self.exp_mask, self.quiet_bit)

    def qnan(self, payload: int = 0, sign: int = 0) -> int:
        return self.encode(sign, self.exp_mask, self.quiet_bit | (payload & (self.quiet_bit - 1)))

    def snan(self, payload: int = 1, sign: int = 0) -> int:
        payload &= self.quiet_bit - 1
        if payload == 0:
            raise ValueError("a signaling NaN needs a nonzero payload")
        return self.encode(sign, self.exp_mask, payload)

    def min_subnormal(self, sign: int = 0) -> int:
        return self.encode(sign, 0, 1)

    def max_subnormal(self, sign: int = 0) -> int:
        return self.encode(sign, 0, self.frac_mask)

    def min_normal(self, sign: int = 0) -> int:
        return self.encode(sign, 1, 0)

    def max_normal(self, sign: int = 0) -> int:
        return self.encode(sign, self.exp_mask - 1, self.frac_mask)

    def one(self, sign: int = 0) -> int:
        return self.encode(sign, self.bias, 0)


F32 = Format("f32", 32, 8, 23)
F64 = Format("f64", 64, 11, 52)
FORMATS = {"f32": F32, "f64": F64}


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

class FpClass(Enum):
    """The six operand classes every case in this module claims membership of."""

    ZERO = "zero"
    SUBNORMAL = "subnormal"
    NORMAL = "normal"
    INFINITY = "infinity"
    QNAN = "qnan"
    SNAN = "snan"


def classify(bits: int, fmt: Format = F64) -> FpClass:
    """Classify a bit pattern.

    Matches ``fp_kind`` in ``model/ppc_softfloat.sail``, including the
    IEEE-754-2008 quiet-bit convention the 601 uses (fraction MSB set = quiet).
    """
    _, exp, frac = fmt.decode(bits)
    if exp == 0:
        return FpClass.ZERO if frac == 0 else FpClass.SUBNORMAL
    if exp == fmt.exp_mask:
        if frac == 0:
            return FpClass.INFINITY
        return FpClass.QNAN if frac & fmt.quiet_bit else FpClass.SNAN
    return FpClass.NORMAL


def sign_of(bits: int, fmt: Format = F64) -> int:
    return (bits >> (fmt.width - 1)) & 1


def is_nan(bits: int, fmt: Format = F64) -> bool:
    return classify(bits, fmt) in (FpClass.QNAN, FpClass.SNAN)


def is_finite(bits: int, fmt: Format = F64) -> bool:
    return classify(bits, fmt) in (FpClass.ZERO, FpClass.SUBNORMAL, FpClass.NORMAL)


def exact_value(bits: int, fmt: Format = F64) -> Fraction:
    """The exact rational value of a finite operand (raises for inf/NaN)."""
    cls = classify(bits, fmt)
    if cls in (FpClass.INFINITY, FpClass.QNAN, FpClass.SNAN):
        raise ValueError("%s has no rational value" % cls.value)
    sign, exp, frac = fmt.decode(bits)
    if exp == 0:
        mag = Fraction(frac, 1) * Fraction(1, 1 << (fmt.bias - 1 + fmt.frac_bits))
    else:
        sig = (1 << fmt.frac_bits) | frac
        shift = exp - fmt.bias - fmt.frac_bits
        mag = Fraction(sig) * (Fraction(1 << shift) if shift >= 0
                               else Fraction(1, 1 << -shift))
    return -mag if sign else mag


def pack_exact(value: Fraction, fmt: Format = F64) -> int:
    """Encode an exactly representable rational; raise if it is not exact.

    Used to build directed hard cases from their defining arithmetic rather
    than from hand-typed hex, so a typo becomes an exception instead of a
    silently wrong operand.

    Note that ``Fraction`` has no signed zero, so a negative zero encodes as
    ``+0``; the sign of a zero result is an FP-semantics question the model
    answers, not something this helper can carry.
    """
    if value == 0:
        return fmt.zero(0)
    sign = 1 if value < 0 else 0
    mag = -value if value < 0 else value
    # Smallest representable step, then check the value is a whole multiple.
    e = _floor_log2(mag)
    lsb = max(e - fmt.precision + 1, fmt.emin - fmt.precision + 1)
    scaled = mag / _pow2(lsb)
    if scaled.denominator != 1:
        raise ValueError("%s is not exactly representable in %s" % (value, fmt.name))
    sig = int(scaled)
    if sig >= (1 << fmt.precision):
        raise ValueError("%s overflows %s" % (value, fmt.name))
    if e < fmt.emin:                       # subnormal
        return fmt.encode(sign, 0, sig)
    if e > fmt.emax:
        raise ValueError("%s overflows %s" % (value, fmt.name))
    return fmt.encode(sign, e + fmt.bias, sig - (1 << fmt.frac_bits))


def _pow2(n: int) -> Fraction:
    return Fraction(1 << n) if n >= 0 else Fraction(1, 1 << -n)


def _floor_log2(x: Fraction) -> int:
    """floor(log2(x)) for a positive rational, by integer bit lengths."""
    if x <= 0:
        raise ValueError("_floor_log2 needs a positive value")
    e = x.numerator.bit_length() - x.denominator.bit_length()
    if x < _pow2(e):
        e -= 1
    elif x >= _pow2(e + 1):
        e += 1
    return e


# ---------------------------------------------------------------------------
# An independent exact rounder, used to VERIFY the directed cases
# ---------------------------------------------------------------------------

#: FPSCR[RN] encodings (docs/DECISIONS.md §3.3; MPC601UM Table 2-1).
RN_NEAREST, RN_ZERO, RN_UP, RN_DOWN = 0, 1, 2, 3
ROUNDING_MODES: Tuple[int, ...] = (RN_NEAREST, RN_ZERO, RN_UP, RN_DOWN)
ROUNDING_MODE_NAMES = {
    RN_NEAREST: "round-to-nearest-even",
    RN_ZERO: "round-toward-zero",
    RN_UP: "round-toward-+infinity",
    RN_DOWN: "round-toward--infinity",
}


@dataclass(frozen=True)
class Rounded:
    """The outcome of rounding an exact value into a format."""

    value: Fraction        # the rounded value (may be 0 or a power-of-two overflow)
    inexact: bool
    incremented: bool
    tiny: bool             # magnitude below the smallest normal BEFORE rounding
    overflow: bool         # magnitude above the largest finite AFTER rounding
    is_tie: bool           # the exact value was exactly a midpoint


def round_exact(value: Fraction, fmt: Format = F64, rn: int = RN_NEAREST) -> Rounded:
    """Round an exact rational to ``fmt`` under ``rn``.

    This is a small, independent reference — deliberately *not* a port of the
    model's ``fp_round`` — whose only job is to let the test-suite check that a
    directed case really is the tie / boundary / overflow it claims to be.
    Expected vector outputs always come from the model, never from here.
    """
    if value == 0:
        return Rounded(Fraction(0), False, False, False, False, False)
    sign_neg = value < 0
    mag = -value if sign_neg else value
    e = _floor_log2(mag)
    tiny = e < fmt.emin
    lsb = max(e - fmt.precision + 1, fmt.emin - fmt.precision + 1)
    scaled = mag / _pow2(lsb)
    q = int(scaled)                       # floor, magnitude is positive
    rem = scaled - q
    is_tie = rem == Fraction(1, 2)
    inexact = rem != 0
    if rn == RN_NEAREST:
        up = rem > Fraction(1, 2) or (is_tie and q % 2 == 1)
    elif rn == RN_ZERO:
        up = False
    elif rn == RN_UP:
        up = inexact and not sign_neg
    else:
        up = inexact and sign_neg
    if up:
        q += 1
    rounded_mag = q * _pow2(lsb)
    overflow = rounded_mag != 0 and _floor_log2(rounded_mag) > fmt.emax
    return Rounded(-rounded_mag if sign_neg else rounded_mag,
                   inexact, up, tiny, overflow, is_tie)


def result_class(value: Fraction, fmt: Format = F64) -> FpClass:
    """Class of an exactly-representable rounded magnitude."""
    if value == 0:
        return FpClass.ZERO
    mag = -value if value < 0 else value
    e = _floor_log2(mag)
    if e < fmt.emin:
        return FpClass.SUBNORMAL
    if e > fmt.emax:
        return FpClass.INFINITY
    return FpClass.NORMAL


# ---------------------------------------------------------------------------
# TestFloat sequences  (port of genCases_f32.c / genCases_f64.c)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Tables:
    qin: Sequence[int]
    qout: Sequence[int]
    p1: Sequence[int]
    p2: Sequence[int]
    inf_masks: Sequence[int]
    inf_offsets: Sequence[int]


_TABLES = {
    "f32": _Tables(tf.F32_QIN, tf.F32_QOUT, tf.F32_P1, tf.F32_P2,
                   tf.F32_QINFWEIGHTMASKS, tf.F32_QINFWEIGHTOFFSETS),
    "f64": _Tables(tf.F64_QIN, tf.F64_QOUT, tf.F64_P1, tf.F64_P2,
                   tf.F64_QINFWEIGHTMASKS, tf.F64_QINFWEIGHTOFFSETS),
}


def tables(fmt: Format) -> _Tables:
    return _TABLES[fmt.name]


def qin_p1(fmt: Format = F64) -> Iterator[int]:
    """TestFloat's ``f*NextQInP1`` sequence: QIn exponents x P1 significands.

    ``len`` = ``NumQIn * NumP1`` = 88 for both formats.  The order matches
    TestFloat's (significand inner, exponent outer) so a case index is
    comparable with a TestFloat run.
    """
    t = tables(fmt)
    for exp in t.qin:
        for sig in t.p1:
            yield exp | sig


def qin_p2(fmt: Format = F64) -> Iterator[int]:
    """TestFloat's ``f*NextQInP2``: QIn exponents x P2 significands."""
    t = tables(fmt)
    for exp in t.qin:
        for sig in t.p2:
            yield exp | sig


def qout_p1(fmt: Format = F64) -> Iterator[int]:
    """TestFloat's ``f*NextQOutP1``: the output-range exponents x P1."""
    t = tables(fmt)
    for exp in t.qout:
        for sig in t.p1:
            yield exp | sig


def qout_p2(fmt: Format = F64) -> Iterator[int]:
    """TestFloat's ``f*NextQOutP2``: the output-range exponents x P2."""
    t = tables(fmt)
    for exp in t.qout:
        for sig in t.p2:
            yield exp | sig


class _Rng:
    """The random draws TestFloat's generators make, on a seeded stdlib RNG.

    TestFloat uses its own ``random.c``; reproducing its exact stream buys
    nothing here (the vectors carry their own seed in provenance, the provenance rules in spec/FORMAT.md),
    so the *distribution* is reproduced and the stream is ours and seeded.
    """

    def __init__(self, seed: int = 0):
        import random as _random
        self._r = _random.Random(seed)

    def n(self, limit: int) -> int:
        return self._r.randrange(limit)

    def bits(self, k: int) -> int:
        return self._r.getrandbits(k)


def random_qout_p3(fmt: Format, rng: _Rng) -> int:
    """Port of ``f*RandomQOutP3``: QOut exponent, significand = P2 + P2."""
    t = tables(fmt)
    return t.qout[rng.n(len(t.qout))] | (
        (t.p2[rng.n(len(t.p2))] + t.p2[rng.n(len(t.p2))]) & fmt.frac_mask)


def random_qout_pinf(fmt: Format, rng: _Rng) -> int:
    """Port of ``f*RandomQOutPInf``: QOut exponent, fully random significand."""
    t = tables(fmt)
    return t.qout[rng.n(len(t.qout))] | (rng.bits(fmt.width) & fmt.frac_mask)


def random_qinf_p3(fmt: Format, rng: _Rng) -> int:
    """Port of ``f*RandomQInfP3``: weighted random exponent, P2+P2 significand."""
    t = tables(fmt)
    k = rng.n(len(t.inf_masks))
    exp = ((rng.bits(16) << (fmt.width - 16)) & t.inf_masks[k]) + t.inf_offsets[k]
    return (exp | ((t.p2[rng.n(len(t.p2))] + t.p2[rng.n(len(t.p2))]) & fmt.frac_mask)) \
        & ((1 << fmt.width) - 1)


def random_qinf_pinf(fmt: Format, rng: _Rng) -> int:
    """Port of ``f*RandomQInfPInf``: weighted random exponent and significand."""
    t = tables(fmt)
    k = rng.n(len(t.inf_masks))
    return ((rng.bits(fmt.width) & (t.inf_masks[k] | fmt.frac_mask))
            + t.inf_offsets[k]) & ((1 << fmt.width) - 1)


def random_value(fmt: Format, rng: _Rng) -> int:
    """Port of ``f*Random``: the 3/1/3/1 mix of the four random generators."""
    sel = rng.bits(3)
    if sel < 3:
        return random_qout_p3(fmt, rng)
    if sel == 3:
        return random_qout_pinf(fmt, rng)
    if sel < 7:
        return random_qinf_p3(fmt, rng)
    return random_qinf_pinf(fmt, rng)


def cases_a(fmt: Format = F64, level: int = 1, seed: int = 0,
            limit: Optional[int] = None) -> Iterator[int]:
    """Port of ``genCases_f*_a``: the one-operand case stream.

    Level 1 emits, per enumerated value, two random values then the enumerated
    one (``3 * NumQOutP1`` cases); level 2 emits one random then the enumerated
    one over the P2 table (``2 * NumQOutP2`` cases).
    """
    rng = _Rng(seed)
    seq = qout_p1(fmt) if level == 1 else qout_p2(fmt)
    n = 0
    for a in seq:
        randoms = 2 if level == 1 else 1
        for _ in range(randoms):
            yield random_value(fmt, rng)
            n += 1
            if limit is not None and n >= limit:
                return
        yield a
        n += 1
        if limit is not None and n >= limit:
            return


def cases_ab(fmt: Format = F64, level: int = 1, seed: int = 0,
             limit: Optional[int] = None) -> Iterator[Tuple[int, int]]:
    """Port of ``genCases_f*_ab``: the two-operand case stream.

    Level 1 walks the full ``QInP1 x QInP1`` cross-product and emits six
    subcases per step — (random, random), (enumerated A, random),
    (random, random), (random, enumerated B), (random, random),
    (enumerated A, enumerated B) — which is TestFloat's way of mixing coverage
    of the enumerated corners with coverage of their neighbourhoods.  Level 2
    walks ``QInP2 x QInP2`` with one random pair per enumerated pair.

    Total at level 1: ``6 * 88 * 88`` = 46,464 pairs for either format.
    """
    rng = _Rng(seed)
    n = 0

    def emit(pair: Tuple[int, int]) -> Iterator[Tuple[int, int]]:
        nonlocal n
        yield pair
        n += 1

    if level == 1:
        for a in qin_p1(fmt):
            for b in qin_p1(fmt):
                for sub in range(6):
                    if sub in (0, 2, 4):
                        pair = (random_value(fmt, rng), random_value(fmt, rng))
                    elif sub == 1:
                        pair = (a, random_value(fmt, rng))
                    elif sub == 3:
                        pair = (random_value(fmt, rng), b)
                    else:
                        pair = (a, b)
                    yield from emit(pair)
                    if limit is not None and n >= limit:
                        return
    else:
        for a in qin_p2(fmt):
            for b in qin_p2(fmt):
                yield from emit((random_value(fmt, rng), random_value(fmt, rng)))
                if limit is not None and n >= limit:
                    return
                yield from emit((a, b))
                if limit is not None and n >= limit:
                    return


def cases_abc(fmt: Format = F64, level: int = 1, seed: int = 0,
              limit: Optional[int] = None) -> Iterator[Tuple[int, int, int]]:
    """Port of ``genCases_f*_abc``: the three-operand (multiply-add) stream.

    Level 1 emits nine subcases per enumerated triple, mixing each operand
    position between enumerated and random exactly as ``genCases_f64_abc_next``
    does; level 2 emits one random triple per enumerated triple.  The order of
    the tuple is TestFloat's ``(a, b, c)``; a PowerPC ``fmadd frD,frA,frC,frB``
    computes ``a*c + b``, so the caller decides which position feeds which
    register field (see :func:`fma_operand_order`).
    """
    rng = _Rng(seed)
    n = 0
    if level == 1:
        for a in qin_p1(fmt):
            for b in qin_p1(fmt):
                for c in qin_p1(fmt):
                    r = lambda: random_value(fmt, rng)   # noqa: E731
                    triples = (
                        (r(), r(), c),
                        (a, b, r()),
                        (r(), r(), r()),
                        (r(), b, c),
                        (a, r(), r()),
                        (r(), b, r()),
                        (a, r(), c),
                        (r(), r(), r()),
                        (a, b, c),
                    )
                    for t in triples:
                        yield t
                        n += 1
                        if limit is not None and n >= limit:
                            return
    else:
        for a in qin_p2(fmt):
            for b in qin_p2(fmt):
                for c in qin_p2(fmt):
                    for t in ((random_value(fmt, rng), random_value(fmt, rng),
                               random_value(fmt, rng)), (a, b, c)):
                        yield t
                        n += 1
                        if limit is not None and n >= limit:
                            return


def fma_operand_order(a: int, b: int, c: int) -> Dict[str, int]:
    """Map a TestFloat ``(a, b, c)`` triple onto PowerPC's frA/frB/frC.

    TestFloat's ``mulAdd`` computes ``a * b + c``; PowerPC's ``fmadd`` computes
    ``frA * frC + frB``.  So TestFloat's ``a``/``b`` are the multiplicands
    (frA, frC) and its ``c`` is the addend (frB).  Getting this backwards is a
    silent way to test the wrong thing, which is why it is a named function.
    """
    return {"fra": a, "frc": b, "frb": c}


# ---------------------------------------------------------------------------
# PowerPC glue: single-precision operands live in 64-bit FPRs
# ---------------------------------------------------------------------------

def single_to_double(bits32: int) -> int:
    """Widen a single-format word to the double an ``lfs`` would load.

    Mirrors ``fp_single_to_double`` (``model/ppc_insts_fp.sail``): normals
    rebias by bit copying, single denormals become *normal* doubles, and
    zero/inf/NaN copy through with the payload shifted left by 29.
    """
    bits32 &= 0xFFFFFFFF
    sign = (bits32 >> 31) & 1
    e = (bits32 >> 23) & 0xFF
    f = bits32 & 0x7FFFFF
    if e == 0 and f != 0:
        return pack_exact(Fraction(-f if sign else f) * _pow2(-149), F64)
    b = (bits32 >> 30) & 1
    fill = (b ^ 1) if 0 < e < 0xFF else b
    return ((sign << 63) | (b << 62) | (fill * 0b111) << 59
            | ((bits32 & 0x3FFFFFFF) << 29))


def double_to_single(bits64: int) -> int:
    """Narrow a double to the single-format word an ``stfs`` would store.

    Mirrors ``fp_double_to_single``.  Note the model's ``UNDEF`` note: below
    biased exponent 874 the operand is not representable as a single at all and
    the manual defines no result; the model continues the shift, delivering a
    signed zero.  ``generator/undefined`` marks the stored bytes undefined for
    exactly that range.
    """
    bits64 &= (1 << 64) - 1
    be = (bits64 >> 52) & 0x7FF
    sign = (bits64 >> 63) & 1
    if be > 896 or (bits64 & ((1 << 63) - 1)) == 0:
        return ((sign << 31) | (((bits64 >> 62) & 1) << 30)
                | ((bits64 >> 29) & 0x3FFFFFFF)) & 0xFFFFFFFF
    frac = (1 << 52) | (bits64 & ((1 << 52) - 1))
    shifted = frac >> (897 - be)
    return ((sign << 31) | ((shifted >> 29) & 0x7FFFFF)) & 0xFFFFFFFF


def single_operands_as_doubles(level: int = 1) -> Tuple[int, ...]:
    """TestFloat's f32 QIn x P1 operands, widened to the doubles an FPR holds.

    Single-precision PowerPC instructions read *double* operands and round the
    result to 24 bits (§2.5.5), so the correct single-precision operand set is
    the f32 TestFloat set widened exactly — not the f64 set truncated.  Every
    value here is representable as a single, so no case in this set falls foul
    of §2.5.5's "operand not representable as a single is undefined".
    """
    seq = qin_p1(F32) if level == 1 else qin_p2(F32)
    return tuple(single_to_double(v) for v in seq)


def is_single_representable(bits64: int) -> bool:
    """Is this double exactly the widening of some single?

    §2.5.5 makes a single-precision instruction's result **undefined** when an
    operand is not representable as a single, so the generator must be able to
    filter.  NaNs and infinities count as representable (their payload is
    simply truncated by the narrowing, which is what the 601 does).
    """
    cls = classify(bits64, F64)
    if cls is FpClass.INFINITY:
        return True
    if cls in (FpClass.QNAN, FpClass.SNAN):
        # The narrowing keeps only the top 23 fraction bits, so a payload with
        # anything in the low 29 bits does not survive the round trip.
        return (bits64 & ((1 << 29) - 1)) == 0
    if cls is FpClass.ZERO:
        return True
    try:
        pack_exact(exact_value(bits64, F64), F32)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# FPSCR settings to cross the operands with
# ---------------------------------------------------------------------------

#: The five FPSCR exception-enable bits the 601 implements, by the flat field
#: names of docs/DECISIONS.md §3.3.  VXSOFT/VXSQRT are absent by design.
ENABLE_BITS: Tuple[str, ...] = ("ve", "oe", "ue", "ze", "xe")


def _enables(**kw: int) -> Dict[str, int]:
    d = {b: 0 for b in ENABLE_BITS}
    d.update(kw)
    return d


#: Enable-bit settings worth crossing every FP operand set with.  Each named
#: setting exists because it selects a *different code path* in
#: ``fp_deliver``/``fp_finish``: an enabled invalid or zero-divide suppresses
#: the result write entirely, an enabled overflow or underflow scales the
#: exponent instead of clamping, and an enabled inexact changes only whether
#: the program exception is taken.
ENABLE_SETTINGS: Tuple[Tuple[str, Dict[str, int], str], ...] = (
    ("all_disabled", _enables(),
     "Every exception disabled: results are clamped/denormalized and no "
     "program exception is taken.  The baseline every other setting is "
     "compared against."),
    ("ve", _enables(ve=1),
     "Invalid-operation enabled: the target register and FPRF are NOT written "
     "(fp_deliver's suppress path), which is invisible unless the vector pins "
     "the old frD value."),
    ("oe", _enables(oe=1),
     "Overflow enabled: the result is the rounded value with its exponent "
     "scaled by 1536 (double) or 192 (single), not an infinity."),
    ("ue", _enables(ue=1),
     "Underflow enabled: the result is rounded as if the exponent range were "
     "unbounded, then scaled — so it is normalized, not denormalized, and "
     "tiny-but-exact results raise UX where they would not otherwise."),
    ("ze", _enables(ze=1),
     "Zero-divide enabled: the target register is not written."),
    ("xe", _enables(xe=1),
     "Inexact enabled: the result is unchanged but the program exception "
     "fires, which separates 'raised' from 'enabled' in fp_finish."),
    ("all_enabled", _enables(ve=1, oe=1, ue=1, ze=1, xe=1),
     "Every exception enabled: FEX is set by whichever condition occurs, and "
     "the suppression rules of the strongest condition win."),
)


def fpscr_settings(modes: Sequence[int] = ROUNDING_MODES
                   ) -> Iterator[Tuple[int, str, Dict[str, int]]]:
    """Cross product of rounding modes and enable settings.

    Yields ``(rn, setting_name, enables)`` — 4 x 7 = 28 combinations, the axis
    :mod:`values.bins` turns into functional coverage bins.
    """
    for rn in modes:
        for name, enables, _why in ENABLE_SETTINGS:
            yield rn, name, enables


# ---------------------------------------------------------------------------
# Directed hard cases
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FpCase:
    """One directed floating-point case.

    ``operands`` are 64-bit FPR patterns in the order the *operation* takes
    them: ``(a, b)`` for add/sub/mul/div and compare, ``(a, c, b)`` for the
    multiply-adds (matching ``frA * frC + frB``), ``(b,)`` for the unary ones.

    ``claims`` are machine-checkable statements about the case that
    ``tests/test_fp.py`` verifies with exact rational arithmetic.  Recognised
    keys: ``exact_tie``, ``inexact``, ``tiny``, ``overflow``, ``result_class``,
    ``result_exact_value`` (a Fraction), ``differs_from_double_rounding``.
    """

    name: str
    op: str
    single: bool
    operands: Tuple[int, ...]
    why: str
    claims: Dict[str, object] = field(default_factory=dict)
    rounding_modes: Tuple[int, ...] = ROUNDING_MODES

    @property
    def format(self) -> Format:
        """The format the *result* is rounded to."""
        return F32 if self.single else F64


def _d(value: Fraction) -> int:
    """Encode an exactly representable rational as a double bit pattern."""
    return pack_exact(value, F64)


def _p2(n: int) -> Fraction:
    return _pow2(n)


ONE = Fraction(1)


def _tie_cases() -> List[FpCase]:
    """Exact ties, in both precisions, on both parities."""
    out: List[FpCase] = []
    for single in (False, True):
        fmt = F32 if single else F64
        p = fmt.precision
        half_ulp = _p2(-p)                       # half an ulp at 1.0
        ulp = _p2(-(p - 1))
        suffix = "s" if single else ""
        out.append(FpCase(
            name="tie_even_down_f%s" % ("32" if single else "64"),
            op="fadd", single=single,
            operands=(_d(ONE), _d(half_ulp)),
            why=("1 + half-an-ulp is exactly the midpoint between 1 and 1+ulp. "
                 "Round-to-nearest-EVEN must return 1 (even significand); an "
                 "implementation that rounds half away from zero returns 1+ulp. "
                 "The two answers differ in the last bit and in FPSCR[FR], and "
                 "no branch in the model distinguishes them — only this operand "
                 "pair does.  (fadd%s)" % suffix),
            claims={"exact_tie": True, "inexact": True,
                    "result_exact_value": ONE, "result_class": "normal"},
        ))
        out.append(FpCase(
            name="tie_even_up_f%s" % ("32" if single else "64"),
            op="fadd", single=single,
            operands=(_d(ONE + ulp), _d(half_ulp)),
            why=("(1+ulp) + half-an-ulp is the midpoint between 1+ulp (odd "
                 "significand) and 1+2ulp (even).  Ties-to-even must round UP "
                 "here, the opposite direction from the previous case — which "
                 "is what separates ties-to-even from ties-to-zero.  (fadd%s)"
                 % suffix),
            claims={"exact_tie": True, "inexact": True,
                    "result_exact_value": ONE + 2 * ulp, "result_class": "normal"},
        ))
        out.append(FpCase(
            name="just_below_tie_f%s" % ("32" if single else "64"),
            op="fadd", single=single,
            operands=(_d(ONE), _d(half_ulp / 2)),
            why=("A quarter of an ulp above 1: below the midpoint, so nearest "
                 "rounds down to 1 while round-toward-+infinity rounds up to "
                 "1+ulp.  The pair (this case, the tie above) separates all "
                 "four rounding modes from one another.  (fadd%s)" % suffix),
            claims={"exact_tie": False, "inexact": True,
                    "result_exact_value": ONE, "result_class": "normal"},
        ))
    return out


def _double_rounding_cases() -> List[FpCase]:
    return [
        FpCase(
            name="double_rounding_fmadds",
            op="fmadd", single=True,
            # 257 * 2^-8 and 65281 * 2^-16 are both exact singles, and their
            # product is exactly (2^24+1) * 2^-24 = 1 + 2^-24, using the
            # factorisation 2^24+1 = 257 * 65281.  Keeping every operand
            # single-representable matters: §2.5.5 makes a single-precision
            # instruction's result UNDEFINED if an operand is not.
            operands=(_d(Fraction(257) * _p2(-8)),
                      _d(Fraction(65281) * _p2(-16)),
                      _d(_p2(-60))),
            why=("The classic double-rounding trap.  The exact result is "
                 "1 + 2^-24 + 2^-60, which is just ABOVE the single-precision "
                 "midpoint 1 + 2^-24 and so rounds to 1 + 2^-23.  An "
                 "implementation that rounds to double first gets exactly "
                 "1 + 2^-24 (a tie) and then rounds to even, returning 1.0 — "
                 "one ulp low, with FPSCR[FR] wrong too.  The model computes "
                 "the sum exactly and rounds once, so it must produce "
                 "1 + 2^-23.  All three operands are exact singles."),
            claims={"exact_tie": False, "inexact": True,
                    "result_exact_value": ONE + _p2(-23),
                    "differs_from_double_rounding": True,
                    "result_class": "normal"},
        ),
        FpCase(
            name="fma_exactness_cancellation",
            op="fmadd", single=False,
            operands=(_d(ONE + _p2(-52)), _d(ONE - _p2(-53)), _d(-ONE)),
            why=("(1+2^-52)(1-2^-53) - 1 = 2^-53 - 2^-105 exactly, and that "
                 "value is representable.  An implementation that rounds the "
                 "product before adding gets exactly 1, and then 1 - 1 = 0 — "
                 "the result is not merely inexact, it is the WRONG CLASS "
                 "(zero instead of a small normal).  This is the sharpest "
                 "available test of the model's claim that the 106-bit product "
                 "takes part in the addition (§2.5.1.1)."),
            claims={"inexact": False,
                    "result_exact_value": _p2(-53) - _p2(-105),
                    "differs_from_double_rounding": True,
                    "result_class": "normal"},
        ),
    ]


def _overflow_cases() -> List[FpCase]:
    max_d = exact_value(F64.max_normal(), F64)
    ulp_max = _p2(F64.emax - F64.frac_bits)             # 2^971
    return [
        FpCase(
            name="overflow_tie_to_infinity",
            op="fadd", single=False,
            operands=(F64.max_normal(), _d(ulp_max / 2)),
            why=("Exactly the midpoint between the largest finite double and "
                 "2^1024.  Ties-to-even rounds UP to 2^1024, which does not "
                 "exist — so this is an overflow, and with OE=0 the delivered "
                 "result is +infinity while with OE=1 it is the rounded value "
                 "scaled down by 1536.  Round-toward-zero on the same operands "
                 "delivers the largest finite instead, with no overflow at all: "
                 "one operand pair, four different answers."),
            claims={"exact_tie": True, "inexact": True, "overflow": True},
        ),
        FpCase(
            name="overflow_just_below",
            op="fadd", single=False,
            operands=(F64.max_normal(), _d(ulp_max / 4)),
            why=("A quarter of an ulp above the largest finite: below the "
                 "midpoint, so nearest rounds back down and there is NO "
                 "overflow — only inexactness.  The off-by-one neighbour of the "
                 "previous case, and the one that catches an implementation "
                 "that treats 'result exceeds max' as overflow before rounding."),
            claims={"exact_tie": False, "inexact": True, "overflow": False,
                    "result_exact_value": max_d},
        ),
        FpCase(
            name="overflow_single_from_double_operands",
            op="fadd", single=True,
            operands=(single_to_double(F32.max_normal()),
                      _d(_p2(F32.emax - F32.frac_bits) / 2)),
            why=("The same midpoint construction one format down: operands are "
                 "exactly representable as singles, the exact sum is the "
                 "midpoint between the largest single and 2^128, so fadds "
                 "overflows where fadd would not.  Catches a single-precision "
                 "path that rounds the significand to 24 bits but keeps the "
                 "double exponent range."),
            claims={"exact_tie": True, "inexact": True, "overflow": True},
        ),
        FpCase(
            name="overflow_multiply",
            op="fmul", single=False,
            operands=(F64.max_normal(), _d(Fraction(2))),
            why=("Largest finite times two: a plainly overflowing product, "
                 "where the disabled result depends on the rounding mode "
                 "(infinity for nearest and toward-+inf, largest finite for "
                 "toward-zero and toward--inf) per §5.4.7.4.1.  The ROUNDING "
                 "here is exact — the product needs no bits the format lacks, "
                 "only an exponent it lacks — yet a disabled overflow still "
                 "sets XX and FI, because the delivered value is not the value "
                 "the operation produced (the model's reading of Tables 2-1 "
                 "and 5-17 against §5.4.7.4.1).  That divergence between "
                 "'rounding was exact' and 'FI is set' is the whole point of "
                 "the case."),
            claims={"overflow": True, "inexact": False},
        ),
    ]


def _underflow_cases() -> List[FpCase]:
    min_normal = exact_value(F64.min_normal(), F64)
    min_sub = exact_value(F64.min_subnormal(), F64)
    max_sub = exact_value(F64.max_subnormal(), F64)
    return [
        FpCase(
            name="tiny_but_exact",
            op="fmul", single=False,
            operands=(F64.min_normal(), _d(Fraction(1, 2))),
            why=("The smallest normal halved is exactly 2^-1023: a subnormal "
                 "result with NO rounding error.  §5.4.7.5 detects tininess "
                 "BEFORE rounding, but with UE=0 an underflow is only signalled "
                 "if accuracy was actually lost — so UX must stay CLEAR here, "
                 "while with UE=1 it must be SET and the result scaled by 1536. "
                 "An implementation that raises UX on any subnormal result "
                 "fails; so does one that never raises it."),
            claims={"inexact": False, "tiny": True,
                    "result_exact_value": min_normal / 2,
                    "result_class": "subnormal"},
        ),
        FpCase(
            name="underflow_to_zero_tie",
            op="fmul", single=False,
            operands=(F64.min_subnormal(), _d(Fraction(1, 2))),
            why=("Half of the smallest subnormal is exactly the midpoint "
                 "between 0 and 2^-1074.  Ties-to-even gives +0 (even "
                 "significand), toward-+infinity gives 2^-1074, and the "
                 "underflow and inexact flags are set either way.  Catches "
                 "flush-to-zero implementations and wrong tie handling at the "
                 "very bottom of the format in one case."),
            claims={"exact_tie": True, "inexact": True, "tiny": True,
                    "result_class": "zero"},
        ),
        FpCase(
            name="subnormal_sum_reaches_normal",
            op="fadd", single=False,
            operands=(F64.max_subnormal(), F64.min_subnormal()),
            why=("The largest subnormal plus the smallest subnormal is exactly "
                 "the smallest NORMAL number.  Exact, so no underflow and no "
                 "inexact flag, but the result crosses the denormal/normal "
                 "boundary from below — the case an implementation with a "
                 "separate subnormal datapath most often gets wrong."),
            claims={"inexact": False, "tiny": False,
                    "result_exact_value": min_normal,
                    "result_class": "normal"},
        ),
        FpCase(
            name="normal_minus_ulp_is_subnormal",
            op="fsub", single=False,
            operands=(F64.min_normal(), F64.min_subnormal()),
            why=("The mirror of the previous case: the smallest normal minus "
                 "the smallest subnormal is exactly the largest subnormal. "
                 "Tiny before rounding but exact, so UX is set only when UE=1 "
                 "— the second half of the §5.4.7.5 rule."),
            claims={"inexact": False, "tiny": True,
                    "result_exact_value": max_sub,
                    "result_class": "subnormal"},
        ),
        FpCase(
            name="inexact_subnormal_division",
            op="fdiv", single=False,
            operands=(F64.min_normal(), _d(Fraction(3))),
            why=("A quotient in the subnormal range that no finite number of "
                 "bits can represent: tiny, inexact, and it exercises the only "
                 "primitive in ppc_softfloat.sail that is not computed exactly "
                 "— fp_div_eval's sticky remainder."),
            claims={"inexact": True, "tiny": True, "result_class": "subnormal"},
        ),
        FpCase(
            name="single_denormal_boundary",
            op="fmul", single=True,
            operands=(_d(_p2(-126)), _d(Fraction(1, 2))),
            why=("2^-127 is a perfectly ordinary double but a SUBNORMAL single. "
                 "fmuls must denormalize to 24-bit-in-single precision while "
                 "storing a normal double in frD (§2.5.5), which is the one "
                 "place the model's `single` flag changes the exponent clamp "
                 "rather than just the precision."),
            claims={"inexact": False, "tiny": True,
                    "result_exact_value": _p2(-127)},
        ),
    ]


def _sign_and_zero_cases() -> List[FpCase]:
    return [
        FpCase(
            name="zero_plus_negative_zero",
            op="fadd", single=False,
            operands=(F64.zero(0), F64.zero(1)),
            why=("(+0) + (-0) is +0 in every rounding mode EXCEPT toward "
                 "-infinity, where it is -0 (§2.5.3).  The only way to see the "
                 "rounding mode affect a result with no rounding in it."),
            claims={"result_class": "zero"},
        ),
        FpCase(
            name="negative_zero_plus_negative_zero",
            op="fadd", single=False,
            operands=(F64.zero(1), F64.zero(1)),
            why=("(-0) + (-0) keeps the sign in ALL modes, because it is an "
                 "addition of like-signed operands rather than an exact "
                 "cancellation — the carve-out the model implements explicitly."),
            claims={"result_class": "zero"},
        ),
        FpCase(
            name="exact_cancellation",
            op="fsub", single=False,
            operands=(_d(ONE), _d(ONE)),
            why=("x - x cancels exactly: +0 in three modes, -0 toward "
                 "-infinity.  Catches an implementation that copies the sign of "
                 "the first operand."),
            claims={"result_class": "zero", "inexact": False},
        ),
        FpCase(
            name="negative_result_from_positive_operands",
            op="fsub", single=False,
            operands=(_d(ONE), _d(Fraction(2))),
            why=("Sanity anchor: 1 - 2 = -1, an exact negative result with no flags at all.  Every corner-case suite needs one case whose expected output is obvious, so that a wholesale failure is distinguishable from a subtle one."),
            claims={"result_exact_value": Fraction(-1), "inexact": False,
                    "result_class": "normal"},
        ),
    ]


def _special_operand_cases() -> List[FpCase]:
    """Invalid operations, zero divide, and NaN propagation order."""
    qa = F64.qnan(payload=0x1AAAA)
    qb = F64.qnan(payload=0x2BBBB)
    qc = F64.qnan(payload=0x3CCCC)
    sa = F64.snan(payload=0x1DDDD)
    return [
        FpCase(name="invalid_inf_minus_inf", op="fadd", single=False,
               operands=(F64.infinity(0), F64.infinity(1)),
               why=("Infinity minus infinity: VXISI, and with VE=0 the default "
                    "QNaN 0x7FF8000000000000 is delivered while with VE=1 frD "
                    "is not written at all."),
               claims={"invalid": "vxisi"}),
        FpCase(name="invalid_zero_times_inf", op="fmul", single=False,
               operands=(F64.zero(0), F64.infinity(0)),
               why="Zero times infinity: VXIMZ (§5.4.7.2), in this operand order.",
               claims={"invalid": "vximz"}),
        FpCase(name="invalid_inf_times_zero", op="fmul", single=False,
               operands=(F64.infinity(1), F64.zero(0)),
               why=("The same invalid operation with the operands the other way "
                    "round and a negative infinity: the result QNaN's sign must "
                    "still be positive, because a generated QNaN is always +."),
               claims={"invalid": "vximz"}),
        FpCase(name="invalid_zero_over_zero", op="fdiv", single=False,
               operands=(F64.zero(0), F64.zero(0)),
               why=("Zero divided by zero raises VXZDZ, not the zero-divide ZX — the two conditions have separate FPSCR bits, separate enables and separate delivered results, and an implementation that routes 0/0 to the zero divide path returns an infinity where a QNaN is required."),
               claims={"invalid": "vxzdz"}),
        FpCase(name="invalid_inf_over_inf", op="fdiv", single=False,
               operands=(F64.infinity(0), F64.infinity(0)),
               why=("Infinity divided by infinity raises VXIDI, the third of the four divide-related invalid conditions; sharing a code path with VXZDZ or VXISI would show up here and nowhere else."),
               claims={"invalid": "vxidi"}),
        FpCase(name="zero_divide", op="fdiv", single=False,
               operands=(_d(ONE), F64.zero(0)),
               why=("Finite nonzero over zero: ZX, not an invalid operation. "
                    "With ZE=0 a correctly signed infinity is delivered; with "
                    "ZE=1 frD is not written."),
               claims={"zero_divide": True}),
        FpCase(name="zero_divide_negative", op="fdiv", single=False,
               operands=(_d(ONE), F64.zero(1)),
               why=("One divided by NEGATIVE zero: the zero divide still fires, and the delivered infinity takes the XOR of the operand signs — so an implementation that hard-codes a positive infinity for the zero-divide result fails only on this operand pair."),
               claims={"zero_divide": True}),
        FpCase(name="snan_operand_add", op="fadd", single=False,
               operands=(sa, _d(ONE)),
               why=("A signaling NaN operand: VXSNAN, and the delivered value "
                    "is the operand QUIETENED (its payload preserved), not the "
                    "default QNaN — the distinction §2.5.2.7 is explicit about."),
               claims={"invalid": "vxsnan"}),
        FpCase(name="qnan_propagation_a_wins", op="fmadd", single=False,
               operands=(qa, qc, qb),
               why=("All three operands are distinct quiet NaNs.  The result "
                    "must be frA's (§2.5.2.7's frA-frB-frC order), so a "
                    "propagation rule with the wrong priority is caught by the "
                    "payload alone.  No exception is raised: quiet NaNs "
                    "propagate without VX."),
               claims={"nan_propagation": "a"}),
        FpCase(name="qnan_propagation_b_wins", op="fmadd", single=False,
               operands=(_d(ONE), qc, qb),
               why=("frA is an ordinary number, so frB's NaN wins over frC's — "
                    "the middle rung of the priority ladder, which an "
                    "implementation that checks only the multiplicands misses."),
               claims={"nan_propagation": "b"}),
        FpCase(name="qnan_propagation_c_wins", op="fmadd", single=False,
               operands=(_d(ONE), qc, _d(ONE)),
               why=("Only frC is a NaN, so it propagates by default: the bottom rung of the priority ladder, and the one an implementation that only inspects frA and frB gets wrong by generating a fresh QNaN instead."),
               claims={"nan_propagation": "c"}),
        FpCase(name="snan_beats_qnan_flag", op="fmadd", single=False,
               operands=(qa, sa, _d(ONE)),
               why=("frA is quiet and frC signals: the delivered NaN is frA's "
                    "(propagation order) but VXSNAN is still raised (any "
                    "signaling operand raises it).  Value and flag come from "
                    "different operands — the case that separates the two "
                    "rules."),
               claims={"invalid": "vxsnan", "nan_propagation": "a"}),
        FpCase(name="negate_does_not_touch_nan", op="fnmadd", single=False,
               operands=(qa, _d(ONE), _d(ONE)),
               why=("fnmadd negates the result — except a NaN, whose sign is "
                    "left alone (ch. 10 fnmadd page).  Catches an "
                    "implementation built as 'fmadd then negate'."),
               claims={"nan_propagation": "a"}),
    ]


def _conversion_cases() -> List[FpCase]:
    return [
        FpCase(name="frsp_tie", op="frsp", single=True,
               operands=(_d(ONE + _p2(-24)),),
               why=("A double exactly on the single-precision midpoint: frsp "
                    "must round to even (1.0), and its FPSCR[FR]/[FI] must "
                    "reflect a rounding that happened."),
               claims={"exact_tie": True, "inexact": True,
                       "result_exact_value": ONE}),
        FpCase(name="frsp_overflow", op="frsp", single=True,
               operands=(_d(_p2(200)),),
               why=("A double far above the single range: frsp overflows, and "
                    "the enabled-overflow scale factor is 192 (single), not "
                    "1536 — the one place frsp's 'single' flag is observable "
                    "beyond precision."),
               claims={"overflow": True}),
        FpCase(name="frsp_to_single_subnormal", op="frsp", single=True,
               operands=(_d(_p2(-130)),),
               why=("A normal double that is a subnormal single: the result is "
                    "stored as a (normal) double but rounded at the single "
                    "denormal step, and it is tiny.  Exact here, so UX depends "
                    "on UE alone."),
               claims={"inexact": False, "tiny": True,
                       "result_exact_value": _p2(-130)}),
        FpCase(name="fctiw_tie_even_down", op="fctiw", single=False,
               operands=(_d(Fraction(1, 2)),),
               why=("0.5 converts to 0 under round-to-nearest-EVEN and to 1 "
                    "under round-half-away.  fctiw uses FPSCR[RN]; fctiwz "
                    "forces toward zero, so the same operand distinguishes the "
                    "two instructions."),
               claims={"integer_result": {0: 0, 1: 0, 2: 1, 3: 0}}),
        FpCase(name="fctiw_tie_even_up", op="fctiw", single=False,
               operands=(_d(Fraction(3, 2)),),
               why=("1.5 lies exactly between 1 and 2 and ties to the EVEN integer 2 — the opposite direction from 0.5, which ties down to 0.  The pair is what separates ties-to-even from ties-away-from-zero in the integer conversion path, which is a different code path from fp_round."),
               claims={"integer_result": {0: 2, 1: 1, 2: 2, 3: 1}}),
        FpCase(name="fctiw_negative_tie", op="fctiw", single=False,
               operands=(_d(Fraction(-1, 2)),),
               why=("-0.5 rounds to 0 under nearest-even, and toward-+infinity "
                    "must also give 0 while toward--infinity gives -1: the "
                    "directed modes are asymmetric about zero and the model "
                    "rounds the MAGNITUDE, so the sign has to be consulted."),
               claims={"integer_result": {0: 0, 1: 0, 2: 0, 3: -1}}),
        FpCase(name="fctiw_max_int", op="fctiw", single=False,
               operands=(_d(Fraction(2 ** 31 - 1)),),
               why=("Exactly 2^31-1: the largest integer that converts without VXCVI, and the value an off-by-one range check rejects.  Every rounding mode must agree, because the operand is already an integer."),
               claims={"integer_result": {0: 2 ** 31 - 1, 1: 2 ** 31 - 1,
                                          2: 2 ** 31 - 1, 3: 2 ** 31 - 1}}),
        FpCase(name="fctiw_min_int", op="fctiw", single=False,
               operands=(_d(Fraction(-(2 ** 31))),),
               why=("Exactly -2^31: the most negative integer that converts cleanly.  An implementation using a symmetric range check ( |x| <= 2^31-1 ) rejects it and raises VXCVI where none is due."),
               claims={"integer_result": {0: -(2 ** 31), 1: -(2 ** 31),
                                          2: -(2 ** 31), 3: -(2 ** 31)}}),
        FpCase(name="fctiw_just_above_max", op="fctiw", single=False,
               operands=(_d(Fraction(2 ** 31)),),
               why=("2^31 exactly: one above the range, so VXCVI and the "
                    "clamped 0x7FFFFFFF (the ch.10 page's direction, not "
                    "§5.4.7.2.1's 'most negative integer')."),
               claims={"invalid": "vxcvi"}),
        FpCase(name="fctiw_boundary_tie", op="fctiw", single=False,
               operands=(_d(Fraction(-(2 ** 31)) - Fraction(1, 2)),),
               why=("-2^31 - 0.5 is IN range under nearest (ties to the even "
                    "-2^31) and toward-zero, but OUT of range toward "
                    "-infinity.  One operand whose validity depends on the "
                    "rounding mode — the sharpest fctiw corner there is."),
               claims={"integer_result": {0: -(2 ** 31), 1: -(2 ** 31),
                                          2: -(2 ** 31), 3: None}}),
        FpCase(name="fctiw_nan", op="fctiw", single=False,
               operands=(F64.default_qnan(),),
               why=("A NaN operand makes fctiw invalid (VXCVI) and the 601 clamps LOW, to 0x80000000 — the opposite direction from +infinity, so the pair of cases pins the clamping rule the ch.10 page states and §5.4.7.2.1 contradicts."),
               claims={"invalid": "vxcvi"}),
        FpCase(name="fctiw_positive_infinity", op="fctiw", single=False,
               operands=(F64.infinity(0),),
               why=("+infinity is invalid (VXCVI) and clamps HIGH, to 0x7FFFFFFF — the opposite direction from a NaN, which clamps low.  §5.4.7.2.1 says the target gets the most negative integer in every invalid case; the ch.10 page and Table 3-12 say the clamp follows the operand's direction, and the model follows the specific statement.  This case is where the two readings visibly disagree."),
               claims={"invalid": "vxcvi"}),
        FpCase(name="fctiw_subnormal", op="fctiw", single=False,
               operands=(F64.min_subnormal(),),
               why=("The smallest subnormal converts to 0 with XX set and no "
                    "invalid: inexactness without any exceptional magnitude."),
               claims={"integer_result": {0: 0, 1: 0, 2: 1, 3: 0}}),
    ]


def _compare_cases() -> List[FpCase]:
    return [
        FpCase(name="compare_zeros_ignore_sign", op="fcmpu", single=False,
               operands=(F64.zero(0), F64.zero(1)),
               why=("+0 compares EQUAL to -0 (§3.4.4 ignores the sign of "
                    "zero).  An implementation comparing bit patterns says "
                    "'greater'."),
               claims={"compare": "eq"}),
        FpCase(name="compare_qnan_unordered", op="fcmpu", single=False,
               operands=(F64.default_qnan(), _d(ONE)),
               why=("fcmpu with a QUIET NaN is unordered and raises NOTHING; "
                    "fcmpo on the same operands raises VXVC.  The pair is the "
                    "only thing separating the two instructions."),
               claims={"compare": "un"}),
        FpCase(name="compare_ordered_qnan", op="fcmpo", single=False,
               operands=(F64.default_qnan(), _d(ONE)),
               why=("fcmpo with a QUIET NaN raises VXVC: an ordered comparison involving any NaN is itself the invalid operation (§5.4.7.2), which is the only thing distinguishing fcmpo from fcmpu on this operand pair."),
               claims={"compare": "un", "invalid": "vxvc"}),
        FpCase(name="compare_snan_ordered", op="fcmpo", single=False,
               operands=(F64.snan(), _d(ONE)),
               why=("fcmpo with a SIGNALING NaN raises VXSNAN, and VXVC too "
                    "only when VE=0 — a conditional flag that depends on an "
                    "enable bit, which no other instruction has."),
               claims={"compare": "un", "invalid": "vxsnan"}),
        FpCase(name="compare_subnormals", op="fcmpu", single=False,
               operands=(F64.min_subnormal(), F64.min_subnormal(1)),
               why=("The smallest positive subnormal against its negation: "
                    "greater-than, and the only bit distinguishing them is the "
                    "sign — catches a magnitude-only comparison."),
               claims={"compare": "gt"}),
        FpCase(name="compare_infinities", op="fcmpu", single=False,
               operands=(F64.infinity(1), F64.infinity(0)),
               why=("-infinity compares LESS THAN +infinity: infinities are ordered against each other and against every finite value, so a comparison that treats any non-finite operand as unordered fails here."),
               claims={"compare": "lt"}),
    ]


def hard_cases() -> List[FpCase]:
    """Every directed case, in a stable order."""
    return (_tie_cases() + _double_rounding_cases() + _overflow_cases()
            + _underflow_cases() + _sign_and_zero_cases() + _special_operand_cases()
            + _conversion_cases() + _compare_cases())


HARD_CASES: Tuple[FpCase, ...] = tuple(hard_cases())


# ---------------------------------------------------------------------------
# Exact analysis of a directed case (used by the tests to verify the claims)
# ---------------------------------------------------------------------------

def exact_result(case: FpCase) -> Optional[Fraction]:
    """The infinitely precise result of ``case``, or None if it is not finite.

    Only defined for cases whose operands are all finite; the special-operand
    cases return None and are checked structurally instead.
    """
    fmt = F64
    ops = case.operands
    try:
        vals = [exact_value(o, fmt) for o in ops]
    except ValueError:
        return None
    if case.op in ("fadd",):
        return vals[0] + vals[1]
    if case.op in ("fsub",):
        return vals[0] - vals[1]
    if case.op in ("fmul",):
        return vals[0] * vals[1]
    if case.op in ("fdiv",):
        return None if vals[1] == 0 else vals[0] / vals[1]
    if case.op in ("fmadd",):
        return vals[0] * vals[1] + vals[2]
    if case.op in ("fmsub",):
        return vals[0] * vals[1] - vals[2]
    if case.op in ("fnmadd",):
        return -(vals[0] * vals[1] + vals[2])
    if case.op in ("fnmsub",):
        return -(vals[0] * vals[1] - vals[2])
    if case.op in ("frsp", "fctiw", "fctiwz"):
        return vals[0]
    return None


def analyze(case: FpCase, rn: int = RN_NEAREST) -> Optional[Rounded]:
    """Round ``case``'s exact result into its target format under ``rn``."""
    value = exact_result(case)
    if value is None:
        return None
    return round_exact(value, case.format, rn)


def summary() -> Dict[str, int]:
    """Counts for the coverage report."""
    return {
        "testfloat_f32_qin_p1": len(tf.F32_QIN) * len(tf.F32_P1),
        "testfloat_f32_qin_p2": len(tf.F32_QIN) * len(tf.F32_P2),
        "testfloat_f32_qout_p1": len(tf.F32_QOUT) * len(tf.F32_P1),
        "testfloat_f32_qout_p2": len(tf.F32_QOUT) * len(tf.F32_P2),
        "testfloat_f64_qin_p1": len(tf.F64_QIN) * len(tf.F64_P1),
        "testfloat_f64_qin_p2": len(tf.F64_QIN) * len(tf.F64_P2),
        "testfloat_f64_qout_p1": len(tf.F64_QOUT) * len(tf.F64_P1),
        "testfloat_f64_qout_p2": len(tf.F64_QOUT) * len(tf.F64_P2),
        "hard_cases": len(HARD_CASES),
        "rounding_modes": len(ROUNDING_MODES),
        "enable_settings": len(ENABLE_SETTINGS),
        "fpscr_settings": len(ROUNDING_MODES) * len(ENABLE_SETTINGS),
    }
