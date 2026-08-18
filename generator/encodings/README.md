# `generator/encodings/` — per-instruction encoding models

> ## ⚠ Import this only as `generator.encodings`
>
> This package's name collides with the Python standard library's `encodings`
> package — the codec registry CPython imports during interpreter startup. It
> is therefore in `sys.modules` before any user code runs and **cannot be
> shadowed**. Putting `generator/` on `sys.path` and writing `import encodings`
> silently gets the standard library, and the failure surfaces later as a
> confusing `AttributeError`.
>
> ```python
> # correct — repository root on sys.path (e.g. cwd = repo root)
> from generator import encodings
> from generator.encodings import table
>
> # wrong — and it will NOT fail loudly
> sys.path.insert(0, "generator")
> import encodings          # -> the stdlib codec registry
> ```
>
> Every entry point runs as `python3 -m generator.encodings.<module>` from the
> repository root. The path is fixed by the repository layout in README.md, which is why the name stays;
> `tests/test_import_contract.py` pins both the working import path and the
> failure mode, so this is caught rather than rediscovered. A guard in
> `__init__.py` raises a pointed `ImportError` if the package is ever reached
> by the bare name.

Layer 1 of the generation pipeline (the encoding-model rule). One rule governs everything
here:

> **Never sample uniform-random 32-bit words.** Every candidate opcode is built
> from a specific instruction's field model, with each field's value drawn from
> that field's own domain.

This module owns **the opcode word and nothing else**. Register contents,
memory contents and floating-point operands belong to `generator/values/`; the
generator core cross-products the two. The split is deliberate — a boundary
value library can be swapped in without touching encodings, and an encoding fix
cannot silently change operand data.

Everything is Python 3 standard library only (DECISIONS D5). No third-party
packages, at extraction time or at generation time.

---

## What it gives you

For each of the model's **206 distinct instruction encodings**:

* the exact bit layout — which bits are primary opcode, extended opcode,
  reserved, or operand field;
* each operand field's name, bit range (in *both* Sail and MPC601UM numbering),
  width, and **semantic kind** (GPR index, FPR index, signed/unsigned
  immediate, CR field, CR bit, SPR field, BO/BI, SH/MB/ME, Rc/OE/AA/LK, …);
* the instruction's `mask`/`match` pair, so decoding a word is a bit test;
* the model's own assembly spelling, rendered byte-identically to what its
  `-v 0x1` disassembly prints;
* two annotations that are *not* visible in the encoding and are derived from
  the `execute` clauses instead: which `rA` operands carry the architecture's
  "rA or 0" rule, and which instructions are update forms (where `rA = 0` is an
  invalid form);
* the SPR numbers `mfspr`/`mtspr` actually implement, including the 601's
  **dual numbering** (4/5/6 user reads of RTCU/RTCL/DEC, 20/21 supervisor-only
  writes of RTCU/RTCL).

…and a seeded candidate generator that turns that into opcodes.

## Quick start

```python
from generator import encodings

encodings.instructions()                  # 206 mnemonics
encodings.fields("lwzu")                  # operand fields, most significant first

for c in encodings.candidates("add", seed=1, n=100):
    c.opcode        # int  — the 32-bit word
    c.asm           # str  — 'addo. r5,r3,r4', the model's own spelling
    c.tags          # frozenset — routing tags (see below)
    c.fields        # dict — the raw field values that built it

# invalid forms, for the model-choice/ tier only
from generator.encodings import MODEL_CHOICE
list(encodings.candidates("cmp", seed=1, tiers=(MODEL_CHOICE,)))
```

Lower-level access to the table:

```python
from generator.encodings import table
t = table.load()
inst = t["lwz"]
inst.format                     # 'D'
inst.fields                     # [Field(rD:gpr manual 6-10), ...]
inst.ra_or_zero                 # ['rA']
inst.encode({"rD": 6, "rA": 0, "d": 0x100})   # 0x80C00100
inst.disassemble_word(0x80C00100)             # 'lwz r6,0x100(r0)'
t.decode_word(0x7CA32215).mnemonic            # 'add'
table.spr_field(8), table.spr_number(0x100)   # 256, 8   (the halves swap)
```

### Tags

Two are load-bearing; the generator core should route on these alone.

| Tag | Meaning |
|---|---|
| `tier:normative` | Architecturally defined form. Safe for `smoke/` and `full/`. |
| `tier:model-choice` | An **invalid form**. The invalid-form divergence in spec/FORMAT.md: the model traps where the manual says *boundedly undefined*, so these must go to `model-choice/` and must never be treated as normative. |

The rest are informative:

| Tag | Meaning |
|---|---|
| `phase:corner` / `phase:flags` / `phase:exhaustive` / `phase:random` / `phase:invalid` | how the candidate was chosen |
| `corner:<field>` | which field the corner sweep was walking |
| `ra0` | an rA-or-0 operand is `r0` — the literal-zero corner |
| `timing` | names RTCU/RTCL/DEC (the hidden- and timing-state rules in spec/FORMAT.md, `"timing": true`) |
| `spr:<n>` | the architectural SPR number named |
| `decodes:illegal` | this model says the word does not decode to the intended instruction at all |
| `invalid:reserved`, `invalid:reserved@<hi>-<lo>`, `invalid:reserved-all`, `invalid:bo`, `invalid:l-bit`, `invalid:spr`, `invalid:sc-lo`, `invalid:update-ra0`, `invalid:update-ra-eq-rd`, `invalid:reserved-operand` | *why* a candidate is model-choice |

### Determinism

Same `(mnemonic, seed, n, tiers)` ⇒ same candidates, in the same order, on any
machine and any Python 3 build. Every random draw comes from a
`random.Random` seeded with a string derived from those inputs — never global
state, never `hash()`. A shorter request is a strict prefix of a longer one at
the same seed.

### Generation phases

Candidates are produced in a fixed order, deduplicated by opcode:

1. **corner sweep** — every field walked through its architecturally
   interesting values (register indices including `0` and `31`; immediates at
   both sides of every sign boundary; all 17 legal `BO` encodings; every
   implemented SPR number; all shift/mask endpoints), with the other fields
   taking seeded-random legal values;
2. **flag cross-product** — every combination of the `Rc`/`OE`/`AA`/`LK` bits;
3. **exhaustive** — if the caller asked for at least as many candidates as the
   instruction has legal encodings, and that number is ≤ 4096, the whole space
   is walked instead of sampled (`sync` has exactly one encoding; `mfcr` has 32;
   `bclr` has 1088);
4. **constrained random** — every field independently drawn from its legal
   domain, with corner values over-weighted;
5. **invalid forms** — only when `MODEL_CHOICE` is requested, always tagged.

---

## How the extraction works

`extract.py` parses the pinned submodule and writes `tables/encodings.json`.
Nothing in that file is hand-maintained.

| What | Source in `powerpc-sail/model/` |
|---|---|
| bit layout, fixed bits, `mask`/`match` | `mapping clause encdec` in `ppc_insts_{int,loadstore,branch,fp,system,cache}.sail` and `cores/p601/p601_insts_power.sail` |
| mnemonic, asm rendering template | `mapping clause assembly` in `ppc_assembly.sail`, `cores/p601/p601_assembly.sail`, plus the helper mappings (`reg_name`, `rc_dot`, `fma_mn`, …) they apply |
| "rA or 0", update forms | `function clause execute` bodies (`gpr_or_zero`, `ea_d`/`ea_x` vs `ea_du`/`ea_xu`) |
| implemented SPR numbers | `function clause read_spr` / `write_spr` in `ppc_sprs.sail`, `cores/p601/p601_sprs.sail` |

`sailparse.py` is a small purpose-built parser, not a general Sail parser. It
understands exactly the four shapes above, and **fails loudly on anything
else** — a new clause shape, an unknown field type, a bit pattern that does not
add up to 32 bits, or a field name with no entry in `fieldkinds.FIELD_KINDS`
all raise rather than being skipped or guessed. Adding a field name is a
one-line reviewable change; silently mistyping one would poison every vector
generated from it.

Two conventions worth knowing:

* **Bit numbering.** Sail numbers `bits(32)` with 31 as the MSB; the MPC601UM
  numbers the same word with 0 as the MSB. Every field and fixed span in the
  table carries both (`sail_hi`/`sail_lo`, `manual_hi`/`manual_lo`).
* **Fixed-bit roles.** A literal spanning manual bits 0–5 is the primary
  opcode; a literal ending at manual bit 30 is the extended opcode; a single
  literal bit at manual 31 is a pinned `Rc` position (`stwcx.` pins it to 1);
  anything else is a **reserved** field the model requires to be zero. The
  reserved spans are what the invalid-form generator drives to 1.

### One AST node, several encodings

The model has **187 AST constructors** — 186 instructions plus the `ILLEGAL`
decoder fallback — but **206 `encdec` clauses**, because several constructors
carry a boolean that selects between two encodings: `LFS(…, false/true)` is
`lfs`/`lfsu`, `FADD(…, false/true)` is `fadd`/`fadds`, `FCTIW` is
`fctiw`/`fctiwz`, and `FMADD` covers all eight of
`fmadd`/`fmadds`/`fmsub`/`fmsubs`/`fnmadd`/`fnmadds`/`fnmsub`/`fnmsubs`.

This module is keyed by **mnemonic**, one entry per `encdec` clause, so it has
206 entries covering all 186 constructors. The mnemonic key is the spelling
with all suffix bits zero: `add` covers `add`/`addo`/`add.`/`addo.`, `bc`
covers `bc`/`bca`/`bcl`/`bcla`.

---

## Verifying it

Three independent checks, all runnable:

```bash
# 1. structural self-check + regeneration (no emulator needed)
python3 -m generator.encodings.extract            # rebuild the table
python3 -m generator.encodings.extract --check    # CI: is the table stale?

# 2. the test suite
python3 -m unittest discover -s generator/encodings/tests -t .

# 3. cross-validation against the real decoder (needs the built emulator)
export PATH=/opt/sail/bin:$PATH
make -C powerpc-sail emulator
python3 -m generator.encodings.validate           # a sample of everything
python3 -m generator.encodings.validate -n 250    # a deep sweep
```

**The self-check** (run automatically by `extract`, and as a test) proves, for
every instruction, that the fields and fixed bits tile all 32 bits exactly once
with no overlap; that `mask`/`match` agree with the fixed bits; that a word
built from arbitrary field values still satisfies the fixed pattern and decodes
back to exactly those values; and that no two instructions' fixed patterns can
claim the same word.

**The cross-validation** is the one that matters. It feeds each generated
opcode to the built emulator, which fetches it, runs it through the *model's*
`encdec`, and prints the `assembly` mapping's spelling. The check is two-sided:

* a **normative** candidate must disassemble to exactly the string this module
  rendered — same mnemonic, same operands, same formatting;
* a candidate that drives reserved bits to 1 must disassemble to `.long 0x…`,
  i.e. the model really does refuse it. That is the invalid-form divergence in spec/FORMAT.md *observed* rather
  than assumed, and it is why those candidates are tagged `model-choice`.

## Coverage report

```bash
python3 -m generator.encodings.report              # summary
python3 -m generator.encodings.report --per-insn   # one line per instruction
python3 -m generator.encodings.report --json       # machine readable
```

---

## Regenerating when the submodule pointer moves

This matters: the tables must be **regenerable, not hand-maintained**.

```bash
git -C powerpc-sail checkout <new-commit>
python3 -m generator.encodings.extract
python3 -m unittest discover -s generator/encodings/tests -t .
python3 -m generator.encodings.validate -n 250
git add generator/encodings/tables/encodings.json
```

`extract --check` belongs in CI next to the existing submodule-hygiene checks
(CI item 4): it fails if the committed table no longer matches the submodule.
The table records the model commit it came from, and whether any of the source
files it reads were locally modified at extraction time — deliberately narrower
than "is the submodule dirty", so unrelated work in the submodule does not make
this table look stale.

If the model grows a construct the parser does not know, extraction **fails**.
That is the intended behaviour. Fix `sailparse.py` or add the field name to
`fieldkinds.py`; do not paper over it.

---

## Files

| File | Role |
|---|---|
| `__init__.py` | public API (`instructions`, `fields`, `candidates`, `load`, …) |
| `sailparse.py` | the Sail subset parser — clause extraction, bit patterns, assembly expressions, helper mappings, SPR clauses |
| `fieldkinds.py` | field-name → semantic-kind registry; the BO validity table; strict, no defaults |
| `extract.py` | builds `tables/encodings.json`; runs the structural self-check |
| `asmtext.py` | renders the model's `assembly` mapping from a compiled template |
| `table.py` | `EncodingTable` / `Instruction` / `Field`; encode, decode, match, disassemble; the SPR field swizzle |
| `generate.py` | seeded candidate generation, corner sets, invalid-form variants, tags |
| `validate.py` | cross-validation against `powerpc-sail/build/ppc_p601` |
| `report.py` | coverage report |
| `tables/encodings.json` | the generated table (derived; do not edit) |
| `tests/` | `unittest` suite |

---

## Limitations — read these

1. **The table is a claim about the model, not about silicon.** It is derived
   from `encdec` and cross-checked against the emulator's decoder. If the model
   decodes something the 601 does not, this module reproduces the model
   faithfully. That is the intended contract (the honest-framing rule in README.md), but it is worth
   stating.

2. **Format classes are descriptive metadata.** `format` is inferred from the
   shape of the encoding, not read from the model (the model does not record
   it). `mfcr` is special-cased to `XFX` to match the manual. Nothing in
   generation depends on `format`; do not build correctness on it.

3. **`INVALID_WHEN_SET` and the invalid-value sets are judgements, not
   derivations.** Which BO encodings are invalid, that `cmp`'s `L` bit must be
   0 on a 32-bit implementation, that `mcrf`'s bit 31 is reserved despite the
   model decoding it as `LK`, and which SPR numbers to probe as unimplemented —
   these come from the manual and from the model's own comments, and are cited
   in the source where they are declared. They are small, explicit, and
   reviewable, but they are not mechanically extracted the way the bit layout
   is.

4. **Operand-*value* invalid forms are out of scope here.** The brief mentions
   "invalid BSM values for BATs" as an invalid-form variant; a BAT block-size
   mask is a *register value*, not an opcode field, so it belongs to
   `generator/values/` and the generator core. What this module contributes to
   that case is the `mtspr`/`mfspr` SPR-number side (528–535 are the BATs).
   Likewise, the register-overlap invalid forms of `lswx`/`stswx`/`lscbx`
   depend on `XER[BC]` at run time, not on the encoding, and are not generated
   here.

5. **Branch displacements are generated as raw field values.** `li` and `bd`
   are word offsets; whether the resulting target lands inside the test memory
   window (DECISIONS D7: `0x0010_0000` + 64 KiB) is the generator core's
   business, because it depends on the `CIA` the vector is placed at. This
   module deliberately does not know about the memory window.

6. **The `asm` string is the model's spelling, not GNU `as` syntax.** Immediates
   are hex, operand order follows the encoding for the X-form logicals, and
   invalid forms the model decodes but the assembler will not accept get
   model-specific spellings (`mcrfl`, `cmp cr0,1,r3,r4`, `sc 0x0`). See the
   header comment of `ppc_assembly.sail`. Vectors should carry this string
   because it is what the model prints; do not expect to feed it to an
   assembler.

7. **`n` is capped at the instruction's legal encoding space.** Asking for 1000
   candidates of `sync` yields one, because `sync` has exactly one encoding.
   Callers that need a fixed count per instruction must handle the short
   streams — `sync`, `isync`, `eieio`, `rfi` have 1 encoding each, `mcrxr` has
   8, `mfcr` and `tlbie` 32.
