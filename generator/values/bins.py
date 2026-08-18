"""Functional coverage bins — the cross-products branch coverage cannot see.

The boundary-value rationale, last bullet: *"Functional coverage bins defined by hand for
cross-products the model doesn't branch on ... the generator reports bin fill,
and unfilled bins are treated like uncovered branches."*

A bin is a **combination of axis values** that a vector may or may not exercise.
The point of defining them by hand is that the model contains no branch whose
coverage would tell you whether the combination was exercised: ``XER[CA]`` and
``XER[OV]`` are computed by bit arithmetic in one straight-line function, so
"carry set while overflow clear, with SO already sticky" is invisible to
``sailcov`` — yet it is exactly the combination an emulator that derives one
flag from the other gets wrong.

Usage from the generator::

    reg = default_registry()
    ...
    for bin_id in reg.match(group="int_flags", ca_out=1, ov=0, so_in=1, ca_in=0):
        reg.mark_filled(bin_id, vector_id)
    ...
    print(reg.report())
    for b in reg.unfilled():
        print("UNFILLED", b.id, b.why)

The registry is deliberately dumb: it does not know how to classify a vector.
Classification belongs to the generator, which has the model's answer in hand;
the registry only records what was hit and reports what was not.
"""

from dataclasses import dataclass, field
from itertools import product
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Axis vocabularies
# ---------------------------------------------------------------------------

#: FPSCR[RN] encodings (docs/DECISIONS.md §3.3).
ROUNDING_MODES = ("nearest", "zero", "up", "down")

#: The class of value an FP instruction delivers.  ``max_finite`` and
#: ``scaled`` are not IEEE classes but 601 delivery *outcomes*: a disabled
#: overflow clamps to the largest finite in two of the four rounding modes, and
#: an enabled overflow/underflow delivers the result with its exponent scaled
#: by 1536/192 (§5.4.7.4.1, §5.4.7.5.1).  Those two outcomes are where the
#: model's most intricate code lives, so they are their own bins.
FP_RESULT_CLASSES = ("zero", "subnormal", "normal", "infinity", "qnan",
                     "max_finite", "scaled")

#: Which exception the instruction actually raised (not merely which is
#: enabled).  ``none`` is a first-class value: "no exception with everything
#: enabled" is a distinct and easily-broken case.
FP_EXCEPTIONS = ("none", "vx", "ox", "ux", "zx", "xx")

#: Enable-bit settings, matching :data:`values.fp.ENABLE_SETTINGS`.
FP_ENABLES = ("all_disabled", "ve", "oe", "ue", "ze", "xe", "all_enabled")

ACCESS_WIDTHS = (1, 2, 4, 8)
ALIGNMENTS = ("aligned", "misaligned_in_page", "crosses_page")
ENDIAN_MODES = ("big", "little")       # HID0[LM]; the 601 has no MSR[LE]
MEM_DIRECTIONS = ("load", "store")


@dataclass(frozen=True)
class Bin:
    """One functional coverage bin."""

    id: str
    group: str
    axes: Tuple[Tuple[str, object], ...]
    why: str

    def as_dict(self) -> Dict[str, object]:
        return dict(self.axes)

    def matches(self, **axes: object) -> bool:
        d = self.as_dict()
        return all(k in d and d[k] == v for k, v in axes.items())


@dataclass
class BinGroup:
    """A named cross-product of axes, with the rationale for the whole group."""

    name: str
    why: str
    axes: Dict[str, Sequence[object]]
    exclude: Optional[object] = None      # callable(dict) -> bool: drop this cell

    def bins(self) -> List[Bin]:
        keys = list(self.axes)
        out: List[Bin] = []
        for combo in product(*(self.axes[k] for k in keys)):
            cell = dict(zip(keys, combo))
            if self.exclude is not None and self.exclude(cell):
                continue
            ident = "%s/%s" % (self.name,
                               ",".join("%s=%s" % (k, cell[k]) for k in keys))
            out.append(Bin(id=ident, group=self.name,
                           axes=tuple((k, cell[k]) for k in keys), why=self.why))
        return out


# ---------------------------------------------------------------------------
# The groups
# ---------------------------------------------------------------------------

def _fp_exclude(cell: Dict[str, object]) -> bool:
    """Drop FP cells that cannot occur.

    * ``scaled`` results only exist when overflow or underflow is *enabled*
      (§5.4.7.4.1/§5.4.7.5.1), so they cannot pair with a disabled setting or
      with an unrelated exception.
    * ``max_finite`` is the *disabled*-overflow clamp, so it cannot pair with
      OE enabled, and it only arises from an overflow.
    * A QNaN result comes from an invalid operation (or a NaN operand, which
      raises nothing) — never from OX/UX/ZX.
    """
    cls, exc, en = cell["result_class"], cell["exception"], cell["enables"]
    if cls == "scaled":
        if exc not in ("ox", "ux"):
            return True
        if en not in ("oe", "ue", "all_enabled"):
            return True
    if cls == "max_finite":
        if exc != "ox":
            return True
        if en in ("oe", "all_enabled"):
            return True
    if cls == "qnan" and exc in ("ox", "ux", "zx"):
        return True
    if cls == "infinity" and exc in ("ux",):
        return True
    if cls == "subnormal" and exc in ("ox", "zx"):
        return True
    return False


FP_ROUND_CLASS_ENABLE = BinGroup(
    name="fp_round_class_enable",
    why=("Rounding mode x delivered result class x enabled exceptions.  The "
         "model branches on the rounding mode inside fp_round and on the "
         "enable bits inside fp_deliver, but never on their COMBINATION — so "
         "branch coverage is satisfied by one vector per arm while the "
         "interesting behaviour (a disabled overflow clamping to the largest "
         "finite in two modes and to infinity in the other two; an enabled "
         "underflow rounding with an unbounded exponent range) lives in the "
         "cross product."),
    axes={
        "rn": ROUNDING_MODES,
        "result_class": FP_RESULT_CLASSES,
        "exception": FP_EXCEPTIONS,
        "enables": FP_ENABLES,
    },
    exclude=_fp_exclude,
)

FP_PRECISION_PATH = BinGroup(
    name="fp_precision_path",
    why=("Single vs double precision x operation x result class.  One kernel "
         "serves both precisions in ppc_softfloat.sail, parameterised by a "
         "`single` flag that is a data value and not a branch target in most "
         "of the code — so a suite can cover every line with double-precision "
         "vectors alone and never round to 24 bits at all."),
    axes={
        "single": (False, True),
        "op": ("fadd", "fsub", "fmul", "fdiv", "fmadd", "fmsub", "fnmadd", "fnmsub"),
        "result_class": ("zero", "subnormal", "normal", "infinity", "qnan"),
    },
)

FP_NAN_PROPAGATION = BinGroup(
    name="fp_nan_propagation",
    why=("Which operand's NaN wins x whether any operand signals.  §2.5.2.7's "
         "frA-frB-frC priority is implemented as a chain of ifs whose arms are "
         "each covered by a single vector; only the cross product with 'is the "
         "winning NaN also the signaling one' catches an implementation that "
         "takes the value from one operand and the flag from another."),
    axes={
        "winner": ("a", "b", "c", "generated"),
        "signaling": ("none", "winner", "other"),
    },
    exclude=lambda c: (c["winner"] == "generated" and c["signaling"] == "winner"),
)

INT_RC_OE = BinGroup(
    name="int_rc_oe",
    why=("Rc x OE x result sign x overflow, for the XO-form arithmetic.  Rc "
         "and OE are decoded as data (`if rc == 0b1`, `if oe == 0b1`) around a "
         "shared result path, so covering both arms of each takes two vectors "
         "— while the bug that matters (CR0[SO] taken from a stale XER[SO], or "
         "OV cleared when it should be sticky in SO) only shows in the "
         "combination."),
    axes={
        "rc": (0, 1),
        "oe": (0, 1),
        "result_sign": ("negative", "zero", "positive"),
        "overflow": (0, 1),
    },
    exclude=lambda c: c["overflow"] == 1 and c["oe"] == 0 and c["rc"] == 0,
)

INT_FLAGS = BinGroup(
    name="int_flags",
    why=("Carry-in x carry-out x overflow x incoming XER[SO].  This is the "
         "combination the boundary-value rationale calls out by name: add_with_carry computes CA "
         "and OV with branch-free bit arithmetic, so 100% branch coverage is "
         "compatible with never once carrying across bit 31.  The four axes "
         "together also pin the two independent stickiness rules — OV is "
         "overwritten by every OE=1 instruction, SO is only ever set."),
    axes={
        "ca_in": (0, 1),
        "ca_out": (0, 1),
        "ov": (0, 1),
        "so_in": (0, 1),
    },
)

DIVIDE_OUTCOMES = BinGroup(
    name="divide_outcomes",
    why=("Divide instruction x outcome x OE x Rc.  The undefined outcomes "
         "(divide by zero, and -2^31/-1 for the signed forms) are the ones "
         "whose rD and CR0 must be marked undefined in the vector rather than "
         "asserted, so every combination has to be reached deliberately at "
         "least once to prove the marking works."),
    axes={
        "insn": ("divw", "divwu", "div", "divs"),
        "outcome": ("exact", "truncated_positive", "truncated_negative",
                    "divide_by_zero", "quotient_overflow"),
        "oe": (0, 1),
        "rc": (0, 1),
    },
    # divwu cannot overflow its quotient: an unsigned dividend divided by any
    # nonzero unsigned divisor fits in 32 bits.  Every other combination is
    # reachable.
    exclude=lambda c: c["insn"] == "divwu" and c["outcome"] == "quotient_overflow",
)

SHIFT_ROTATE = BinGroup(
    name="shift_rotate",
    why=("Shift family x count class x sign of the operand.  The '32 or more' "
         "case is a single branch on rB[26], but whether the operand was "
         "negative and whether a 1-bit fell off the end are pure data — and "
         "they decide XER[CA] for the algebraic shifts."),
    axes={
        "family": ("slw", "srw", "sraw", "srawi", "rlwinm", "rlwnm", "rlwimi"),
        "count": ("zero", "in_word", "thirtytwo", "over_thirtytwo"),
        "operand_sign": ("negative", "positive", "zero"),
    },
    exclude=lambda c: (c["family"] in ("srawi", "rlwinm", "rlwnm", "rlwimi")
                       and c["count"] in ("thirtytwo", "over_thirtytwo")),
)

MEM_WIDTH_ALIGN = BinGroup(
    name="mem_width_align",
    why=("Access width x alignment class x endianness mode x direction.  The "
         "601 has no MSR[LE]: little-endian mode is HID0[LM] and reaches the "
         "access path through core_bigendian()/le_munge, which is a data "
         "predicate rather than a branch per width.  Crossing width with "
         "alignment and direction is the only way to notice a munge applied to "
         "the wrong width or only to loads."),
    axes={
        "width": ACCESS_WIDTHS,
        "alignment": ALIGNMENTS,
        "endian": ENDIAN_MODES,
        "direction": MEM_DIRECTIONS,
    },
    exclude=lambda c: c["width"] == 1 and c["alignment"] != "aligned",
)

MEM_STRING_MULTIPLE = BinGroup(
    name="mem_string_multiple",
    why=("String/multiple instruction x byte-count class x page relationship. "
         "These instructions have three separate alignment rules (ordinary, "
         "lscbx's stricter whole-operand rule, and the zero-length no-op), "
         "and the register wrap past r31 is arithmetic rather than a branch."),
    axes={
        "insn": ("lmw", "stmw", "lswi", "lswx", "stswi", "stswx", "lscbx"),
        "count": ("zero", "partial_register", "exact_registers", "wraps_r31"),
        "pages": ("in_page", "ends_on_boundary", "crosses_page"),
    },
    exclude=lambda c: (c["insn"] in ("lmw", "stmw", "lswi", "stswi")
                       and c["count"] == "zero"),
)

EXCEPTION_OUTCOMES = BinGroup(
    name="exception_outcomes",
    why=("Exception kind x MSR[PR] x MSR[EP].  the exceptions-are-outcomes rule in spec/FORMAT.md makes exceptions "
         "outcomes rather than failures, so each one needs its own vectors; "
         "and the test-memory-window rules in spec/FORMAT.md restricts hardware-runnable vectors to EP=0, so the "
         "EP axis records which exception families exist only as model-choice "
         "vectors."),
    axes={
        "kind": ("program_trap", "program_illegal", "program_privileged",
                 "program_fp_enabled", "alignment", "dsi", "fp_unavailable",
                 "system_call"),
        "pr": (0, 1),
        "ep": (0, 1),
    },
    exclude=lambda c: c["kind"] == "program_privileged" and c["pr"] == 0,
)

GROUPS: Tuple[BinGroup, ...] = (
    FP_ROUND_CLASS_ENABLE,
    FP_PRECISION_PATH,
    FP_NAN_PROPAGATION,
    INT_RC_OE,
    INT_FLAGS,
    DIVIDE_OUTCOMES,
    SHIFT_ROTATE,
    MEM_WIDTH_ALIGN,
    MEM_STRING_MULTIPLE,
    EXCEPTION_OUTCOMES,
)


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

@dataclass
class BinRegistry:
    """Bins plus their fill state.

    The API the boundary-value rationale asks for is :meth:`bins`, :meth:`mark_filled` and
    :meth:`unfilled`; the rest is reporting convenience.
    """

    _bins: Dict[str, Bin] = field(default_factory=dict)
    _fills: Dict[str, List[str]] = field(default_factory=dict)

    # -- construction -------------------------------------------------------

    def add_group(self, group: BinGroup) -> None:
        for b in group.bins():
            if b.id in self._bins:
                raise ValueError("duplicate bin id %r" % b.id)
            self._bins[b.id] = b

    # -- the required API ---------------------------------------------------

    def bins(self, group: Optional[str] = None) -> List[Bin]:
        """Every bin, or every bin of one group, in definition order."""
        return [b for b in self._bins.values() if group is None or b.group == group]

    def mark_filled(self, bin_id: str, vector_id: str) -> None:
        """Record that ``vector_id`` exercises ``bin_id``."""
        if bin_id not in self._bins:
            raise KeyError("no such bin: %r" % bin_id)
        self._fills.setdefault(bin_id, []).append(vector_id)

    def unfilled(self, group: Optional[str] = None) -> List[Bin]:
        """Bins nothing has filled — to be treated like uncovered branches."""
        return [b for b in self.bins(group) if not self._fills.get(b.id)]

    # -- reporting ----------------------------------------------------------

    def filled(self, group: Optional[str] = None) -> List[Bin]:
        return [b for b in self.bins(group) if self._fills.get(b.id)]

    def vectors_for(self, bin_id: str) -> List[str]:
        return list(self._fills.get(bin_id, ()))

    def fill_count(self, bin_id: str) -> int:
        return len(self._fills.get(bin_id, ()))

    def match(self, group: Optional[str] = None, **axes: object) -> List[str]:
        """Ids of the bins whose axes match every given ``axis=value``.

        The generator classifies a vector once and asks the registry which bins
        that classification lands in — usually exactly one, but a partial
        classification legitimately matches several.
        """
        return [b.id for b in self.bins(group) if b.matches(**axes)]

    def report(self) -> Dict[str, Dict[str, int]]:
        """``{group: {'total': n, 'filled': m, 'unfilled': n-m}}`` plus TOTAL."""
        out: Dict[str, Dict[str, int]] = {}
        for g in sorted({b.group for b in self._bins.values()}):
            total = len(self.bins(g))
            filled = len(self.filled(g))
            out[g] = {"total": total, "filled": filled, "unfilled": total - filled}
        total = len(self._bins)
        filled = len(self.filled())
        out["TOTAL"] = {"total": total, "filled": filled, "unfilled": total - filled}
        return out

    def format_report(self) -> str:
        """A fixed-width text report, suitable for the generator's log."""
        rows = self.report()
        width = max(len(k) for k in rows)
        lines = []
        for name, r in rows.items():
            pct = 100.0 * r["filled"] / r["total"] if r["total"] else 100.0
            lines.append("%-*s  %6d total  %6d filled  %6d unfilled  %5.1f%%"
                         % (width, name, r["total"], r["filled"], r["unfilled"], pct))
        return "\n".join(lines)

    # -- persistence --------------------------------------------------------

    def to_json(self) -> Dict[str, object]:
        """Serialisable fill state (bins themselves are code, not data)."""
        return {"fills": {k: list(v) for k, v in self._fills.items()}}

    def load_json(self, data: Dict[str, object]) -> None:
        """Merge a previously saved fill state, ignoring bins that no longer exist."""
        for bin_id, vectors in dict(data.get("fills", {})).items():  # type: ignore[arg-type]
            if bin_id in self._bins:
                self._fills.setdefault(bin_id, []).extend(vectors)

    def __len__(self) -> int:
        return len(self._bins)

    def __iter__(self) -> Iterator[Bin]:
        return iter(self._bins.values())


def default_registry(groups: Iterable[BinGroup] = GROUPS) -> BinRegistry:
    """A registry holding every group defined in this module."""
    reg = BinRegistry()
    for g in groups:
        reg.add_group(g)
    return reg


def summary() -> Dict[str, int]:
    """``{group: bin count}`` plus a total, for the coverage report."""
    out = {g.name: len(g.bins()) for g in GROUPS}
    out["TOTAL"] = sum(out.values())
    return out
