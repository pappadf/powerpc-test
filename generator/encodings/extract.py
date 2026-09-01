"""Build ``tables/encodings.json`` from the pinned powerpc-sail submodule.

This is layer 1 of the generation pipeline (the encoding-model rule): a per-instruction
field model derived from *the model's own decoder*, so that no candidate
opcode is ever a uniform-random 32-bit word.

Run it from the repository root::

    python3 -m generator.encodings.extract

or, to check the committed table still matches the submodule::

    python3 -m generator.encodings.extract --check

Everything it emits is derived; nothing is hand-maintained.  When the
submodule pointer moves, re-run it.  If the model grows a clause shape, a
field name, or a helper mapping this extractor does not understand, it fails
with a pointed error instead of dropping or mis-typing an instruction.

What is derived, and from where
-------------------------------
* field layout, fixed bits, mask/match  -- ``mapping clause encdec``
* mnemonic and asm rendering template   -- ``mapping clause assembly``
* "rA or 0" and update-form semantics   -- ``function clause execute``
* implemented SPR numbers               -- ``function clause read_spr`` /
                                           ``write_spr``

Import contract: this package shares its name with the Python standard
library's ``encodings`` package, which cannot be shadowed.  Import it only
as ``generator.encodings`` (repository root on ``sys.path``); run entry
points as ``python3 -m generator.encodings.<module>``.  See README.md.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import fieldkinds, sailparse
from .asmtext import mnemonic_of
from .sailparse import (
    AsmApply,
    AsmLit,
    Clause,
    SailParseError,
    parse_asm_expr,
    parse_bitpattern,
    parse_ctor,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "powerpc-sail" / "model"
TABLES_DIR = Path(__file__).resolve().parent / "tables"

#: The core whose table lives at the unsuffixed path, for compatibility with
#: everything written before the model covered more than one.
DEFAULT_CORE = "p601"

#: The cores the pinned model can be built for.  Must match CORES in the
#: submodule's Makefile.
CORES = ("p601", "p603", "p604", "p604e", "p750")


def table_path(core: str = DEFAULT_CORE) -> Path:
    """Where one core's committed table lives."""
    if core == DEFAULT_CORE:
        return TABLES_DIR / "encodings.json"
    return TABLES_DIR / f"encodings-{core}.json"


#: Kept as a module-level name because importers use it.
TABLE_PATH = table_path()

#: Architecture-common files contributing ``encdec`` clauses, in the model's
#: own build order (the submodule's Makefile is the definition of that order).
COMMON_INSTRUCTION_FILES = [
    "ppc_insts_int.sail",
    "ppc_insts_loadstore.sail",
    "ppc_insts_branch.sail",
    "ppc_insts_fp.sail",
    "ppc_insts_system.sail",
    "ppc_insts_cache.sail",
]

#: What each core adds, again in build order.  The 601 implements the core
#: interface alone; the other four share cores/common/ before their own files,
#: which is why the shared entries come first.
CORE_INSTRUCTION_FILES = {
    "p601":  ["cores/p601/p601_insts_power.sail"],
    "p603":  ["cores/common/ppc32_insts.sail", "cores/p603/p603_insts.sail"],
    "p604":  ["cores/common/ppc32_insts.sail"],
    "p604e": ["cores/common/ppc32_insts.sail"],
    "p750":  ["cores/common/ppc32_insts.sail"],
}

CORE_ASSEMBLY_FILES = {
    "p601":  ["cores/p601/p601_assembly.sail"],
    "p603":  ["cores/common/ppc32_assembly.sail", "cores/p603/p603_assembly.sail"],
    "p604":  ["cores/common/ppc32_assembly.sail"],
    "p604e": ["cores/common/ppc32_assembly.sail"],
    "p750":  ["cores/common/ppc32_assembly.sail"],
}

CORE_SPR_FILES = {
    "p601":  ["cores/p601/p601_sprs.sail"],
    "p603":  ["cores/common/ppc32_sprs.sail", "cores/p603/p603_sprs.sail"],
    "p604":  ["cores/common/ppc32_sprs.sail", "cores/p604/p604_sprs.sail",
              "cores/common/ppc32_dabr.sail"],
    "p604e": ["cores/common/ppc32_sprs.sail", "cores/p604e/p604e_sprs.sail",
              "cores/common/ppc32_dabr.sail"],
    "p750":  ["cores/common/ppc32_sprs.sail", "cores/p750/p750_sprs.sail",
              "cores/common/ppc32_dabr.sail"],
}


def source_files(core: str = DEFAULT_CORE) -> tuple[list[str], list[str], list[str]]:
    """The (instruction, assembly, SPR) file lists for one core."""
    if core not in CORES:
        raise ValueError(f"unknown core {core!r}; known: {', '.join(CORES)}")
    return (
        COMMON_INSTRUCTION_FILES + CORE_INSTRUCTION_FILES[core],
        ["ppc_assembly.sail"] + CORE_ASSEMBLY_FILES[core],
        ["ppc_sprs.sail"] + CORE_SPR_FILES[core],
    )


#: The 601's lists, kept as module-level names for importers that predate the
#: multi-core split.
INSTRUCTION_FILES, ASSEMBLY_FILES, SPR_FILES = source_files(DEFAULT_CORE)

#: The decoder fallback, which is not an instruction.
FALLBACK_CTOR = "ILLEGAL"


# --------------------------------------------------------------------------
# Bit-position conventions
# --------------------------------------------------------------------------
#
# Sail numbers bits(32) with 31 as the most significant bit; the PowerPC
# manual numbers the same word with 0 as the most significant.  Everything in
# the emitted table carries both, because the manual's field tables are what a
# human checks against and the sail numbers are what the model uses.

def manual_hi(sail_hi: int) -> int:
    return 31 - sail_hi


def manual_lo(sail_lo: int) -> int:
    return 31 - sail_lo


def classify_fixed(sail_hi: int, sail_lo: int) -> str:
    """Give a fixed (literal) span of bits its architectural role.

    * manual 0-5   (sail 31-26)  primary opcode
    * ends at manual 30 (sail 1) extended opcode
    * manual 31    (sail 0)      the Rc bit position, held at a fixed value
    * anything else              a reserved field the model requires to be 0
    """
    if sail_hi == 31 and sail_lo == 26:
        return "primary"
    if sail_lo == 1:
        return "extended"
    if sail_hi == 0 and sail_lo == 0:
        return "fixed_rc"
    return "reserved"


def classify_format(primary: int, ext_width: int, field_kinds: set[str],
                    mnemonic: str) -> str:
    """Name the PowerPC format class of an instruction.

    Descriptive metadata for the coverage report; nothing in generation
    depends on it.  The classification follows the manual's form names
    (MPC601UM §8.1) from the shape the encoding actually has.
    """
    if mnemonic in ("mfcr",):
        return "XFX"  # the manual calls mfcr XFX-form despite having no mask
    if ext_width == 5 and primary in (59, 63):
        return "A"
    if ext_width == 9:
        return "XO"
    if ext_width == 10:
        if primary == 19:
            return "XL"
        if "fm" in field_kinds:
            return "XFL"
        if "spr" in field_kinds or "crm" in field_kinds:
            return "XFX"
        return "X"
    if ext_width == 0:
        if primary == 18:
            return "I"
        if primary == 16:
            return "B"
        if primary == 17:
            return "SC"
        if primary in (20, 21, 22, 23):
            return "M"
        return "D"
    return "?"


# --------------------------------------------------------------------------
# Source loading
# --------------------------------------------------------------------------

def _read(rel: str) -> tuple[str, str]:
    path = MODEL_DIR / rel
    if not path.exists():
        raise SystemExit(
            f"model source {path} not found — is the powerpc-sail submodule "
            f"checked out? (git submodule update --init)"
        )
    return sailparse.strip_comments(path.read_text()), rel


def model_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT / "powerpc-sail"), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        )
        return out.stdout.strip()
    except Exception:  # pragma: no cover - provenance is best effort
        return None


def sources_dirty(rels: list[str]) -> bool | None:
    """Whether any file this extractor *reads* is modified in the submodule.

    Deliberately narrower than "is the submodule dirty": other work in the
    submodule (the M0 harness, for instance) must not make this table look
    stale, but an edit to a file the table is derived from must.
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT / "powerpc-sail"), "status", "--porcelain",
             "--", *[f"model/{r}" for r in rels]],
            capture_output=True, text=True, check=True,
        )
        return bool(out.stdout.strip())
    except Exception:  # pragma: no cover
        return None


# --------------------------------------------------------------------------
# Extraction
# --------------------------------------------------------------------------

class Extractor:
    def __init__(self, core: str = DEFAULT_CORE) -> None:
        self.core = core
        (self.instruction_files,
         self.assembly_files,
         self.spr_files) = source_files(core)
        self.encdec: list[tuple[Clause, str, list[str], list]] = []
        self.assembly: dict[str, tuple[Clause, list[str], list]] = {}
        self.helpers: dict[str, sailparse.HelperMapping] = {}
        self.execute: dict[str, str] = {}
        self.spr_read: set[int] = set()
        self.spr_write: set[int] = set()
        self.stats: dict[str, int] = {}

    # -- parse phase ------------------------------------------------------

    def load(self) -> None:
        n_encdec = 0
        for rel in self.instruction_files:
            src, name = _read(rel)
            n_encdec += sailparse.count_occurrences(src, "mapping clause encdec")
            for clause in sailparse.encdec_clauses(src, name):
                ctor, args = parse_ctor(clause.lhs, clause.where)
                terms = parse_bitpattern(clause.rhs, clause.where)
                self.encdec.append((clause, ctor, args, terms))
            self.execute.update(sailparse.execute_bodies(src, name))
        if len(self.encdec) != n_encdec:
            raise SailParseError(
                f"parsed {len(self.encdec)} encdec clauses but the sources "
                f"declare {n_encdec}; the parser is dropping clauses"
            )
        self.stats["encdec_clauses"] = len(self.encdec)

        n_asm = 0
        for rel in self.assembly_files:
            src, name = _read(rel)
            n_asm += sailparse.count_occurrences(src, "mapping clause assembly")
            self.helpers.update(sailparse.parse_helper_mappings(src, name))
            for clause in sailparse.assembly_clauses(src, name):
                ctor, args = parse_ctor(clause.lhs, clause.where)
                expr = parse_asm_expr(clause.rhs, clause.where)
                if ctor in self.assembly:
                    raise SailParseError(
                        f"{clause.where}: second assembly clause for {ctor}; this "
                        f"extractor assumes one clause per constructor"
                    )
                self.assembly[ctor] = (clause, args, expr)
        if len(self.assembly) != n_asm:
            raise SailParseError(
                f"parsed {len(self.assembly)} assembly clauses but the sources "
                f"declare {n_asm}"
            )
        self.stats["assembly_clauses"] = len(self.assembly)

        for rel in self.spr_files:
            src, _ = _read(rel)
            r, w = sailparse.parse_spr_clauses(src)
            self.spr_read |= r
            self.spr_write |= w

    # -- helper mapping tables -------------------------------------------

    def helper_tables(self) -> dict[str, dict[str, str]]:
        """Flatten the helper mappings into JSON tables the renderer can use."""
        out: dict[str, dict[str, str]] = {}
        for name, helper in self.helpers.items():
            if helper.table:
                out[name] = dict(helper.table)
            elif helper.expr is not None:
                # a unit mapping such as sep_c; evaluate it now, it is constant
                text = "".join(self._const_expr(name, helper.expr))
                out[name] = {"": text}
            else:  # pragma: no cover - not present in the model today
                raise SailParseError(f"helper mapping {name!r} is empty")
        return out

    def _const_expr(self, owner: str, expr) -> list[str]:
        parts: list[str] = []
        for term in expr:
            if isinstance(term, AsmLit):
                parts.append(term.text)
            elif isinstance(term, AsmApply) and not term.args:
                from .asmtext import BUILTIN_UNIT
                if term.fn in BUILTIN_UNIT:
                    parts.append(BUILTIN_UNIT[term.fn])
                elif term.fn in self.helpers and self.helpers[term.fn].expr is not None:
                    parts.extend(self._const_expr(term.fn, self.helpers[term.fn].expr))
                else:
                    raise SailParseError(
                        f"helper mapping {owner!r} applies {term.fn}() which is "
                        f"not a constant"
                    )
            else:
                raise SailParseError(
                    f"helper mapping {owner!r} is not constant: {term!r}"
                )
        return parts

    # -- build phase ------------------------------------------------------

    def build(self) -> dict:
        helper_tables = self.helper_tables()
        instructions: list[dict] = []
        seen: dict[str, str] = {}

        for clause, ctor, args, terms in self.encdec:
            if ctor == FALLBACK_CTOR:
                continue
            entry = self._build_one(clause, ctor, args, terms, helper_tables)
            mnemonic = entry["mnemonic"]
            if mnemonic in seen:
                raise SailParseError(
                    f"{clause.where}: mnemonic {mnemonic!r} already produced by "
                    f"{seen[mnemonic]}; the table key must be unique"
                )
            seen[mnemonic] = clause.where
            instructions.append(entry)

        instructions.sort(key=lambda e: e["mnemonic"])
        return {
            "meta": {
                "generated_by": "generator/encodings/extract.py",
                "model_repo": "powerpc-sail",
                "model_commit": model_commit(),
                "core": self.core,
                "model_sources_dirty": sources_dirty(
                    self.instruction_files + self.assembly_files + self.spr_files),
                "sources": (self.instruction_files + self.assembly_files
                            + self.spr_files),
                "encdec_clauses": self.stats["encdec_clauses"],
                "assembly_clauses": self.stats["assembly_clauses"],
                "instruction_count": len(instructions),
                "bit_numbering": (
                    "sail_hi/sail_lo use Sail's bits(32) numbering (31 = MSB); "
                    "manual_hi/manual_lo use the MPC601UM numbering (0 = MSB)"
                ),
            },
            "asm_helpers": helper_tables,
            "sprs": {
                "readable": sorted(self.spr_read),
                "writable": sorted(self.spr_write),
                "encoding": (
                    "the 10-bit instruction field holds the SPR number's low 5 "
                    "bits first: field = (n & 0x1f) << 5 | (n >> 5)"
                ),
            },
            "instructions": instructions,
        }

    def _build_one(self, clause, ctor, args, terms, helper_tables) -> dict:
        where = clause.where
        fields: list[dict] = []
        fixed: list[dict] = []
        mask = 0
        match = 0
        primary = None
        ext_width = 0

        for t in terms:
            span = (1 << t.width) - 1
            if t.literal is not None:
                role = classify_fixed(t.sail_hi, t.sail_lo)
                if role == "primary":
                    primary = t.literal
                elif role == "extended":
                    ext_width = t.width
                mask |= span << t.sail_lo
                match |= (t.literal & span) << t.sail_lo
                fixed.append({
                    "role": role,
                    "value": t.literal,
                    "width": t.width,
                    "sail_hi": t.sail_hi,
                    "sail_lo": t.sail_lo,
                    "manual_hi": manual_hi(t.sail_hi),
                    "manual_lo": manual_lo(t.sail_lo),
                })
            else:
                kind = fieldkinds.kind_of(t.name, where)
                fieldkinds.check_width(kind, t.width, t.name, where)
                fields.append({
                    "name": t.name,
                    "kind": kind,
                    "width": t.width,
                    "signed": kind in fieldkinds.SIGNED_KINDS,
                    "sail_type": t.sail_type,
                    "sail_hi": t.sail_hi,
                    "sail_lo": t.sail_lo,
                    "manual_hi": manual_hi(t.sail_hi),
                    "manual_lo": manual_lo(t.sail_lo),
                })

        if primary is None:
            raise SailParseError(f"{where}: no primary opcode in the bit pattern")

        field_names = {f["name"] for f in fields}
        for name in args:
            if name in ("true", "false"):
                continue
            if name not in field_names:
                raise SailParseError(
                    f"{where}: constructor argument {name!r} does not appear in "
                    f"the bit pattern"
                )

        template, selectors = self._asm_template(ctor, args, where)
        base_values = {f["name"]: 0 for f in fields}
        mnemonic = mnemonic_of(template, helper_tables, base_values)

        body = self.execute.get(ctor, "")
        ra_or_zero = sorted(
            f["name"] for f in fields
            if f["kind"] == "gpr" and (
                f"gpr_or_zero({f['name']})" in body
                or f"ea_d({f['name']}," in body
                or f"ea_x({f['name']}," in body
            )
        )
        update_form = "ea_du(" in body or "ea_xu(" in body

        kinds = {f["kind"] for f in fields}
        return {
            "mnemonic": mnemonic,
            "ctor": ctor,
            "source": where,
            "origin": "parsed",
            "format": classify_format(primary, ext_width, kinds, mnemonic),
            "primary": primary,
            "ext_width": ext_width,
            "mask": mask,
            "match": match,
            "selectors": selectors,
            "fields": fields,
            "fixed": fixed,
            "ra_or_zero": ra_or_zero,
            "update_form": update_form,
            "asm_template": template,
        }

    def _asm_template(self, ctor: str, encdec_args: list[str], where: str):
        """Compile the constructor's assembly clause into a JSON template.

        The assembly clause names its arguments independently of the encdec
        clause, and the encdec clause may bind boolean literals where the
        assembly clause has a variable (that is how one AST node covers
        ``fadd``/``fadds``).  Bind positionally and substitute.
        """
        if ctor not in self.assembly:
            raise SailParseError(
                f"{where}: no assembly clause for {ctor}; cannot name the "
                f"instruction"
            )
        aclause, aargs, expr = self.assembly[ctor]
        if len(aargs) != len(encdec_args):
            raise SailParseError(
                f"{where}: encdec gives {ctor} {len(encdec_args)} arguments but "
                f"{aclause.where} gives it {len(aargs)}"
            )
        env: dict[str, dict] = {}
        selectors: dict[str, bool] = {}
        for aname, ename in zip(aargs, encdec_args):
            if ename == "true":
                env[aname] = {"bool": True}
                selectors[aname] = True
            elif ename == "false":
                env[aname] = {"bool": False}
                selectors[aname] = False
            else:
                env[aname] = {"field": ename}

        template: list[dict] = []
        for term in expr:
            if isinstance(term, AsmLit):
                template.append({"lit": term.text})
                continue
            assert isinstance(term, AsmApply)
            targs = []
            for a in term.args:
                if a in env:
                    targs.append(env[a])
                elif a in ("true", "false"):
                    targs.append({"bool": a == "true"})
                else:
                    raise SailParseError(
                        f"{aclause.where}: assembly term {term.fn}({a}) refers to "
                        f"an unknown name"
                    )
            template.append({"fn": term.fn, "args": targs})
        return template, selectors


# --------------------------------------------------------------------------
# Round-trip self-check (runs as part of extraction)
# --------------------------------------------------------------------------

def selfcheck(table: dict) -> list[str]:
    """Verify every extracted layout is internally consistent.

    For each instruction: the fields and fixed bits must tile all 32 bits
    exactly once; ``mask``/``match`` must agree with the fixed bits; and an
    opcode built from arbitrary field values must decode back to those exact
    values while still matching the fixed pattern.
    """
    from .table import Instruction

    problems: list[str] = []
    for entry in table["instructions"]:
        inst = Instruction.from_json(entry, table["asm_helpers"])
        covered = 0
        for f in inst.fields:
            span = ((1 << f.width) - 1) << f.sail_lo
            if covered & span:
                problems.append(f"{inst.mnemonic}: field {f.name} overlaps")
            covered |= span
        for fx in inst.fixed:
            span = ((1 << fx["width"]) - 1) << fx["sail_lo"]
            if covered & span:
                problems.append(f"{inst.mnemonic}: fixed bits overlap a field")
            covered |= span
        if covered != 0xFFFFFFFF:
            problems.append(
                f"{inst.mnemonic}: layout covers {covered:#010x}, not the whole word"
            )
        if inst.match & ~inst.mask:
            problems.append(f"{inst.mnemonic}: match has bits outside mask")

        # round trip a few deterministic field assignments
        for probe in (0, 1, 2):
            values = {}
            for i, f in enumerate(inst.fields):
                if probe == 0:
                    v = 0
                elif probe == 1:
                    v = (1 << f.width) - 1
                else:
                    v = (0xA5A5A5 >> (i % 8)) & ((1 << f.width) - 1)
                values[f.name] = v
            word = inst.encode(values)
            if (word & inst.mask) != inst.match:
                problems.append(f"{inst.mnemonic}: encoded word violates fixed bits")
            back = inst.decode(word)
            if back != values:
                problems.append(
                    f"{inst.mnemonic}: round trip lost values {values} -> {back}"
                )
            if not inst.matches(word):
                problems.append(f"{inst.mnemonic}: matches() rejects its own encoding")
    return problems


def check_unique_decode(table: dict) -> list[str]:
    """Assert no two instructions' fixed patterns can claim the same word.

    Two encodings collide when their masks agree wherever both are fixed.  A
    collision would make ``decode_word`` ambiguous and, more importantly,
    would mean the extracted layout disagrees with the model's decoder.
    """
    from .table import Instruction

    insts = [Instruction.from_json(e, table["asm_helpers"]) for e in table["instructions"]]
    problems: list[str] = []
    for i, a in enumerate(insts):
        for b in insts[i + 1:]:
            common = a.mask & b.mask
            if (a.match & common) == (b.match & common):
                problems.append(
                    f"{a.mnemonic} ({a.mask:#010x}/{a.match:#010x}) and "
                    f"{b.mnemonic} ({b.mask:#010x}/{b.match:#010x}) overlap"
                )
    return problems


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_table(core: str = DEFAULT_CORE) -> dict:
    ex = Extractor(core)
    ex.load()
    return ex.build()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true",
                    help="fail if the committed table differs from the model")
    ap.add_argument("--core", choices=CORES, default=DEFAULT_CORE,
                    help="which core's instruction set to extract "
                         f"(default {DEFAULT_CORE})")
    ap.add_argument("--all-cores", action="store_true",
                    help="extract (or check) every core's table in turn")
    ap.add_argument("-o", "--out", type=Path, default=None)
    args = ap.parse_args(argv)

    if args.all_cores:
        if args.out is not None:
            print("--out cannot be combined with --all-cores", file=sys.stderr)
            return 1
        rc = 0
        for core in CORES:
            rc |= _one(core, table_path(core), args.check)
        return rc
    return _one(args.core, args.out or table_path(args.core), args.check)


def _one(core: str, out: Path, check: bool) -> int:
    table = build_table(core)
    problems = selfcheck(table) + check_unique_decode(table)
    if problems:
        for p in problems:
            print(f"SELFCHECK: {p}", file=sys.stderr)
        print(f"{len(problems)} problem(s); table not written", file=sys.stderr)
        return 1

    text = json.dumps(table, indent=1, sort_keys=False) + "\n"
    if check:
        if not out.exists():
            print(f"{out} does not exist", file=sys.stderr)
            return 1
        if out.read_text() != text:
            print(
                f"{out} is stale — re-run "
                f"'python3 -m generator.encodings.extract --core {core}'",
                file=sys.stderr,
            )
            return 1
        print(f"{out} is up to date "
              f"({table['meta']['instruction_count']} instructions, {core})")
        return 0

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print(f"wrote {out}: {table['meta']['instruction_count']} instructions "
          f"from {table['meta']['encdec_clauses']} encdec clauses "
          f"({core}, model {str(table['meta']['model_commit'])[:12]})")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
