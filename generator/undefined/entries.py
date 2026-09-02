"""The per-instruction undefined-outputs map (M3.4; the boundedly-undefined rule in spec/FORMAT.md, §4.2).

Wherever the architecture says a result is undefined, the model necessarily
picks *one* legal answer — usually "leave unchanged", which is the policy
``model/cores/p601/p601_regs.sail`` states outright.  A vector generated
naively from the model would then assert that answer, and a **correct** emulator
that picked a different legal answer would fail it.  The third output category
of the three output categories in spec/RUNNING.md exists for exactly this: the location is written (or may be), and
the runner must neither check its value nor assume it unchanged.

This module is the map from ``(mnemonic, condition context)`` to the flat
element names that must go in a vector's ``undefined`` list.

**Correctness policy.**  An output wrongly marked undefined weakens the suite
silently; an output wrongly marked defined makes vectors fail on correct
emulators.  The second is worse, so where the evidence is thin the entry is
included with ``confidence="review"`` and written up in ``REVIEW.md`` for a
human to confirm.  Nothing here is a silent guess.

Every entry carries:

``citation``         the manual section/table, plus the model file and line the
                     claim was derived from (the model's comments cite
                     MPC601UM throughout — that is the intended derivation path)
``condition``        prose statement of when the output is undefined
``predicate``        the machine-checkable form of ``condition``
``model_behaviour``  what powerpc-sail actually does, so a reviewer can see the
                     gap the marking covers
``confidence``       ``certain`` | ``likely`` | ``review``
``bit_mask``         when only *part* of a register is undefined.  v1 element
                     names have no sub-register granularity below the named
                     CR/XER/FPSCR fields, so the whole element is marked and the
                     mask records what a future finer format could use.

Context keys the predicates may consult (all optional — a missing key makes the
entry apply **conservatively**, and :func:`explain` says so):

===================  =======================================================
``rd`` ``ra`` ``rb`` register numbers from the encoding
``rs`` ``frd`` …     (``frd``/``fra``/``frb``/``frc`` for the FP forms)
``rc`` ``oe`` ``lk`` the option bits
``ra_value`` …       the *values* of the named registers before the step
``mq_value``         MQ before the step (the POWER divide's low dividend half)
``frb_value`` …      64-bit FPR contents before the step
``xer_bc``           XER[BC], the string byte count
``spr``              architectural SPR number, for mfspr/mtspr
``ea``               effective address of a memory access
``exception``        the exception the step took, e.g. ``"alignment"``
``fpscr_ve``         FPSCR[VE] … and the other enable bits, as 0/1
``lscbx_match``      byte offset of lscbx's matched byte, or ``None``
``single``           True for a single-precision FP instruction
===================  =======================================================
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from .elements import mem_element, validate

Context = Dict[str, object]
ElementSpec = Union[Tuple[str, ...], Callable[[Context], Sequence[str]]]

CERTAIN, LIKELY, REVIEW = "certain", "likely", "review"


class MissingContext(KeyError):
    """A predicate needed a context key the caller did not supply."""


def _need(ctx: Context, key: str) -> object:
    """The value of ``key``, or MissingContext if the caller did not supply it.

    An explicit ``None`` is a *supplied* value meaning "this did not happen"
    (``exception=None``, ``lscbx_match=None``); only an absent key is unknown.
    """
    if key not in ctx:
        raise MissingContext(key)
    return ctx[key]


def _int(ctx: Context, key: str) -> int:
    v = _need(ctx, key)
    if v is None:
        raise MissingContext(key)
    return int(v)  # type: ignore[arg-type]


def _flag(ctx: Context, key: str) -> int:
    return 1 if _int(ctx, key) else 0


def _signed32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def _signed64(v: int) -> int:
    v &= (1 << 64) - 1
    return v - (1 << 64) if v & (1 << 63) else v


def _trunc_div(a: int, b: int) -> int:
    """Division truncating toward zero, as the architecture specifies."""
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def forms(base: str, oe: bool = False, rc: bool = False) -> Tuple[str, ...]:
    """All spellings of an instruction: ``divw``, ``divw.``, ``divwo``, ``divwo.``."""
    out = [base]
    if rc:
        out.append(base + ".")
    if oe:
        out.append(base + "o")
        if rc:
            out.append(base + "o.")
    return tuple(out)


# ---------------------------------------------------------------------------
# A minimal FP decoder, so the FP predicates need no cross-package import
# ---------------------------------------------------------------------------

def _fp_biased_exp(bits: int) -> int:
    return (bits >> 52) & 0x7FF


def _fp_is_nan(bits: int) -> bool:
    return _fp_biased_exp(bits) == 0x7FF and (bits & ((1 << 52) - 1)) != 0


def _fp_is_inf(bits: int) -> bool:
    return _fp_biased_exp(bits) == 0x7FF and (bits & ((1 << 52) - 1)) == 0


def _fp_single_representable(bits: int) -> bool:
    """Is this double exactly the widening of some single (§2.5.5)?"""
    exp = _fp_biased_exp(bits)
    frac = bits & ((1 << 52) - 1)
    if exp == 0x7FF:                                  # inf / NaN
        return frac & ((1 << 29) - 1) == 0
    if exp == 0 and frac == 0:                        # zero
        return True
    if frac & ((1 << 29) - 1):                        # needs more than 24 bits
        return False
    if exp == 0:                                      # double subnormal: far
        return False                                  # below the single range
    unbiased = exp - 1023
    if unbiased > 127:                                # overflows single
        return False
    if unbiased >= -126:                              # normal single
        return True
    # Single-subnormal range: representable only if the extra low bits that the
    # denormalisation shifts out are zero.
    shift = -126 - unbiased
    if shift > 23:
        return False
    return ((1 << 52) | frac) & ((1 << (29 + shift)) - 1) == 0


def _fctiw_invalid(bits: int, rn: int = 0) -> bool:
    """Would fctiw raise VXCVI for this operand?  (Conservative on ties.)"""
    if _fp_is_nan(bits) or _fp_is_inf(bits):
        return True
    exp = _fp_biased_exp(bits)
    if exp == 0:
        return False
    unbiased = exp - 1023
    if unbiased < 31:
        return False
    if unbiased > 31:
        return True
    # Magnitude in [2^31, 2^32): in range only for exactly -2^31.
    sign = (bits >> 63) & 1
    frac = bits & ((1 << 52) - 1)
    return not (sign == 1 and frac == 0)


# ---------------------------------------------------------------------------
# The entry type
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class UndefinedEntry:
    """One statement of the form "these outputs are undefined when …"."""

    id: str
    mnemonics: Tuple[str, ...]
    elements: ElementSpec
    condition: str
    citation: str
    model_behaviour: str
    confidence: str
    predicate: Optional[Callable[[Context], bool]] = None
    bit_mask: Optional[int] = None
    note: str = ""
    context_keys: Tuple[str, ...] = field(default=())

    def applies(self, ctx: Context) -> Tuple[bool, bool]:
        """``(applies, was_conservative)``.

        An entry with no predicate always applies.  A predicate that needs a
        context key the caller did not supply cannot be evaluated, so the entry
        applies **conservatively** — marking an output undefined is the safe
        direction (the three output categories in spec/RUNNING.md: a runner simply skips the check).
        """
        if self.predicate is None:
            return True, False
        try:
            return bool(self.predicate(ctx)), False
        except MissingContext:
            return True, True

    def resolve(self, ctx: Context) -> List[str]:
        """The flat element names this entry contributes, validated."""
        if callable(self.elements):
            names = list(self.elements(ctx))
        else:
            names = [_format_template(t, ctx) for t in self.elements]
        return [validate(n) for n in names]


def _format_template(template: str, ctx: Context) -> str:
    """Format ``gpr{rd}``-style templates, raising MissingContext for gaps."""
    class _M(dict):
        def __missing__(self, key: str) -> object:
            raise MissingContext(key)

    return template.format_map(_M(ctx))


# ---------------------------------------------------------------------------
# Entries
# ---------------------------------------------------------------------------

_MULDIV_MQ = (("mulli",)
              + forms("mullw", oe=True, rc=True)
              + forms("mulhw", rc=True)
              + forms("mulhwu", rc=True)
              + forms("divw", oe=True, rc=True)
              + forms("divwu", oe=True, rc=True))


def _divw_undefined(ctx: Context) -> bool:
    a = _int(ctx, "ra_value") & 0xFFFFFFFF
    b = _int(ctx, "rb_value") & 0xFFFFFFFF
    return b == 0 or (a == 0x80000000 and b == 0xFFFFFFFF)


def _divwu_undefined(ctx: Context) -> bool:
    return (_int(ctx, "rb_value") & 0xFFFFFFFF) == 0


def _power_divide_undefined(ctx: Context) -> bool:
    """div/divs: any overflow except the one the manual defines."""
    mnemonic = str(ctx.get("mnemonic", ""))
    divisor = _signed32(_int(ctx, "rb_value"))
    if str(mnemonic).startswith("divs"):
        dividend = _signed32(_int(ctx, "ra_value"))
    else:
        dividend = _signed64((_int(ctx, "ra_value") << 32)
                             | (_int(ctx, "mq_value") & 0xFFFFFFFF))
    if divisor == 0:
        return True
    q = _trunc_div(dividend, divisor)
    if -(1 << 31) <= q <= (1 << 31) - 1:
        return False
    # Overflow.  The single defined overflow is -2^31 / -1.
    return not (dividend == -(1 << 31) and divisor == -1)


def _div_elements(ctx: Context) -> List[str]:
    out = ["gpr{rd}".format(**{"rd": _int(ctx, "rd")}), "mq"]
    if _flag(ctx, "rc"):
        out.append("cr0")
    return out


def _divw_elements(ctx: Context) -> List[str]:
    out = ["gpr%d" % _int(ctx, "rd")]
    if _flag(ctx, "rc"):
        out.append("cr0")
    return out


def _lscbx_registers(ctx: Context) -> List[str]:
    """Registers lscbx leaves undefined: the partial last one, and any after a match."""
    rd = _int(ctx, "rd")
    bc = _int(ctx, "xer_bc")
    if bc == 0:
        # No transfer at all; only CR0 is at stake (a separate entry).
        return []
    nregs = (bc + 3) // 4
    match = ctx.get("lscbx_match", "unknown")
    out: List[str] = []
    if bc % 4:
        out.append("gpr%d" % ((rd + nregs - 1) % 32))
    if match == "unknown":
        # Conservative: without the match offset, every register from the first
        # that could hold the matched byte onward is unknown.
        for i in range(nregs):
            name = "gpr%d" % ((rd + i) % 32)
            if name not in out:
                out.append(name)
    elif match is not None:
        first_after = int(match) // 4 + 1        # register index after the match
        for i in range(first_after, nregs):
            name = "gpr%d" % ((rd + i) % 32)
            if name not in out:
                out.append(name)
    return out


def _clcs_defined_query(ctx: Context) -> bool:
    """clcs rA encodings the ch.10 page defines: the four cache-size queries."""
    return (_int(ctx, "ra") >> 2) != 0b011


def _fctiw_fprf_undefined(ctx: Context) -> bool:
    """FPRF is undefined except for a trap-ENABLED invalid operation."""
    b = _int(ctx, "frb_value")
    invalid = _fctiw_invalid(b)
    return not (invalid and _flag(ctx, "fpscr_ve"))


def _stfs_below_single(ctx: Context) -> bool:
    v = _int(ctx, "frs_value")
    if (v & ((1 << 63) - 1)) == 0:                # zero stores exactly
        return False
    return _fp_biased_exp(v) < 874


def _stfs_elements(ctx: Context) -> List[str]:
    return [mem_element(_int(ctx, "ea") & 0xFFFFFFFF, 4)]


def _single_operands_not_representable(ctx: Context) -> bool:
    vals = [ctx.get(k) for k in ("fra_value", "frb_value", "frc_value")]
    present = [int(v) for v in vals if v is not None]
    if not present:
        raise MissingContext("fra_value/frb_value/frc_value")
    return any(not _fp_single_representable(v) for v in present)


def _single_result_elements(ctx: Context) -> List[str]:
    return ["fpr%d" % _int(ctx, "frd"), "fpscr.fprf", "fpscr.fr", "fpscr.fi",
            "fpscr.xx"]


def _misaligned_not_crossing(ctx: Context) -> bool:
    # 601 only: on every later core a misaligned lwarx/stwcx. takes the
    # alignment exception outright (§4.5.6 in each manual) -- a DEFINED
    # outcome the vector must assert, not an undefined one to mark.
    if str(ctx.get("core", "p601")) != "p601":
        return False
    ea = _int(ctx, "ea") & 0xFFFFFFFF
    if ea % 4 == 0:
        return False
    # A misaligned EA is undefined unless a 601 boundary rule turns it into
    # the (defined) alignment exception: a 256 MB crossing always faults
    # (§5.4.6.1.1, translation on or off -- the 4 GB wrap crosses one too),
    # and a 4 KB crossing faults under page translation (§5.4.6.1.4). The
    # old form of this predicate tested only the 4 KB crossing, with no look
    # at MSR[DT]: with translation OFF -- every core vector -- there are no
    # pages, so a page-crossing misaligned EA that crossed no segment was
    # wrongly left asserting cr0. The externally reported stwcx. at
    # 0xFFFFFFFE escaped exactly that way (it now faults; the window rules
    # keep such EAs out of vectors regardless).
    if (ea // 0x1000_0000) != ((ea + 3) // 0x1000_0000):
        return False
    if _int(ctx, "msr_dt") and (ea // 0x1000) != ((ea + 3) // 0x1000):
        return False
    return True


ENTRIES: Tuple[UndefinedEntry, ...] = (

    # -- MQ ----------------------------------------------------------------
    UndefinedEntry(
        id="mq_left_undefined_by_muldiv",
        mnemonics=_MULDIV_MQ,
        elements=("mq",),
        condition="always (every execution of these six instructions)",
        citation=("MPC601UM Tables 2-6/2-7 and §2.2.5.1; "
                  "model/cores/p601/p601_regs.sail:12-18 "
                  '("left UNDEFINED by mulli/mullw/mulhw/mulhwu/divw/divwu"), '
                  "model/ppc_insts_int.sail:256-263"),
        model_behaviour=("The model leaves MQ unchanged — its stated UNDEF "
                         "policy.  A vector that asserted 'MQ unchanged' would "
                         "fail a correct emulator that clobbers MQ, which real "
                         "601 silicon is free to do."),
        confidence=CERTAIN,
        note=("This is the flagship case for the whole map: the model's chosen "
              "answer is the one a naive generator would assert."),
    ),

    # -- PowerPC divides ---------------------------------------------------
    UndefinedEntry(
        id="divw_undefined_quotient",
        mnemonics=forms("divw", oe=True, rc=True),
        elements=_divw_elements,
        condition=("divisor == 0, or dividend == 0x80000000 and divisor == -1 "
                   "(quotient not representable)"),
        citation=("MPC601UM ch. 10 divw page; model/ppc_insts_int.sail:321-346 "
                  '("0x8000_0000 / -1 and <anything> / 0 leave rD undefined, '
                  'and with Rc=1 the CR0 LT/GT/EQ bits too")'),
        model_behaviour=("rD keeps its previous value and CR0 is computed from "
                         "that stale value.  XER[OV]/XER[SO] are NOT undefined: "
                         "with OE=1 the architecture requires OV=1 here, and the "
                         "vector must assert it."),
        confidence=CERTAIN,
        predicate=_divw_undefined,
        note=("CR0 is marked whole because v1 element names have no "
              "sub-field granularity: the manual leaves LT/GT/EQ undefined but "
              "keeps SO defined as a copy of XER[SO].  Marking the field costs "
              "the SO check on these few vectors and is the safe direction."),
        context_keys=("ra_value", "rb_value", "rd", "rc"),
    ),
    UndefinedEntry(
        id="divwu_undefined_quotient",
        mnemonics=forms("divwu", oe=True, rc=True),
        elements=_divw_elements,
        condition="divisor == 0",
        citation=("MPC601UM ch. 10 divwu page; model/ppc_insts_int.sail:348-361"),
        model_behaviour="rD unchanged; CR0 computed from the stale rD.",
        confidence=CERTAIN,
        predicate=_divwu_undefined,
        context_keys=("rb_value", "rd", "rc"),
    ),

    # -- POWER divides (601-only) ------------------------------------------
    UndefinedEntry(
        id="power_divide_undefined_on_overflow",
        mnemonics=forms("div", oe=True, rc=True) + forms("divs", oe=True, rc=True),
        elements=_div_elements,
        condition=("the quotient cannot be represented in 32 bits (including a "
                   "zero divisor), EXCEPT the defined -2^31 / -1 case"),
        citation=("MPC601UM ch. 10 div/divs pages; "
                  "model/cores/p601/p601_insts_power.sail:150-181 "
                  '("for every other overflow rD, MQ and CR0 are undefined")'),
        model_behaviour=("rD and MQ keep their previous values; CR0 with Rc=1 "
                         "is computed from the stale MQ.  XER[OV]/[SO] with "
                         "OE=1 are defined and must be asserted."),
        confidence=CERTAIN,
        predicate=_power_divide_undefined,
        note=("div's dividend is the 64-bit (rA||MQ), so the predicate needs "
              "mq_value as well; divs uses rA alone."),
        context_keys=("ra_value", "mq_value", "rb_value", "rd", "rc", "mnemonic"),
    ),

    # -- Branch / CR moves --------------------------------------------------
    UndefinedEntry(
        id="mcrf_lk_set_leaves_lr_undefined",
        mnemonics=("mcrf",),
        elements=("lr",),
        condition="instruction bit 31 (LK) is set — an invalid form",
        citation=("MPC601UM ch. 10 mcrf page; "
                  "model/ppc_insts_branch.sail:210-215 "
                  '("the 601 executes the instruction and leaves LR in an '
                  'undefined state")'),
        model_behaviour="LK is decoded and ignored; LR keeps its previous value.",
        confidence=CERTAIN,
        predicate=lambda ctx: _flag(ctx, "lk") == 1,
        note=("Only reachable from the model-choice family, since LK=1 is an "
              "invalid form; listed so that family's vectors mark it."),
        context_keys=("lk",),
    ),

    # -- lscbx (601-only) ---------------------------------------------------
    UndefinedEntry(
        id="lscbx_partial_and_post_match_registers",
        mnemonics=("lscbx", "lscbx."),
        elements=_lscbx_registers,
        condition=("the last register is partly filled (XER[BC] not a multiple "
                   "of 4), and every register after the one holding the matched "
                   "byte"),
        citation=("MPC601UM §3.5.6; "
                  "model/cores/p601/p601_insts_power.sail:576-581 "
                  '("the bytes of a partly filled last register, and every '
                  'register after the one holding the matched byte, are '
                  'undefined")'),
        model_behaviour=("The partly filled register is zero-filled (as for "
                         "lswx) and the registers after the match are left "
                         "alone."),
        confidence=CERTAIN,
        predicate=lambda ctx: _int(ctx, "xer_bc") != 0,
        note=("Without ``lscbx_match`` in the context, every register in the "
              "transfer is marked — conservative but weak, so the generator "
              "should supply the match offset from the harness's footprint."),
        context_keys=("rd", "xer_bc", "lscbx_match"),
    ),
    UndefinedEntry(
        id="lscbx_zero_count_cr0",
        mnemonics=("lscbx.",),
        elements=("cr0",),
        condition="XER[BC] == 0 with Rc=1",
        citation=("MPC601UM §3.5.6, §5.4.3; "
                  "model/cores/p601/p601_insts_power.sail:576-581 "
                  '("CR0 is undefined with Rc=1")'),
        model_behaviour="CR0 left unchanged (the UNDEF policy).",
        confidence=CERTAIN,
        predicate=lambda ctx: _int(ctx, "xer_bc") == 0,
        context_keys=("xer_bc",),
    ),

    # -- clcs (601-only) ----------------------------------------------------
    UndefinedEntry(
        id="clcs_undefined_for_other_queries",
        mnemonics=("clcs", "clcs."),
        elements=("gpr{rd}",),
        condition="the rA selector is not one of the four defined cache queries",
        citation=("MPC601UM ch. 10 clcs page, §4.8.1; "
                  "model/cores/p601/p601_insts_power.sail:637-651 "
                  '("every other rA encoding returns undefined values")'),
        model_behaviour="rD left unchanged for undefined selectors.",
        confidence=CERTAIN,
        predicate=_clcs_defined_query,
        note="rA is an immediate selector here, not a register number.",
        context_keys=("ra", "rd"),
    ),
    UndefinedEntry(
        id="clcs_cr0_always_undefined",
        mnemonics=("clcs.",),
        elements=("cr0",),
        condition="always, with Rc=1 (for every rA encoding)",
        citation=("MPC601UM ch. 10 clcs page; "
                  "model/cores/p601/p601_insts_power.sail:637-641 "
                  '("with Rc=1 CR0 is undefined for every encoding")'),
        model_behaviour="Rc is decoded and ignored; CR0 unchanged.",
        confidence=CERTAIN,
    ),

    # -- Floating point -----------------------------------------------------
    UndefinedEntry(
        id="fctiw_fprf_undefined",
        mnemonics=forms("fctiw", rc=True) + forms("fctiwz", rc=True),
        elements=("fpscr.fprf",),
        condition=("always, except when the conversion is invalid AND "
                   "FPSCR[VE]=1 (a trap-enabled invalid operation)"),
        citation=("MPC601UM §3.4.3, Table 3-12; "
                  "model/ppc_insts_fp.sail:710-716 "
                  '("except for trap-enabled invalid operation exceptions, '
                  'FPSCR[FPRF] is undefined")'),
        model_behaviour="FPSCR[FPRF] left unchanged.",
        confidence=CERTAIN,
        predicate=_fctiw_fprf_undefined,
        note=("FPSCR[FR]/[FI] are NOT undefined — the model sets them per the "
              "manual, and Table 3-12 defines them for this instruction."),
        context_keys=("frb_value", "fpscr_ve"),
    ),
    UndefinedEntry(
        id="single_precision_operand_not_representable",
        mnemonics=(forms("fadds", rc=True) + forms("fsubs", rc=True)
                   + forms("fmuls", rc=True) + forms("fdivs", rc=True)
                   + forms("fmadds", rc=True) + forms("fmsubs", rc=True)
                   + forms("fnmadds", rc=True) + forms("fnmsubs", rc=True)),
        elements=_single_result_elements,
        condition="any operand is not representable in single format",
        citation=("MPC601UM §2.5.5; model/ppc_insts_fp.sail:546-551 "
                  '("a single-precision instruction whose operands are not '
                  'representable as singles has an undefined result")'),
        model_behaviour=("The operation is carried out on the double operands "
                         "and rounded to single — deterministic, but only one "
                         "of the legal answers."),
        confidence=CERTAIN,
        predicate=_single_operands_not_representable,
        note=("The generator should normally *exclude* these operands from the "
              "core tiers (values.fp.is_single_representable filters them) and "
              "route any it keeps to model-choice/.  The entry exists so that "
              "a vector which slips through is marked rather than wrong."),
        context_keys=("fra_value", "frb_value", "frc_value", "frd"),
    ),
    UndefinedEntry(
        id="stfs_operand_below_single_range",
        mnemonics=("stfs", "stfsu", "stfsx", "stfsux"),
        elements=_stfs_elements,
        condition=("the stored double's biased exponent is below 874, i.e. the "
                   "value is too small to be any single, including a subnormal"),
        citation=("MPC601UM §2.5.5; model/ppc_insts_fp.sail:192-211 "
                  '("below 874 the operand cannot be represented as a single '
                  'at all, and the manual defines no result")'),
        model_behaviour=("The shift continues past the bottom of the format and "
                         "a correctly signed zero is stored."),
        confidence=LIKELY,
        predicate=_stfs_below_single,
        note=("Marked LIKELY rather than CERTAIN: §2.5.5 declines to define the "
              "stored value, but the ch. 10 stfs page can be read as requiring "
              "the shift the model performs.  See REVIEW.md."),
        context_keys=("frs_value", "ea"),
    ),

    # -- SPRs with undefined bits (the undefined-SPR-bit divergence in spec/FORMAT.md) ---------------------------
    UndefinedEntry(
        id="mtspr_sdr1_reserved_bits",
        mnemonics=("mtspr",),
        elements=("sdr1",),
        condition="SPR 25 (SDR1): manual bits 16-22 are reserved",
        citation=("MPC601UM Table 2-14, Table 6-18; "
                  "model/ppc_sprs.sail:69-76 "
                  '("TODO: the reserved bits (manual 16-22, Table 6-18) must '
                  'read as zero on the 601 ... Mk_Sdr1 keeps all bits")'),
        model_behaviour=("The model stores and reads back every bit, where the "
                         "601 reads the reserved ones as zero — a live "
                         "divergence, so no vector may hinge on them."),
        confidence=CERTAIN,
        predicate=lambda ctx: _int(ctx, "spr") == 25,
        bit_mask=0x0000FE00,          # sail bits 15..9 = manual 16..22
        context_keys=("spr",),
    ),
    UndefinedEntry(
        id="mfspr_sdr1_reserved_bits",
        mnemonics=("mfspr",),
        elements=("gpr{rd}",),
        condition="SPR 25 (SDR1) read back: the reserved bits reach rD",
        citation="MPC601UM Table 2-14, Table 6-18; model/ppc_sprs.sail:69-76",
        model_behaviour="rD receives whatever was written, reserved bits included.",
        confidence=CERTAIN,
        predicate=lambda ctx: _int(ctx, "spr") == 25,
        bit_mask=0x0000FE00,
        context_keys=("spr", "rd"),
    ),
    UndefinedEntry(
        id="mtspr_hid0_undefined_bits",
        mnemonics=("mtspr",),
        elements=("hid0",),
        condition="SPR 1008 (HID0): the bits Table 2-14 calls undefined read as zero",
        citation=("MPC601UM Table 2-14, Table 2-22; "
                  "model/cores/p601/p601_sprs.sail:62-64 "
                  '("HID0/HID15 read zeros in undefined bits ... TODO: masks")'),
        model_behaviour=("The model reads back every written bit; the 601 reads "
                         "zero in the undefined positions."),
        confidence=REVIEW,
        predicate=lambda ctx: _int(ctx, "spr") == 1008,
        note=("The exact bit list of Table 2-22 was not available when this map "
              "was written, so the WHOLE register is marked rather than a mask. "
              "That is deliberately conservative — see REVIEW.md item 1."),
        context_keys=("spr",),
    ),
    UndefinedEntry(
        id="mfspr_hid0_undefined_bits",
        mnemonics=("mfspr",),
        elements=("gpr{rd}",),
        condition="SPR 1008 (HID0) read back",
        citation="MPC601UM Table 2-14, Table 2-22; model/cores/p601/p601_sprs.sail:62-64",
        model_behaviour="rD receives the model's unmasked HID0.",
        confidence=REVIEW,
        predicate=lambda ctx: _int(ctx, "spr") == 1008,
        note="See REVIEW.md item 1.",
        context_keys=("spr", "rd"),
    ),
    UndefinedEntry(
        id="mtspr_pir_undefined_bits",
        mnemonics=("mtspr",),
        elements=("pir",),
        condition="SPR 1023 (PIR/HID15): only the 4-bit processor-ID field exists",
        citation=("MPC601UM §2.3.3.13.5, Table 2-14; "
                  "model/cores/p601/p601_sprs.sail:82-83 "
                  '("TODO: only the 4-bit PID field exists; other bits read '
                  'zero")'),
        model_behaviour="The model stores and reads back all 32 bits.",
        confidence=LIKELY,
        predicate=lambda ctx: _int(ctx, "spr") == 1023,
        bit_mask=0xFFFFFFF0,
        note=("The PID field is assumed to be manual bits 28-31 (sail 3..0). "
              "If it sits elsewhere the mask is wrong, but the whole-element "
              "marking emitted by v1 is right either way — see REVIEW.md item 2."),
        context_keys=("spr",),
    ),
    UndefinedEntry(
        id="mfspr_pir_undefined_bits",
        mnemonics=("mfspr",),
        elements=("gpr{rd}",),
        condition="SPR 1023 (PIR/HID15) read back",
        citation="MPC601UM §2.3.3.13.5, Table 2-14; model/cores/p601/p601_sprs.sail:82-83",
        model_behaviour="rD receives the model's unmasked PIR.",
        confidence=LIKELY,
        predicate=lambda ctx: _int(ctx, "spr") == 1023,
        bit_mask=0xFFFFFFF0,
        note="See REVIEW.md item 2.",
        context_keys=("spr", "rd"),
    ),

    # -- Exceptions ---------------------------------------------------------
    UndefinedEntry(
        id="dcbz_alignment_dsisr_bits",
        mnemonics=("dcbz",),
        elements=("dsisr",),
        condition="the instruction takes an alignment exception (W or I set)",
        citation=("MPC601UM Table 5-13, §5.4.6; "
                  "model/ppc_exceptions.sail:177-180 "
                  '("UNDEF: DSISR[22:26] is undefined for dcbz (Table 5-13); '
                  'the generic image is used there too")'),
        model_behaviour="The generic register-field image is written into DSISR.",
        confidence=CERTAIN,
        predicate=lambda ctx: _need(ctx, "exception") == "alignment",
        bit_mask=0x000003E0,          # sail bits 9..5 = manual 22..26
        note=("Marking the whole DSISR loses the check on the defined bits "
              "15-21.  A generator that would rather keep that check should "
              "simply not emit dcbz alignment vectors; see REVIEW.md item 3."),
        context_keys=("exception",),
    ),

    # -- lwarx / stwcx. -----------------------------------------------------
    UndefinedEntry(
        id="lwarx_stwcx_misaligned_not_crossing",
        mnemonics=("lwarx", "stwcx."),
        elements=lambda ctx: (
            ["gpr%d" % _int(ctx, "rd"), "reservation"]
            if str(ctx.get("mnemonic", "")) == "lwarx"
            else [mem_element(_int(ctx, "ea") & 0xFFFFFFFF, 4), "cr0", "reservation"]),
        condition=("601 only: the effective address is not a multiple of 4 and "
                   "no boundary rule fires -- no 256 MB crossing, and no 4 KB "
                   "crossing with MSR[DT] set (either would be a defined "
                   "alignment exception instead)"),
        citation=("MPC601UM §3.5.7; model/ppc_insts_cache.sail:55-65 "
                  '("a misaligned EA raises the alignment exception only if '
                  'the load crosses a page boundary, and is otherwise '
                  'boundedly undefined")'),
        model_behaviour="The access is performed as written.",
        confidence=REVIEW,
        predicate=_misaligned_not_crossing,
        note=("'Boundedly undefined' covers the whole instruction, not one "
              "output, so the marking is a judgement about which outputs are "
              "observable.  The generator should prefer to exclude these "
              "encodings; see REVIEW.md item 4."),
        context_keys=("ea", "rd", "mnemonic", "core", "msr_dt"),
    ),
)


#: Outputs the *architecture* leaves undefined but the **601 defines**, and
#: which are therefore NOT marked.  Recorded explicitly so a reviewer can see
#: the judgement rather than infer it from an absence — each of these is a
#: place where marking would have been the lazy-safe choice and would have
#: silently weakened the suite.
DEFINED_BY_601: Tuple[Dict[str, str], ...] = (
    {
        "id": "mffs_high_half",
        "mnemonics": "mffs, mffs.",
        "element": "fpr<frD> (high 32 bits)",
        "architecture": "undefined (Table 3-15)",
        "p601": "reads as 0xFFFFFFFF",
        "citation": "MPC601UM Table 3-15; model/ppc_insts_fp.sail:831-846",
        "why_not_marked": ("The vectors target the 601, whose manual states the "
                           "value.  Marking it would give up the only check "
                           "mffs has beyond the FPSCR copy."),
    },
    {
        "id": "fctiw_high_half",
        "mnemonics": "fctiw, fctiwz (and their Rc forms)",
        "element": "fpr<frD> (high 32 bits)",
        "architecture": "undefined",
        "p601": "filled with 0xFFF80000, making the register read as a QNaN",
        "citation": "MPC601UM §3.4.3; model/ppc_insts_fp.sail:710-741",
        "why_not_marked": ("601-defined.  Note the element name has no "
                           "half-register granularity, so marking it would "
                           "discard the converted integer too."),
    },
    {
        "id": "sc_srr1_low_half",
        "mnemonics": "sc",
        "element": "srr1 (bits 0-15)",
        "architecture": "undefined",
        "p601": "receives bits 16-31 of the sc instruction word",
        "citation": "MPC601UM ch. 10 SC page; model/ppc_insts_system.sail:319-333",
        "why_not_marked": "601-defined, and the vector's opcode fixes the value.",
    },
    {
        "id": "load_store_update_invalid_forms",
        "mnemonics": "lbzu/lhzu/lhau/lwzu and their indexed forms; stbu/sthu/stwu",
        "element": "gpr<rA>",
        "architecture": "invalid form when rA = 0 or rA = rD",
        "p601": ("loads suppress the update; stores execute as written and DO "
                 "update r0"),
        "citation": "MPC601UM ch. 10 lbzu/lwzux/stwu pages; "
                    "model/ppc_insts_loadstore.sail:197-236",
        "why_not_marked": "The 601 defines both asymmetric behaviours explicitly.",
    },
    {
        "id": "lmw_lswi_base_in_range",
        "mnemonics": "lmw, lswi, lswx, lscbx",
        "element": "gpr<rA>",
        "architecture": "invalid form",
        "p601": "the base register is skipped and survives the transfer",
        "citation": "MPC601UM §3.5.6, ch. 10 lmw page; "
                    "model/ppc_insts_loadstore.sail:571-624",
        "why_not_marked": "601-defined (POWER-style inhibit).",
    },
    {
        "id": "bcctr_bo2_clear",
        "mnemonics": "bcctr, bcctrl",
        "element": "ctr, nia",
        "architecture": "invalid form",
        "p601": ("CTR is decremented and the test sees the decremented value, "
                 "but the branch target comes from the NON-decremented CTR"),
        "citation": "MPC601UM ch. 10 bcctrx page; model/ppc_insts_branch.sail:105-110",
        "why_not_marked": "601-defined.",
    },
    {
        "id": "cmp_l_bit",
        "mnemonics": "cmp, cmpl, cmpi, cmpli",
        "element": "cr<crfD>",
        "architecture": "L=1 selects 64-bit operands, which do not exist",
        "p601": '"the state of the L operand does not affect the operation"',
        "citation": "MPC601UM ch. 10 cmp page; model/ppc_insts_int.sail:373-376",
        "why_not_marked": "601-defined: L is decoded and ignored.",
    },
    {
        "id": "fp_enabled_exception_suppression",
        "mnemonics": "every FP arithmetic instruction",
        "element": "fpr<frD>, fpscr.fprf",
        "architecture": "defined: the write is SUPPRESSED",
        "p601": ("an enabled invalid operation or zero divide leaves frD and "
                 "FPRF unchanged"),
        "citation": "MPC601UM §5.4.7; model/ppc_insts_fp.sail:435-470",
        "why_not_marked": ("Not undefined at all — 'unchanged' is the "
                           "architected result, so it belongs in the vector's "
                           "untouched category (the three output categories in spec/RUNNING.md category 2), not the "
                           "undefined list."),
    },
)


# ---------------------------------------------------------------------------
# Query API
# ---------------------------------------------------------------------------

_BY_MNEMONIC: Dict[str, List[UndefinedEntry]] = {}
for _e in ENTRIES:
    for _m in _e.mnemonics:
        _BY_MNEMONIC.setdefault(_m, []).append(_e)


@dataclass(frozen=True)
class Applied:
    """One entry that applied, with how it was decided."""

    entry: UndefinedEntry
    elements: Tuple[str, ...]
    conservative: bool          # the predicate could not be evaluated


def entries_for(mnemonic: str) -> List[UndefinedEntry]:
    """Every entry that mentions ``mnemonic``, whatever the condition."""
    return list(_BY_MNEMONIC.get(mnemonic, ()))


def undefined_outputs(mnemonic: str, condition_context: Optional[Context] = None
                      ) -> List[str]:
    """The flat element names that must go in this vector's ``undefined`` list.

    ``condition_context`` is the mapping documented at the top of this module.
    A condition that cannot be evaluated from the context given is resolved
    **conservatively** (the output is marked); use :func:`explain` to see which
    entries fired and whether any of them did so conservatively.
    """
    return [a for a in _dedup(sum((list(x.elements) for x in
                                   explain(mnemonic, condition_context)), []))]


def explain(mnemonic: str, condition_context: Optional[Context] = None
            ) -> List[Applied]:
    """Like :func:`undefined_outputs`, but keeps the reasoning.

    Returns one :class:`Applied` per entry that fired, so a generator can log
    the citation next to the vector, and so a conservative (unevaluable)
    condition can be surfaced rather than hidden.
    """
    ctx: Context = dict(condition_context or {})
    ctx.setdefault("mnemonic", mnemonic)
    out: List[Applied] = []
    for entry in entries_for(mnemonic):
        applies, conservative = entry.applies(ctx)
        if not applies:
            continue
        try:
            elements = tuple(entry.resolve(ctx))
        except MissingContext as exc:
            # A missing *register number* is a generator bug, not a data-
            # dependent condition: the encoding always knows it.  Fail loudly
            # rather than emit an incomplete undefined list.
            raise MissingContext(
                "%s: entry %r applies to %r but needs context key %s to name "
                "its outputs" % (mnemonic, entry.id, mnemonic, exc)) from None
        out.append(Applied(entry=entry, elements=elements,
                           conservative=conservative))
    return out


def undefined_bit_masks(mnemonic: str, condition_context: Optional[Context] = None
                        ) -> Dict[str, Optional[int]]:
    """``{element: undefined-bit mask or None}`` for the entries that fired.

    ``None`` means the whole element is undefined.  v1 vectors emit whole
    element names either way; the masks are here so a future format with
    sub-register granularity, and any human reviewing a marking, can see
    exactly how much of the register is really at stake.
    """
    out: Dict[str, Optional[int]] = {}
    for applied in explain(mnemonic, condition_context):
        for name in applied.elements:
            mask = applied.entry.bit_mask
            if name in out and out[name] is None:
                continue
            if name in out and mask is not None:
                out[name] = out[name] | mask       # type: ignore[operator]
            else:
                out[name] = mask
    return out


def _dedup(names: Iterable[str]) -> List[str]:
    seen: Dict[str, None] = {}
    for n in names:
        seen.setdefault(n, None)
    return list(seen)


def mnemonics() -> List[str]:
    """Every mnemonic the map has an entry for."""
    return sorted(_BY_MNEMONIC)


def summary() -> Dict[str, int]:
    """Counts for the generator's report."""
    by_conf: Dict[str, int] = {}
    for e in ENTRIES:
        by_conf[e.confidence] = by_conf.get(e.confidence, 0) + 1
    out = {"entries": len(ENTRIES), "mnemonics": len(_BY_MNEMONIC),
           "defined_by_601": len(DEFINED_BY_601)}
    out.update({"confidence_" + k: v for k, v in sorted(by_conf.items())})
    return out
