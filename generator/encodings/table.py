"""In-memory encoding table: instructions, their fields, encode/decode.

This module owns **the opcode word and nothing else**.  It knows which bits of
a 32-bit instruction are fixed and which are operand fields, what each field
means, and how the model spells the result.  It knows nothing about register
contents, memory, or machine state — those belong to ``generator/values/`` and
the generator core, and the separation is deliberate (the encoding-model rule vs §8.3).

Typical use::

    from generator.encodings import table
    t = table.load()
    t.mnemonics()                      # every modelled instruction
    inst = t["add"]
    inst.fields                        # Field objects, in bit order
    word = inst.encode({"rD": 5, "rA": 3, "rB": 4, "oe": 0, "rc": 1})
    inst.disassemble(inst.decode(word))  # 'add. r5,r3,r4'

Import contract: this package shares its name with the Python standard
library's ``encodings`` package, which cannot be shadowed.  Import it only
as ``generator.encodings`` (repository root on ``sys.path``); run entry
points as ``python3 -m generator.encodings.<module>``.  See README.md.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field as dc_field
from functools import lru_cache
from pathlib import Path

from . import fieldkinds
from .asmtext import render

TABLE_PATH = Path(__file__).resolve().parent / "tables" / "encodings.json"


@dataclass(frozen=True)
class Field:
    """One operand field of one instruction."""

    name: str
    kind: str
    width: int
    signed: bool
    sail_hi: int
    sail_lo: int
    manual_hi: int
    manual_lo: int
    sail_type: str | None = None

    @property
    def max(self) -> int:
        """Largest raw (unsigned) value the field can hold."""
        return (1 << self.width) - 1

    def signed_value(self, raw: int) -> int:
        """Interpret a raw field value as the architecture does."""
        if not self.signed:
            return raw
        if raw >> (self.width - 1):
            return raw - (1 << self.width)
        return raw

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (f"Field({self.name}:{self.kind} manual "
                f"{self.manual_hi}-{self.manual_lo})")


@dataclass
class Instruction:
    """One decodable instruction encoding."""

    mnemonic: str
    ctor: str
    source: str
    origin: str
    format: str
    primary: int
    ext_width: int
    mask: int
    match: int
    selectors: dict
    fields: list[Field]
    fixed: list[dict]
    ra_or_zero: list[str]
    update_form: bool
    asm_template: list[dict]
    _helpers: dict = dc_field(repr=False, default_factory=dict)

    # -- construction -----------------------------------------------------

    @classmethod
    def from_json(cls, entry: dict, helpers: dict) -> "Instruction":
        return cls(
            mnemonic=entry["mnemonic"],
            ctor=entry["ctor"],
            source=entry["source"],
            origin=entry["origin"],
            format=entry["format"],
            primary=entry["primary"],
            ext_width=entry["ext_width"],
            mask=entry["mask"],
            match=entry["match"],
            selectors=entry["selectors"],
            fields=[Field(**f) for f in entry["fields"]],
            fixed=entry["fixed"],
            ra_or_zero=entry["ra_or_zero"],
            update_form=entry["update_form"],
            asm_template=entry["asm_template"],
            _helpers=helpers,
        )

    # -- accessors --------------------------------------------------------

    @property
    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]

    def field(self, name: str) -> Field:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(f"{self.mnemonic} has no field {name!r}")

    @property
    def reserved(self) -> list[dict]:
        """Fixed spans the model requires to be zero (not opcode bits).

        Setting any of these to 1 makes the word decode to ``ILLEGAL`` in this
        model, where the manual (§5.4.7) calls the form boundedly undefined —
        the divergence the invalid-form divergence in spec/FORMAT.md routes to ``model-choice/``.
        """
        return [f for f in self.fixed if f["role"] == "reserved"]

    @property
    def flag_fields(self) -> list[Field]:
        return [f for f in self.fields if f.kind in fieldkinds.FLAG_KINDS]

    # -- the opcode word --------------------------------------------------

    def encode(self, values: dict[str, int]) -> int:
        """Build the 32-bit opcode from raw field values.

        Values are raw bit patterns (a signed immediate of -1 is ``0xFFFF``);
        out-of-range values raise rather than being truncated.
        """
        word = self.match
        for f in self.fields:
            try:
                v = values[f.name]
            except KeyError:
                raise KeyError(
                    f"{self.mnemonic}: no value given for field {f.name!r}"
                ) from None
            v = int(v)
            if v < 0:
                v &= f.max  # accept negative immediates written naturally
            if v > f.max:
                raise ValueError(
                    f"{self.mnemonic}: field {f.name} value {v:#x} exceeds "
                    f"{f.width} bits"
                )
            word |= v << f.sail_lo
        return word & 0xFFFFFFFF

    def decode(self, word: int) -> dict[str, int]:
        """Extract raw field values from an opcode (fixed bits not checked)."""
        return {
            f.name: (word >> f.sail_lo) & f.max
            for f in self.fields
        }

    def matches(self, word: int) -> bool:
        """True if *word* would decode to this instruction in the model."""
        return (word & self.mask) == self.match

    def disassemble(self, values: dict[str, int]) -> str:
        """Render the model's own assembly spelling for these field values."""
        return render(self.asm_template, self._helpers, values)

    def disassemble_word(self, word: int) -> str:
        return self.disassemble(self.decode(word))

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (f"Instruction({self.mnemonic!r} {self.format}-form "
                f"{len(self.fields)} fields)")


class EncodingTable:
    """The whole extracted table."""

    def __init__(self, data: dict) -> None:
        self.meta = data["meta"]
        self.asm_helpers = data["asm_helpers"]
        self.sprs = data["sprs"]
        self._by_mnemonic = {
            e["mnemonic"]: Instruction.from_json(e, self.asm_helpers)
            for e in data["instructions"]
        }

    # -- lookup -----------------------------------------------------------

    def mnemonics(self) -> list[str]:
        return sorted(self._by_mnemonic)

    def __getitem__(self, mnemonic: str) -> Instruction:
        try:
            return self._by_mnemonic[mnemonic]
        except KeyError:
            raise KeyError(f"no encoding model for {mnemonic!r}") from None

    def __contains__(self, mnemonic: str) -> bool:
        return mnemonic in self._by_mnemonic

    def __len__(self) -> int:
        return len(self._by_mnemonic)

    def __iter__(self):
        for m in self.mnemonics():
            yield self._by_mnemonic[m]

    def by_format(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for inst in self:
            out.setdefault(inst.format, []).append(inst.mnemonic)
        return out

    # -- whole-word decoding ---------------------------------------------

    def decode_word(self, word: int) -> Instruction | None:
        """Which instruction, if any, this model says *word* decodes to.

        Returns ``None`` for a word the model would send to ``ILLEGAL``.  The
        extractor proves the fixed patterns are mutually exclusive, so at most
        one instruction can match.
        """
        for inst in self._by_mnemonic.values():
            if inst.matches(word):
                return inst
        return None

    # -- SPR numbering ----------------------------------------------------

    @property
    def spr_readable(self) -> list[int]:
        """Architectural SPR numbers ``mfspr`` implements (601 dual numbers
        included: 4/5/6 are the user-level RTCU/RTCL/DEC reads)."""
        return list(self.sprs["readable"])

    @property
    def spr_writable(self) -> list[int]:
        """Architectural SPR numbers ``mtspr`` implements (20/21 are the
        601's supervisor-only RTCU/RTCL write encodings)."""
        return list(self.sprs["writable"])


# --------------------------------------------------------------------------
# The instruction field <-> SPR number swizzle (model/ppc_insts_system.sail)
# --------------------------------------------------------------------------

def spr_field(number: int) -> int:
    """Instruction SPR field for architectural SPR *number*.

    The field carries the number's low 5 bits first::

        field = (n & 0x1f) << 5 | (n >> 5)
    """
    if not 0 <= number < 1024:
        raise ValueError(f"SPR number {number} out of range")
    return ((number & 0x1F) << 5) | ((number >> 5) & 0x1F)


def spr_number(field: int) -> int:
    """Architectural SPR number for an instruction SPR *field*."""
    if not 0 <= field < 1024:
        raise ValueError(f"SPR field {field} out of range")
    return ((field & 0x1F) << 5) | ((field >> 5) & 0x1F)


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

@lru_cache(maxsize=None)
def load(path: str | Path | None = None) -> EncodingTable:
    """Load (and memoise) the extracted encoding table."""
    p = Path(path) if path is not None else TABLE_PATH
    if not p.exists():
        raise FileNotFoundError(
            f"{p} not found — run 'python3 -m generator.encodings.extract'"
        )
    with p.open() as fh:
        return EncodingTable(json.load(fh))
