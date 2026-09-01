"""Semantic classification of encdec operand fields.

The ``encdec`` mapping gives a field's *name*, *width* and *position*, but not
what the bits mean.  This module supplies the missing layer: a registry that
maps the model's field variable names onto semantic kinds, which is what the
candidate generator needs in order to choose interesting values.

The registry is deliberately **exhaustive and strict**.  If the model gains a
field name that is not listed here, extraction fails rather than guessing a
kind — a wrong kind silently produces plausible-looking but meaningless
operand values, which is exactly the failure mode this project cannot afford
(the encoding-model rule).  Adding a name here is a one-line, reviewable change.

Kinds
-----
``gpr``      5-bit general-purpose register index, 0-31
``fpr``      5-bit floating-point register index, 0-31
``crf``      3-bit condition-register *field* index, 0-7
``crbit``    5-bit condition-register *bit* index, 0-31 (manual numbering)
``sr``       4-bit segment register index, 0-15
``simm``     signed immediate
``uimm``     unsigned immediate
``disp``     signed byte displacement in a D-form memory operand
``li``       24-bit signed word displacement (branch target, <<2)
``bd``       14-bit signed word displacement (branch target, <<2)
``bo``       5-bit branch options field
``bi``       5-bit branch condition-bit selector (a CR bit index)
``to``       5-bit trap condition field
``sh``       5-bit shift amount
``mb``/``me`` 5-bit mask begin / end
``nb``       5-bit string byte count (0 means 32)
``imm4``     4-bit immediate (mtfsfi)
``fm``       8-bit FPSCR field mask (mtfsf)
``crm``      8-bit CR field mask (mtcrf)
``spr``      10-bit SPR field, halves swapped relative to the SPR number
``tbr``      10-bit TBR field of ``mftb``, encoded like ``spr`` but with only
             two defined values (268 = TBL, 269 = TBU)
``sc_lo``    16-bit low half of ``sc``; only 0x0002 is a defined encoding
``flag``     1-bit mnemonic-selecting flag (Rc, OE, AA, LK)
``lbit``     1-bit compare-mode bit ``L``; only 0 is defined on a 32-bit 601

Import contract: this package shares its name with the Python standard
library's ``encodings`` package, which cannot be shadowed.  Import it only
as ``generator.encodings`` (repository root on ``sys.path``); run entry
points as ``python3 -m generator.encodings.<module>``.  See README.md.
"""

from __future__ import annotations

#: field variable name (as written in the model's encdec clauses) -> kind
FIELD_KINDS: dict[str, str] = {
    # general-purpose register indices
    "rA": "gpr",
    "rB": "gpr",
    "rD": "gpr",
    "rS": "gpr",
    # floating-point register indices
    "frA": "fpr",
    "frB": "fpr",
    "frC": "fpr",
    "frD": "fpr",
    "frS": "fpr",
    # condition register
    "crfd": "crf",
    "crfs": "crf",
    "crfD": "crf",
    "crfS": "crf",
    "crbA": "crbit",
    "crbB": "crbit",
    "crbD": "crbit",
    "crbd": "crbit",
    # segment registers
    "sr": "sr",
    # immediates
    "simm": "simm",
    "uimm": "uimm",
    "d": "disp",
    "imm": "imm4",
    "lo": "sc_lo",
    # branch
    "li": "li",
    "bd": "bd",
    "bo": "bo",
    "bi": "bi",
    # rotate / shift / string
    "sh": "sh",
    "mb": "mb",
    "me": "me",
    "nb": "nb",
    # trap
    "tofld": "to",
    # masks and register selectors
    "fm": "fm",
    "crm": "crm",
    "sprf": "spr",
    # mftb's TBR field.  Encoded exactly as the SPR field is -- two 5-bit
    # halves, low-order first -- and un-swizzled by the same
    # sprno_of_field (powerpc-sail model/ppc_insts_system.sail), but a
    # DISTINCT kind because the value space is not the SPR space: only
    # TBR 268 (TBL) and 269 (TBU) exist, so a generator that picked an
    # arbitrary SPR number here would produce mostly no-ops.
    "tbrf": "tbr",
    # single-bit mnemonic selectors and mode bits
    "aa": "flag",
    "lk": "flag",
    "oe": "flag",
    "rc": "flag",
    "l": "lbit",
}

#: Widths every kind is expected to have.  ``None`` means "whatever the
#: encoding says" (the immediates, whose width varies by form).
EXPECTED_WIDTHS: dict[str, int | None] = {
    "gpr": 5,
    "fpr": 5,
    "crf": 3,
    "crbit": 5,
    "sr": 4,
    "simm": None,
    "uimm": None,
    "disp": 16,
    "li": 24,
    "bd": 14,
    "bo": 5,
    "bi": 5,
    "to": 5,
    "sh": 5,
    "mb": 5,
    "me": 5,
    "nb": 5,
    "imm4": 4,
    "fm": 8,
    "crm": 8,
    "spr": 10,
    "tbr": 10,
    "sc_lo": 16,
    "flag": 1,
    "lbit": 1,
}

#: Kinds whose value is interpreted as a two's-complement signed number.
SIGNED_KINDS = frozenset({"simm", "disp", "li", "bd"})

#: Kinds that select a mnemonic suffix rather than an operand value.
FLAG_KINDS = frozenset({"flag"})


def kind_of(field_name: str, where: str) -> str:
    try:
        return FIELD_KINDS[field_name]
    except KeyError:
        raise KeyError(
            f"{where}: encdec field {field_name!r} has no entry in "
            f"generator/encodings/fieldkinds.py FIELD_KINDS. Add one (with the "
            f"correct semantic kind) rather than letting it default."
        ) from None


def check_width(kind: str, width: int, field_name: str, where: str) -> None:
    expected = EXPECTED_WIDTHS[kind]
    if expected is not None and width != expected:
        raise ValueError(
            f"{where}: field {field_name!r} of kind {kind!r} is {width} bits, "
            f"expected {expected}"
        )


# --------------------------------------------------------------------------
# Architectural validity of BO (MPC601UM ch. 10, bcx page)
# --------------------------------------------------------------------------
#
# The manual's BO table is written with ``z`` for bits that must be zero and
# ``y`` for the (architecturally inert) prediction hint:
#
#     0000y  0001y  001zy  0100y  0101y  011zy  1z00y  1z01y  1z1zz
#
# Any encoding that sets a ``z`` position is an *invalid form*: the manual
# leaves it boundedly undefined, and this model simply evaluates the bits.
# BO is given here in manual bit order, BO[0] first (= sail bo[4]).

_BO_PATTERNS = ("0000y", "0001y", "001zy", "0100y", "0101y", "011zy",
                "1z00y", "1z01y", "1z1zz")


def _expand_bo(pattern: str) -> list[int]:
    """Expand one manual BO pattern into the values it permits (z := 0)."""
    values = [0]
    for ch in pattern:
        nxt = []
        for v in values:
            if ch == "0" or ch == "z":
                nxt.append(v << 1)
            elif ch == "1":
                nxt.append((v << 1) | 1)
            elif ch == "y":
                nxt.append(v << 1)
                nxt.append((v << 1) | 1)
            else:  # pragma: no cover - the table above is fixed
                raise ValueError(pattern)
        values = nxt
    return values


#: The 17 architecturally defined BO encodings.
VALID_BO = frozenset(v for p in _BO_PATTERNS for v in _expand_bo(p))

#: Everything else in the 5-bit range: an invalid form.
INVALID_BO = frozenset(range(32)) - VALID_BO


# --------------------------------------------------------------------------
# The ``sc`` low half-word
# --------------------------------------------------------------------------
#
# ``sc`` is encoded as primary 17 with bit 30 (manual) set and bit 31 clear;
# the model captures the whole low half-word as one field, so exactly one
# value of it is the defined encoding.
SC_LO_VALID = 0x0002
