# powerpc-test vector format specification

**Format version 1.0. Status: normative.**

This document specifies the on-disk format of powerpc-test vector files.
Runner-side semantics — the three output categories, the randomization
envelope, conformance requirements — live in [RUNNING.md](RUNNING.md). The
machine-readable schema is [vector.schema.json](vector.schema.json); a
dependency-free structural validator is [validate.py](validate.py), which
implements every rule in this document, including the ones JSON Schema cannot
express. Worked examples — four valid files and four deliberately invalid ones
— are in [examples/](examples/); `python3 spec/validate.py --selftest` checks
that the validator accepts and rejects them correctly. Where this prose is
ambiguous, the behavior of the reference runner (`/runners/reference/`)
governs, and the ambiguity must then be fixed here.

The format stays deliberately close to the SingleStepTests JSON shape —
per-instruction files, `initial`/`final` state objects — because emulator
authors already have loaders and mental models for it.

The canonical vocabulary (JSON keys, flat element names, bit tables) is fixed
by [`/docs/DECISIONS.md`](../docs/DECISIONS.md) §3 and reproduced here for
convenience. Where the two ever disagree, DECISIONS.md §3 wins and this file
is the bug.

Every claim about 601 behavior in this document was verified against
powerpc-sail commit `676ef93417949b8220924866d803f5f2c3d6390a`
(`model/ppc_regs.sail`, `model/ppc_exceptions.sail`, `model/ppc_mem.sail`,
`model/ppc_mmu.sail`, `model/ppc_step.sail`, `model/ppc_insts_*.sail`,
`model/cores/p601/*.sail`). Divergences between the model and MPC601UM are
listed in §12.

---

## 1. File organization

### 1.1 One file per instruction

A vector file holds the vectors for exactly one **instruction**, where an
instruction means one `encdec` clause family of the model — one operation with
one base mnemonic. The base mnemonic is the mnemonic the model's `assembly`
mapping produces with the *modifier* suffix bits cleared:

| Suffix | Source | Merged into the base file? |
|---|---|---|
| `.` from `rc_dot` (Rc=1) | `model/ppc_assembly.sail` | yes |
| `o` from `oe_mn` (OE=1) | `model/ppc_assembly.sail` | yes |
| `a` from `aa_mn` (AA=1) | `model/ppc_assembly.sail` | yes |
| `l` from `lk_mn` (LK=1) | `model/ppc_assembly.sail` | yes |
| `u` from `u_mn`, `s` from `s_mn`, `z` from `z_mn`, and the `fmadd`/`fmsub`/`fnmadd`/`fnmsub` selection | `model/ppc_assembly.sail` | **no** — distinct instruction, distinct file |

So `add.json.gz` carries `add`, `add.`, `addo` and `addo.` vectors, and
`bc.json.gz` carries `bc`, `bca`, `bcl` and `bcla`; but `fmadd`, `fmadds`,
`fmsub`, `fmsubs`, `fnmadd`, `fnmadds`, `fnmsub`, `fnmsubs`, `lfs`, `lfsu`,
`fctiw` and `fctiwz` each get their own file. Rc/OE/AA/LK are instruction
*fields*, not different operations; every vector carries its exact `opcode` and
`asm`, so nothing is lost by merging them.

This yields roughly 200 files per tier (208 `encdec` clauses at the pinned
commit, minus the clauses that differ only in a field's bit pattern). The
brief's estimate of "~187 files" was derived from the 187-instruction count and
is superseded by this rule.

### 1.2 Filename escaping

The file name is the base mnemonic, escaped, plus `.json.gz`:

- Every character outside `[a-z0-9]` MUST be escaped. In the 601 instruction
  set the only such character is a trailing `.`, which MUST be written `_dot`.
- The `*q` shifts and the other POWER holdovers need no escaping at all —
  `sliq`, `slliq`, `sllq`, `slq`, `sraiq`, `sraq`, `sre`, `srea`, `sreq`,
  `sriq`, `srliq`, `srlq`, `srq`, `sle`, `sleq`, `maskg`, `maskir`, `rrib`,
  `rlmi`, `lscbx`, `clcs`, `doz`, `dozi`, `abs`, `nabs`, `div`, `divs`, `mul`
  are already `[a-z0-9]+`. Their Rc forms (`sliq.`, `abs.`, ...) merge into the
  base file per §1.1 and so never reach the filename.

The complete list of escaped names in the 601 set — the four mnemonics whose
trailing `.` is part of the opcode rather than an Rc suffix:

| Base mnemonic | File name | Note |
|---|---|---|
| `addic.` | `addic_dot.json.gz` | distinct primary opcode 13 from `addic` (12) |
| `andi.` | `andi_dot.json.gz` | primary opcode 28 |
| `andis.` | `andis_dot.json.gz` | primary opcode 29 |
| `stwcx.` | `stwcx_dot.json.gz` | X-form, XO=150, bit 31 = 1 |

`addic.json.gz` and `addic_dot.json.gz` are therefore two different files for
two different instructions. Consumers MUST NOT infer the mnemonic from the file
name; the authoritative mnemonic is `provenance.instruction`, which holds the
unescaped string (`"addic."`).

### 1.3 Top-level structure

Each file is a **single JSON object**, not a bare array — header and vectors
travel together, so a file can never be separated from its provenance:

```json
{
  "format": "1.0",
  "provenance": { ... },
  "vectors": [ ... ]
}
```

`format`, `provenance` and `vectors` are all REQUIRED, and no other top-level
key is permitted (§10 governs how that changes across versions).

### 1.4 Encoding and packaging

- Text encoding MUST be UTF-8 with **no** byte-order mark. In practice the
  format is pure ASCII; the UTF-8 statement exists so that a free-text `name`
  or a provenance string with a non-ASCII character is unambiguous.
- Line endings MUST be LF (`0x0A`). The file MUST end with a single LF.
- Released files MUST be gzip-compressed with **compression level 9**
  (`gzip -9`, `zlib.compress(..., 9)`), and MUST use the `.json.gz` extension.
  Uncompressed `.json` files are permitted for in-tree hand-written vectors and
  for tooling input; a conforming runner SHOULD accept both.
- Emitters SHOULD lay the file out as: the `format` and `provenance` keys
  pretty-printed, then `"vectors": [` , then **one vector object per line**,
  compactly encoded, then `]`. This is not required for correctness, but it is
  what makes the CI model-bump review (CI item 3) produce a readable
  `zdiff`, and it keeps a multi-megabyte file greppable.
- There MUST be no trailing whitespace on any line.

### 1.5 Tiers and directory layout

Tiers are separate directory trees; a tier never mixes with another in one
directory:

```
vectors/
├── smoke/            # minimized coverage-closure set; in-tree; CI runs it
├── full/             # SingleStepTests scale; GitHub Releases only
├── mmu/              # translation-on family (the mmu/ family design); later milestone
└── model-choice/     # NON-NORMATIVE (§9); informative only
```

`provenance.tier` MUST equal the directory name. Only `smoke/` is committed to
git; `full/` and larger tiers ship as release assets (the repository layout in README.md).

---

## 2. Value encoding

All scalar state values are **hexadecimal strings**. JSON numbers are not used
for state, because a 64-bit FPR value does not survive a double-precision
round-trip in most JSON readers.

Emitted values MUST satisfy all of:

1. Prefix `0x` exactly, lower-case `x`.
2. Hex digits **upper-case** `0-9A-F`.
3. Zero-padded to the element's full width in hex digits, which is
   `ceil(bits / 4)`. A 32-bit register is 8 digits (`"0x0000000C"`, never
   `"0xC"`); a 64-bit FPR is 16 digits; a 4-bit CR field is 1 digit; a 5-bit
   `fpscr.fprf` is 2 digits.
4. No underscores, and no other separators.
5. Within the field's range: a 7-bit field is 2 digits but MUST NOT exceed
   `0x7F`.

Readers MUST be more tolerant than writers. A conforming reader MUST accept
lower-case hex digits and MUST accept `_` as an ignorable separator anywhere
after the `0x` prefix (`"0x0000_000C"`). Readers MUST NOT accept a missing
`0x`, a value wider than the element, or a value out of the field's range.

Memory byte strings (`mem[].bytes`) are the one exception to the `0x` rule:
they are a bare even-length run of upper-case hex digit pairs, one pair per
byte, in ascending address order — `"DEADBEEF"` is four bytes with `0xDE` at
the lowest address. Same reader tolerances apply (lower case, `_` ignorable).

Booleans (`reservation.valid`, the `flags` members) are JSON booleans, not
strings.

---

## 3. The state-element table

`initial` and `final` are objects drawn from the closed vocabulary below. This
is DECISIONS.md §3.1 verbatim, with semantics and provenance added. **No other
key is permitted in a state object**, and the schema enforces that — a typo
such as `"gpr3"` at the top level, or `"xer": {"carry": ...}`, is a validation
error rather than a silently ignored input.

| Key | Shape | Width | Model source | Semantics |
|---|---|---|---|---|
| `cia` | hex string | 32 | `CIA` (`ppc_regs.sail`) | Address of the instruction under test. **`initial` only** (§4.2). |
| `nia` | hex string | 32 | `NIA` | Address of the next instruction after the step: `cia+4`, a branch target, or an exception vector. **`final` only** (§4.2). |
| `gpr` | object, keys `"0"`–`"31"` | 32 | `GPRs` | General-purpose registers. |
| `fpr` | object, keys `"0"`–`"31"` | 64 | `FPRs` | Floating-point registers, as a raw 64-bit IEEE-754 double image, never as a JSON number. |
| `cr` | object, keys `"0"`–`"7"` | 4 | `CR` | Condition register **by field**. Within a field the manual's bit order is preserved: bit 3 = LT, 2 = GT, 1 = EQ, 0 = SO. `"0x4"` is GT set. CR field *n* occupies `CR` bits `31-4n .. 28-4n` (sail numbering). |
| `xer` | object, named fields | — | `Xer` bitfield | `so`, `ov`, `ca` (1 bit each); `cmpb` (8); `bc` (7). See §3.2. |
| `fpscr` | object, named fields | — | `Fpscr` bitfield | See §3.3. |
| `lr` | hex string | 32 | `LR` | Link register (SPR 8). |
| `ctr` | hex string | 32 | `CTR` | Count register (SPR 9). |
| `msr` | hex string | 32 | `Msr` bitfield | Machine state register. **REQUIRED in `initial` on every vector** (§4.2). Never randomizable. Bits outside `msr_implemented = 0x0000FD70` MUST be zero. |
| `srr0` | hex string | 32 | `SRR0` (SPR 26) | Saved instruction address. |
| `srr1` | hex string | 32 | `SRR1` (SPR 27) | Saved status. |
| `dar` | hex string | 32 | `DAR` (SPR 19) | Faulting data address. |
| `dsisr` | hex string | 32 | `DSISR` (SPR 18) | Data-fault status. |
| `sprg` | object, keys `"0"`–`"3"` | 32 | `SPRG0`–`SPRG3` (SPRs 272–275) | OS scratch. |
| `dec` | hex string | 32 | `DEC` (SPR 22; 601 also reads it as SPR 6) | Decrementer. Only the top 25 bits exist (`dec_implemented = 0xFFFFFF80`); the low 7 read as zero. `flags.timing` vectors only (§4.9). |
| `rtcu` | hex string | 32 | `RTCU` (SPR 4 read / 20 write) | RTC seconds. `flags.timing` vectors only. |
| `rtcl` | hex string | 32 | `RTCL` (SPR 5 read / 21 write) | RTC nanoseconds within the second; only manual bits 2–24 exist (`rtcl_implemented = 0x3FFFFF80`). `flags.timing` vectors only. |
| `sdr1` | hex string | 32 | `Sdr1` bitfield (SPR 25) | Page-table base/mask. Core family: held at `0x00000000` (§7.3). |
| `ear` | hex string | 32 | `Ear` bitfield (SPR 282) | External access register; `EAR[E]` (bit 31 sail) gates `eciwx`/`ecowx`. |
| `sr` | object, keys `"0"`–`"15"` | 32 | `SRs` | Segment registers. **Read by every data access even with `MSR[DT]=0`** — see §7.3 and §12.7. |
| `batu` | object, keys `"0"`–`"3"` | 32 | `BATU` | 601 BAT upper halves (SPRs 528, 530, 532, 534). Unified I/D BATs; 601-specific layout (`P601_BatU`). |
| `batl` | object, keys `"0"`–`"3"` | 32 | `BATL` | 601 BAT lower halves (SPRs 529, 531, 533, 535). The valid bit `V` lives here, not in the upper half (`P601_BatL`, manual bit 25). |
| `mq` | hex string | 32 | `MQ` (SPR 0) | POWER multiply/divide/long-shift extension register. 601 only. |
| `hid0` | hex string | 32 | `P601_Hid0` (SPR 1008) | Checkstop enables plus `LM` (manual bit 28, sail 3) = little-endian mode. Core family: `LM` MUST be 0. |
| `hid1` | hex string | 32 | `P601_Hid1` (SPR 1009) | Run mode `M` and response `RM`. An instruction breakpoint fires only when `RM = 0b10`. |
| `iabr` | hex string | 32 | `P601_Iabr` (SPR 1010, HID2) | Instruction address breakpoint; `CEA` is the address with the low 2 bits ignored. |
| `dabr` | hex string | 32 | `P601_Dabr` (SPR 1013, HID5) | Data address breakpoint; `SA` = 00 disabled, 01 loads, 10 stores, 11 both. |
| `pir` | hex string | 32 | `PIR` (SPR 1023, HID15) | 4-bit processor ID tag. |
| `reservation` | `{"valid": <bool>}` | — | `reservation_valid` (`ppc_mem.sail`) | The `lwarx`/`stwcx.` reservation. **No `addr` key in v1** — see §3.4. |
| `mem` | array of `{"addr": hex32, "bytes": hex}` | — | flat physical memory | Byte-granular, **physical** addresses. See §3.5. |

### 3.1 Flat element names

`reads`, `writes` and `undefined` name state elements with the flat vocabulary
of DECISIONS.md §3.2:

```
gpr0 … gpr31          fpr0 … fpr31          cr0 … cr7
xer.so  xer.ov  xer.ca  xer.cmpb  xer.bc
fpscr.<field>         (field names from §3.3)
cia  nia  lr  ctr  msr  srr0  srr1  dar  dsisr
sprg0 … sprg3         dec  rtcu  rtcl       sdr1  ear
sr0 … sr15            batu0 … batu3         batl0 … batl3
mq  hid0  hid1  iabr  dabr  pir             reservation
mem:0xADDR+N          (N = width in bytes, decimal)
```

`mem:0xADDR+N` names a byte range: `0xADDR` is an 8-digit upper-case hex
address with the `0x` prefix, `N` is a decimal byte count ≥ 1 — e.g.
`mem:0x00100010+4`. This is the only flat name that carries a parameter.

The list is closed. A name not in it is a validation error.

### 3.2 XER fields

From the `Xer` bitfield in `model/ppc_regs.sail` (sail bit numbers; the
manual's big-endian number is `31 - sail`):

| Name | Sail bits | Width | Manual bits | Meaning |
|---|---|---|---|---|
| `so` | 31 | 1 | 0 | Summary overflow (sticky) |
| `ov` | 30 | 1 | 1 | Overflow |
| `ca` | 29 | 1 | 2 | Carry |
| `cmpb` | 15..8 | 8 | 16–23 | `lscbx` compare byte (601/POWER only) |
| `bc` | 6..0 | 7 | 25–31 | Byte count for `lswx`/`stswx`/`lscbx` |

XER bits 28..16 and 7 (manual 3–15 and 24) are reserved and are never listed.

### 3.3 FPSCR fields

From the `Fpscr` bitfield in `model/ppc_regs.sail`:

| Name | Sail bits | Width | Manual bits |
|---|---|---|---|
| `fx` | 31 | 1 | 0 |
| `fex` | 30 | 1 | 1 |
| `vx` | 29 | 1 | 2 |
| `ox` | 28 | 1 | 3 |
| `ux` | 27 | 1 | 4 |
| `zx` | 26 | 1 | 5 |
| `xx` | 25 | 1 | 6 |
| `vxsnan` | 24 | 1 | 7 |
| `vxisi` | 23 | 1 | 8 |
| `vxidi` | 22 | 1 | 9 |
| `vxzdz` | 21 | 1 | 10 |
| `vximz` | 20 | 1 | 11 |
| `vxvc` | 19 | 1 | 12 |
| `fr` | 18 | 1 | 13 |
| `fi` | 17 | 1 | 14 |
| `fprf` | 16..12 | 5 | 15–19 |
| `vxsoft` | 10 | 1 | 21 | *(post-601 cores only)* |
| `vxsqrt` | 9 | 1 | 22 | *(post-601 cores only)* |
| `vxcvi` | 8 | 1 | 23 |
| `ve` | 7 | 1 | 24 |
| `oe` | 6 | 1 | 25 |
| `ue` | 5 | 1 | 26 |
| `ze` | 4 | 1 | 27 |
| `xe` | 3 | 1 | 28 |
| `ni` | 2 | 1 | 29 | *(post-601 cores only)* |
| `rn` | 1..0 | 2 | 30–31 |

`fpcc` is **not** a field name in this format. The model declares `FPCC` as
sail bits 15..12, which is a sub-range of `FPRF` (16..12) — the same storage
under two names. Vectors MUST use `fprf` only; `fpcc` is `fprf[3:0]`. Listing
both would create two ways to state the same fact and two ways to disagree.

`vxsoft`, `vxsqrt` and `ni` (sail bits 10, 9 and 2; manual 21, 22 and 29)
are per-core names: the 601 does not implement them (MPC601UM Table 2-1) and
they MUST NOT appear in a p601 vector under any name, while every later core
does (MPCFPE32B Table 2-4; `core_fpscr_implemented` in the model) and their
vectors list them like any other field. `vxsoft` and `vxsqrt` are ordinary
sticky invalid-operation bits there — VX summarizes them, and their 0→1
transitions set FX. `ni` is the non-IEEE mode enable, which the model carries
as state only: the mode's semantics (flushing denormalized results) are not
modelled, so `ni` is not runner-randomizable and vectors pin it.

### 3.4 The reservation has no address in v1

`initial.reservation` and `final.reservation` are `{"valid": <bool>}` and
nothing else. There is no `addr` key, and emitting one is a validation error.

The reason is architectural, not a modelling shortcut. `model/ppc_mem.sail`
quotes MPC601UM §3.5.7: on the 601 the conditional store "is performed based
upon the existence of a reservation established by the preceding `lwarx`
**regardless of whether the address generated by the `lwarx` matches that
generated by the `stwcx.`**". The reserved address exists only so that another
bus master can cancel the reservation by writing inside the 32-byte granule.
A single-instruction vector on a single processor therefore has **no
experiment that can observe the reserved address**: any value of it produces
identical behavior. Carrying it would be an unfalsifiable field, and a runner
that dutifully compared it would fail correct emulators that track the
reservation differently.

A future multiprocessor family may add `reservation.addr`; §10's minor-version
rule covers that. v1 emitters MUST NOT emit it and v1 readers MUST reject it.

Absence rule: `reservation` absent from `initial` means **`valid = false`**,
not "any value" (§7.4). Absent from `final` means unchanged, as for every other
element.

### 3.5 Memory

`mem` is an array of `{"addr", "bytes"}` entries.

- `addr` is a **physical** address. In the core family translation is off
  (`MSR[IT] = MSR[DT] = 0`), so effective and physical addresses coincide. In
  the `mmu/` family they do not, and `mem` remains physical (§11).
- `bytes` is byte-granular with no alignment or length requirement beyond
  being a non-empty even-length hex string.
- Entries within one `mem` array MUST NOT overlap. They SHOULD be sorted by
  ascending `addr`; readers MUST NOT rely on the ordering.
- Every byte of every `initial.mem` and `final.mem` entry MUST lie inside the
  test memory window (§7).
- `initial.mem` MUST NOT cover any byte in `[cia, cia+4)` — those four bytes
  are the opcode and are placed by the runner (§5).
- `final.mem` MAY cover `[cia, cia+4)`: a store into the instruction's own
  bytes is a legitimate outcome and the format must be able to express it.

---

## 4. The per-vector object

```json
{
  "name": "add. 0007",
  "opcode": "0x7CA32215",
  "asm": "add. r5,r3,r4",
  "initial": {
    "cia": "0x00100000",
    "msr": "0x00000000",
    "gpr": { "3": "0x00000005", "4": "0x00000007" },
    "xer": { "so": "0x0" }
  },
  "final": {
    "nia": "0x00100004",
    "gpr": { "5": "0x0000000C" },
    "cr":  { "0": "0x4" }
  },
  "reads":     ["cia", "gpr3", "gpr4", "xer.so"],
  "writes":    ["nia", "gpr5", "cr0"],
  "undefined": [],
  "accesses":  [],
  "exception": null,
  "flags":     { "timing": false }
}
```

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | string | yes | Human-readable identifier, unique within the file. Used verbatim in runner reports. No structure is imposed; the generator's convention is `"<asm-mnemonic> <4-digit index>"`. |
| `opcode` | hex string, 32 bits | yes | The instruction word. The runner places these 4 bytes at `initial.cia` (§5). |
| `asm` | string | SHOULD | Disassembly, as produced by the model's `assembly` mapping: mnemonic, one space, comma-separated operands with no spaces, memory operands as `d(rA)`, immediates in hex. Purely informative. |
| `initial` | state object (§3) | yes | Sparse input state. MUST contain `cia` and `msr`. MUST NOT contain `nia`. |
| `final` | state object (§3) | yes | Sparse output state. MUST contain `nia`. MUST NOT contain `cia`. |
| `reads` | array of flat names (§3.1) | SHOULD | The read-set observed during generation. **Informative** (§4.4). No duplicates. |
| `writes` | array of flat names | SHOULD | The write-set observed during generation. **Informative** (§4.4). No duplicates. |
| `undefined` | array of flat names | yes | Output category 3 (§6): locations written with an architecturally undefined value. MAY be empty; MUST be present. |
| `accesses` | array of access objects (§4.5) | no | Unordered data-memory transactions. Informative. |
| `exception` | exception object (§4.6) or `null` | yes | The exception the instruction took, or `null`. Explicit `null` is required; an absent key is a validation error. |
| `flags` | object (§4.9) | yes | At minimum `{"timing": <bool>}`. |

No other key is permitted in a vector object.

### 4.1 Sparseness

`initial` lists only the state the instruction's result depends on. Omission is
a **universally quantified claim** (the sparseness contract), stated precisely in §6.1.

### 4.2 `cia` and `nia`

`cia` is an `initial`-only key; `nia` is a `final`-only key. This is a
normative asymmetry and it is deliberate:

- **`initial.nia` would be meaningless.** `step()` in `model/ppc_step.sail`
  begins with `CIA = NIA; NIA = CIA + 4`, so the pre-step `NIA` is consumed
  as the fetch pointer and cannot influence the instruction's semantics. A
  harness sets it to `cia`; a vector must not restate it.
- **`final.cia` would be tautological.** After the step, `CIA` holds the
  address of the instruction that was executed — i.e. exactly `initial.cia`.
  Listing it adds nothing and invites disagreement with emulators that keep a
  single program counter.

A runner whose emulator has one program counter therefore sets `PC =
initial.cia` before the step and compares `PC` against `final.nia` after it.
`cia` MAY appear in `reads` (almost every instruction derives `nia` from it,
and every exception derives `srr0` from it). `nia` normally appears in
`writes`.

### 4.3 `opcode`

`opcode` is the big-endian 32-bit instruction word, e.g. `"0x7CA32215"`. The
byte at `cia` is `0x7C`, at `cia+1` is `0xA3`, and so on: the 601's
little-endian mode (`HID0[LM]`) is an address munge rather than a byte swap,
and it is excluded from the core family (§7.3), so no endianness question
arises for core vectors.

### 4.4 `reads` and `writes` are informative

The normative content of a vector is `initial`, `final`, `undefined`, and
`exception`. `reads` and `writes` are diagnostic: they record what the
generator's footprint tracing observed, they make a vector reviewable by a
human, and they let a runner produce a better failure message. **A conforming
runner MUST NOT derive pass/fail from `reads` or `writes`.**

Two internal-consistency invariants hold and are checked by `validate.py`:

1. Every element named in `final` or in `undefined` MUST also appear in
   `writes` (when `writes` is present). A value can only be stated as an output
   if it was written.
2. The converse does NOT hold. An element may appear in `writes` without
   appearing in `final`, when it was rewritten with the value it already had —
   `stw` storing bytes identical to those already in memory, or `CR0` being
   set to the value it already held.

`reads` is a safe over-approximation by construction (the sparseness contract): a traced
read whose value did not matter only makes the vector larger, never wrong.

### 4.5 `accesses` (decision D3)

Data-memory transactions performed by the instruction, as an **unordered
multiset**:

```json
"accesses": [
  { "kind": "read",  "addr": "0x00100010", "width": 4 },
  { "kind": "write", "addr": "0x00100020", "width": 4 }
]
```

- `kind` is `"read"` or `"write"`. Both keys plus `width` are required.
- `width` is 1, 2, 4 or 8 — the widths the model's `phys_read`/`phys_write`
  accept.
- Duplicates are meaningful and permitted: `dcbz` produces eight
  `{"kind":"write","width":4}` entries covering the 32-byte sector at
  `pa & 0xFFFFFFE0` (`model/ppc_insts_cache.sail`), and a string instruction
  produces one entry per word or byte transferred.
- **Ordering and timing are explicitly out of scope.** The model has no bus
  model, no cache model and no cycle model, so no ordering claim could be
  substantiated. A runner MUST NOT check ordering and MUST NOT infer cycle
  counts. This is the deliberate difference from SingleStepTests' ordered bus
  lists.
- **Instruction fetch is never listed.** The harness reports it as a distinct
  footprint kind (`FF`) which the generator discards for core tiers
  (DECISIONS.md D1/§4.2). The fetch of the 4 opcode bytes at `cia` is implied
  by every vector and stating it would be noise.

`accesses` is informative. It exists so that an emulator author can check their
bus/memory plumbing, and so that a `mmu/`-family vector can show the page-table
reads and R/C-bit writes the walk performed.

### 4.6 The `exception` object

`exception` is `null`, or:

```json
{
  "vector":    "0x00000C00",
  "srr0":      "0x00100004",
  "srr1":      "0x00023000",
  "dar":       null,
  "dsisr":     null,
  "msr_after": "0x00001000"
}
```

| Key | Type | Required | Meaning |
|---|---|---|---|
| `vector` | hex32 | yes | The exception vector address `exception_base() \| offset` (§4.7). |
| `srr0` | hex32 | yes | Value written to SRR0. |
| `srr1` | hex32 | yes | Value written to SRR1. |
| `dar` | hex32 or `null` | yes | Value written to DAR, or `null` if this exception does not write it. |
| `dsisr` | hex32 or `null` | yes | Value written to DSISR, or `null`. |
| `msr_after` | hex32 | yes | MSR after exception entry. |

**The exception object is redundant, not authoritative.** Everything in it is
also present in `final`, and `final` is what a runner compares against. The
object exists so that a human or a filter can see at a glance which exception a
vector expects, without decoding `final.nia`. The following consistency rules
are therefore normative on the *emitter* and are checked by `validate.py`:

- `final.nia` MUST equal `exception.vector`.
- `final.srr0`, `final.srr1` and `final.msr` MUST be present and MUST equal
  `exception.srr0`, `exception.srr1` and `exception.msr_after`.
- If `exception.dar` is non-null, `final.dar` MUST be present and equal.
  Likewise `dsisr`. If either is null, the corresponding `final` key MUST be
  absent (nothing was written, so the untouched rule applies).
- If `initial.reservation.valid` is `true`, then `final.reservation` MUST be
  `{"valid": false}`: `take_exception()` calls `clear_reservation()`
  unconditionally, covering two of MPC601UM §3.5.7's five ways to lose a
  reservation.

Exceptions are **outcomes, not failures** (the exceptions-are-outcomes rule). A vector whose
instruction traps is an ordinary vector; nothing about the comparison changes.

### 4.7 Exception vectors, SRR0, SRR1 and MSR — the verified values

Vector address = `exception_base() | core_exception_vector(e)`, where
`exception_base()` is `0x00000000` when `MSR[EP] = 0` and `0xFFF00000` when
`MSR[EP] = 1` (`model/ppc_exceptions.sail`). The offsets are the 601's, from
`core_exception_vector` in `model/cores/p601/p601_core.sail`:

| Exception | Offset | `MSR[EP]=0` | `MSR[EP]=1` | SRR0 | SRR1 high half (manual bits 0–15) |
|---|---|---|---|---|---|
| Reset (soft) | `0x00100` | `0x00000100` | `0xFFF00100` | `NIA` | `0x0000` |
| Machine check | `0x00200` | `0x00000200` | `0xFFF00200` | `NIA` | `0x0000` |
| Data access (DSI) | `0x00300` | `0x00000300` | `0xFFF00300` | `CIA` | `0x0000` |
| Instruction access (ISI) | `0x00400` | `0x00000400` | `0xFFF00400` | `CIA` | page fault `0x4020`; protection `0x0800`; I/O-segment fetch `0x0000` |
| External | `0x00500` | `0x00000500` | `0xFFF00500` | `NIA` | `0x0000` |
| Alignment | `0x00600` | `0x00000600` | `0xFFF00600` | `CIA` | `0x0000` |
| Program | `0x00700` | `0x00000700` | `0xFFF00700` | `CIA` | FP-enabled `0x0010`; illegal `0x0008`; privileged `0x0004`; trap `0x0002` |
| FP unavailable | `0x00800` | `0x00000800` | `0xFFF00800` | `CIA` | `0x0000` |
| Decrementer | `0x00900` | `0x00000900` | `0xFFF00900` | `NIA` | `0x0000` |
| I/O controller error | `0x00A00` | `0x00000A00` | `0xFFF00A00` | `CIA` | `0x0000` |
| System call (`sc`) | `0x00C00` | `0x00000C00` | `0xFFF00C00` | `CIA + 4` | instruction bits 16–31 (§12.5) |
| Run mode / trace | `0x02000` | `0x00002000` | `0xFFF02000` | IABR: `CIA`; MSR[SE] trace: `NIA` | `0x0000` |

Two 601 particulars that a spec reader must not get wrong:

- **The 601 has no `0x00D00` trace vector and no `0x00E00` FP-assist vector.**
  `MSR[SE]` tracing and the IABR instruction breakpoint both land on the
  **run-mode vector `0x02000`** (`E_Trace` and `E_RunMode` map to the same
  offset in `core_exception_vector`). This is the address to expect, not the
  architecture's `0x00D00`.
- `0x00A00` (I/O controller interface error) is 601-only.

**SRR1** is `srr1_hi @ MSR[15:0]` where `MSR` is the value **before** exception
entry (`take_exception` assigns SRR1 before it modifies MSR). Because every
implemented 601 MSR bit is at sail index ≤ 15
(`msr_implemented = 0x0000FD70`), `MSR[15:0]` is the whole implemented MSR:

```
srr1 = (srr1_hi << 16) | (msr_before & 0x0000FFFF)
```

**MSR after entry.** `take_exception` clears `EE`, `PR`, `FP`, `FE0`, `SE`,
`FE1`, `IT`, `DT`; leaves `EP` alone; and leaves `ME` alone except that a
machine check clears it. Over the implemented set that is exactly:

```
cleared mask  = 0x0000ED30    (EE|PR|FP|FE0|SE|FE1|IT|DT)
msr_after     = msr_before & 0x00001040          (ME and EP survive)
msr_after     = msr_before & 0x00000040          (machine check only: ME also cleared)
```

So for a core-family vector (`EP = 0`), `msr_after` is either `0x00000000` or
`0x00001000`, depending only on whether `ME` was set on input.

**DSISR images.** For a data access exception caused by a translation fault
(`dsisr_of_fault`): page fault `0x40000000` (manual bit 1), protection
`0x08000000` (bit 4), unsupported I/O-segment access `0x04000000` (bit 5),
data-address-breakpoint match `0x00400000` (bit 9); OR `0x02000000` (bit 6)
when the access is a store. `eciwx`/`ecowx` with `EAR[E] = 0` set DSISR to
`0x00100000` (bit 11) directly. For an **alignment** exception, DSISR is the
re-encoding of the excepting instruction defined by MPC601UM Table 5-13, built
by `dsisr_align_image(cur_instr)` — which is why decision D1 places the real
opcode in memory rather than injecting it (§5).

`DAR` is the effective address of the access, **before** any little-endian
munge, for both alignment and data-access exceptions.

### 4.8 `undefined`

`undefined` lists output locations that the instruction *does* write but whose
value the architecture does not define (the three output categories in spec/RUNNING.md category 3). Entries are
flat names (§3.1), at whatever granularity the vocabulary offers: `"mq"`,
`"cr0"`, `"xer.ca"`, `"fpscr.fr"`, `"mem:0x00100010+4"`.

Rules:

- An element MUST NOT appear in both `undefined` and `final`. Stating a value
  and stating that no value is defined are contradictory.
- An element in `undefined` MUST appear in `writes` when `writes` is present.
- `undefined` is per-vector, not per-instruction: whether a result is
  undefined often depends on the operands (an overflowing `divw` leaves its
  quotient undefined; a non-overflowing one does not).

### 4.9 `flags`

```json
"flags": { "timing": false }
```

- `timing` (boolean, REQUIRED). `true` means the vector pins RTC or DEC state
  in `initial` — `dec`, `rtcu` or `rtcl` — and therefore depends on counters
  that free-run on real silicon. Hardware runners MAY skip such vectors
  (RUNNING.md §7). A vector that lists any of `dec`, `rtcu`, `rtcl` in
  `initial` or `final` MUST set `timing` to `true`; `validate.py` checks this.
- `flags` is the format's designated **extension point** and is therefore the
  one object where unknown keys are tolerated: a runner MUST ignore flag keys
  it does not recognize, and adding a flag is a minor-version change (§10).
  Every other object in this format is closed.

---

## 5. Opcode placement (decision D1) — normative

**The 4 opcode bytes are not part of `initial.mem`. The runner places them at
`initial.cia` itself, before executing.**

Concretely, a conforming runner MUST, for each replay:

1. Apply `initial.mem` (and any randomized window bytes) to memory.
2. Write the 4 bytes of `opcode`, most significant first, at `initial.cia`,
   overwriting whatever is there.
3. Set the program counter so that the next instruction fetched is the one at
   `initial.cia`.

Rationale, from DECISIONS.md D1: placing the opcode in memory runs the model's
unmodified `step()` — real fetch, real `cur_instr` latch, real decode — rather
than a special injection path, so a vector asserts what the model actually
does. The `cur_instr` latch is not cosmetic: the alignment exception's DSISR
image is computed from it (`dsisr_align_image`, §4.7). And real 601 silicon
fetches from `CIA` regardless, so this is the only mechanism that serves both
audiences.

The consequence for the format is the redundancy elimination: since every
vector would otherwise carry the same 4 bytes twice, `initial.mem` MUST NOT
cover `[cia, cia+4)` (§3.5), and the fetch access is never listed in
`accesses` (§4.5).

---

## 6. Output semantics and sparseness

### 6.1 The sparseness claim

For a vector V with input state `initial`, opcode `opcode` and outputs
`final` / `undefined`, the claim asserted is:

> **For every** assignment of values to architected state elements not listed
> in `V.initial`, drawn from the randomization envelope for V's family
> (RUNNING.md §3), executing `V.opcode` once at `V.initial.cia` from a machine
> state that agrees with `V.initial` on every listed element produces:
> (a) exactly the values in `V.final` for every element listed there;
> (b) some value, unconstrained, for every element listed in `V.undefined`;
> and (c) the value it already held for **every other** element of architected
> state and every byte of the test memory window.

This is a stronger statement than a full-state vector, and it hands the runner
a free verification lever: randomizing unlisted state and re-checking clause
(c) verifies the write-set at no extra cost. An emulator with a wrong source
register decode or a spurious flag dependency fails almost surely under
randomization, where a fixed-full-state vector could pass by coincidence.

The cost lands on the generator, not the runner: a missed input dependency
makes a correct emulator fail *nondeterministically*. The sparseness contract's two
mechanisms — dynamic footprint tracing and generation-time self-fuzz — exist to
make the read-set mechanical rather than reasoned.

### 6.2 The three output categories in the format

Every element of architected state falls into exactly one category after the
step:

| # | Category | How it appears | Runner obligation |
|---|---|---|---|
| 1 | **Specified** | listed in `final` with a value | MUST equal that value |
| 2 | **Untouched** | listed in neither `final` nor `undefined` | MUST equal the value it held before the step, including a runner-randomized value |
| 3 | **Clobbered-undefined** | listed in `undefined` | MUST NOT check the value; MUST NOT assume it unchanged |

Category 3 is why "unmentioned = unmodified" alone is insufficient, and why the
format has the marker from day one rather than bolted on later: the 68000
SingleStepTests hit exactly this with undefined flag bits.

Granularity follows the vocabulary. A vector that specifies `cr0` and says
nothing about `cr1`–`cr7` places `cr0` in category 1 and the other seven fields
in category 2 — independently. The same holds for individual XER and FPSCR
fields, individual GPRs, and individual memory bytes.

The normative MUST/SHOULD/MAY phrasing of these obligations is in
[RUNNING.md](RUNNING.md); this section describes only how the categories are
represented on disk.

---

## 7. The test memory window

### 7.1 Constants (decision D7)

```
window base   0x00100000
window size   0x00010000     (64 KiB = 16 pages of 4 KiB)
window range  0x00100000 – 0x0010FFFF inclusive
reserved      0x00000000 – 0x00002FFF   exception vectors; never a data target
```

The window is 1 MiB into physical memory, which clears the exception-vector
page and the low-memory residency a bare-metal harness needs on a Power Mac
(RAM starts at physical 0 there). 64 KiB is ample for page-crossing and
segment-adjacent boundary cases.

The window is **generator configuration**, not a constant of the format: it is
recorded in every file's `provenance.mem_window` (§8), and a system that cannot
supply this particular window regenerates with a different one. That is the
escape hatch, deliberately chosen over per-vector relocation, which would
require typing every address-valued field in the format.

### 7.2 Address confinement rules

- **Every address a vector uses is confined to the window**: `initial.cia`,
  every data effective address, every `mem` entry, and every address-derived
  output (`dar`, and `srr0` where it is derived from `cia`).
- `initial.cia` MUST satisfy `base ≤ cia` and `cia + 4 ≤ base + size`, and
  MUST be 4-byte aligned.
- Data accesses MUST NOT target `0x00000000`–`0x00002FFF`. A hardware runner
  installs its exception handlers there; a vector that wrote to that range
  would destroy the harness. Since the window starts at `0x00100000` this is
  automatic, but it remains a normative rule because the window is
  configurable.
- **The one class of address deliberately outside the window is the exception
  vector itself.** `final.nia` for an exception-taking vector is
  `0x00000100`–`0x00002000` (§4.7), which is inside the reserved range — by
  design, because that is where a hardware runner's handlers live. The runner
  compares `final.nia` as a value; it never executes at that address.
- Memory outside the window is not addressable by vectors and MUST NOT be
  randomized by runners (harness code, stack and buffers live there).

### 7.3 Machine-state confinement for the core family

Core vectors (tiers `smoke/` and `full/`) run with:

| Element | Required value | Why |
|---|---|---|
| `MSR[IT]`, `MSR[DT]` | 0 | Translation off (the translation-off rule for core vectors in spec/RUNNING.md). With translation on the input state balloons to BATs, SRs and page tables — that is the `mmu/` family's subject (§11). |
| `MSR[EP]` | 0 for any vector that takes an exception | With `EP=1` the 601 vectors to `0xFFF0_xxxx`, which is ROM on a real Power Mac; no handler can be installed there. `EP=1` exception vectors are model-only and go to `model-choice/` (§9). |
| `HID0[LM]` | 0 | Big-endian. `core_bigendian()` is `HID0[LM] == 0`; little-endian mode is an address munge on the low three address bits (`le_munge`) and changes alignment-fault behavior wholesale. |
| `HID1[RM]` | ≠ `0b10` | An instruction breakpoint fires only when `RM = 0b10` (`core_inst_breakpoint`). Holding it at 0 keeps IABR inert. |
| `DABR[SA]` | `0b00` | Disables the data address breakpoint, which is compared **before translation and independently of `MSR[DT]`** and would otherwise inject spurious DSIs. |
| `sr0`–`sr15` | `T = 0` | See §7.4 — this one is not optional. |

### 7.4 Segment registers are live even with translation off

`translate_addr` in `model/ppc_mmu.sail` checks the segment register's `T` bit
**before** `MSR[DT]` for data accesses (a documented 601 deviation, MPC601UM
§6.5.2.2): an I/O-controller-interface segment translates even with data
translation disabled. `nonforced_io_segment()` — consulted directly by
`lwarx`, `stwcx.`, `lscbx`, `dcbz` and every floating-point load and store — is
likewise unconditional.

Therefore: **`SRs` are read by data accesses in the core family**, and the
value of `sr[ea[31:28]]` can change an instruction from "ordinary access" into
"data access exception with DSISR bit 5" or "alignment exception". This is the
principal reason segment registers are excluded from the randomization envelope
and MUST be held at a defined safe default (`0x00000000`, i.e. `T = 0`) rather
than randomized. RUNNING.md §3.3 states the default table normatively.

### 7.5 A consequence worth stating: alignment exceptions in the core family

`alignment_fault()` in `model/ppc_insts_loadstore.sail` is

```
crosses_256m(ea, n) | (page_mode & four_k) | le_fault | io_fault
```

with `page_mode = (MSR[DT] == 1) & (SR[T] == 0)`, `le_fault` requiring
little-endian mode, and `io_fault` requiring a non-memory-forced I/O segment.
In the core family all three of `page_mode`, `le_fault` and `io_fault` are
false by §7.3. **The only reachable alignment exception in the core family is a
256 MB boundary crossing**, and `crosses_256m` fires only for an access whose
`ea[27:0] + width > 0x10000000`.

The default window (`0x00100000`–`0x0010FFFF`) contains no 256 MB boundary, so
**no core-tier vector generated inside the default window can take an alignment
exception**. Generating alignment-exception vectors requires one of:

1. an `mmu/`-family vector (`MSR[DT] = 1`, 4 KiB crossing) — the ordinary case;
2. a regenerated tier whose window straddles a 256 MB boundary (e.g. base
   `0x0FFF8000`), recorded as such in `provenance.mem_window`;
3. `HID0[LM] = 1`, which is little-endian mode and therefore `model-choice/`.

`dcbz` has a fourth path — an alignment exception when the target page is
caching-inhibited or write-through — but the WIM mode of an untranslated access
is fixed at `wim_direct = 0b001`, so that path too is unreachable with
translation off.

---

## 8. The provenance header

```json
"provenance": {
  "generator":   { "repo": "powerpc-test", "commit": "<40-hex>", "version": "1.2.0" },
  "model":       { "repo": "powerpc-sail", "commit": "<40-hex>", "core": "p601" },
  "seed":        "0x0000000000000000",
  "generated":   "2026-08-17T00:00:00Z",
  "mem_window":  { "base": "0x00100000", "size": "0x00010000" },
  "tier":        "smoke",
  "normative":   true,
  "instruction": "add",
  "count":       500
}
```

| Key | Type | Required | Meaning |
|---|---|---|---|
| `generator.repo` | string, `"powerpc-test"` | yes | Fixed. |
| `generator.commit` | 40 lower-case hex | yes | The powerpc-test commit that produced the file. `"hand-0"` is not permitted here; hand-written vectors record `generator.version = "hand-0"` and the commit they were authored at. |
| `generator.version` | string | yes | Generator release, semver, or `"hand-0"` for the hand-authored bootstrap vectors. |
| `model.repo` | string, `"powerpc-sail"` | yes | Fixed. |
| `model.core` | `p601` \| `p603` \| `p604` \| `p604e` \| `p750` | no | Which core of the model produced the vectors. A vector is only meaningful against the core it came from: the architected state vocabulary (DECISIONS.md §3), the implemented MSR bits and the exception vector table all differ. OPTIONAL, and **absence means `p601`** — every file released before the model covered more than one core is a 601 file, so requiring it would invalidate all of them. A producer SHOULD emit it, and a consumer MUST reject a file whose state names an element the declared core does not have. |
| `model.commit` | 40 lower-case hex | yes | The pinned submodule commit — the exact oracle. CI enforces that this equals the submodule pointer and that the submodule is clean (the submodule-pinning rule in CONTRIBUTING.md, §10.4). |
| `seed` | hex string | yes | The generator's RNG seed, so the file can be regenerated bit-identically. |
| `generated` | RFC 3339 UTC timestamp | yes | e.g. `"2026-08-17T00:00:00Z"`. |
| `mem_window.base` | hex32 | yes | Window base (§7). |
| `mem_window.size` | hex32 | yes | Window size in bytes. |
| `tier` | `smoke` \| `full` \| `mmu` \| `model-choice` \| `soak` | yes | MUST equal the containing directory name. |
| `normative` | boolean | yes | `false` for `model-choice/` (decision D6), `true` for every other tier. See §9. |
| `instruction` | string | yes | The **unescaped** base mnemonic (`"addic."`, not `"addic_dot"`). |
| `count` | integer ≥ 0 | yes | MUST equal `vectors.length`. |

No other key is permitted in the provenance object.

---

## 9. `model-choice/` — non-normative vectors (decision D6)

Vectors whose expected output is a model *choice* rather than an architectural
requirement ship in the `model-choice/` tier, with
`provenance.normative = false`. They are shipped rather than hidden because
consumers benefit from seeing what the model does; marking beats hiding.

What goes there:

- **Invalid instruction forms.** The model decodes them to `ILLEGAL` and takes
  a program exception; MPC601UM §5.4.7 says invalid forms produce *boundedly
  undefined* results without trapping. The model's trap is therefore a choice,
  not a requirement.
- **`MSR[EP] = 1` exception vectors** (§7.3), which are unrunnable on real
  hardware.
- **Little-endian (`HID0[LM] = 1`) vectors**, whose alignment behavior differs
  wholesale.
- Any vector whose outcome hinges on the undefined SPR bits of §12.2.

A conforming runner **MUST NOT** treat a `model-choice/` result as a
conformance pass or failure (RUNNING.md §8). Disagreement there is information,
not a bug report.

---

## 10. Versioning and compatibility

The top-level `format` key carries a `MAJOR.MINOR` version. Version 1.0 is
this document.

- **MINOR bump** — backward-compatible addition: a new optional vector or
  provenance key, a new `flags` member, a new `tier` value, a new state element
  in the vocabulary. A reader written for `1.x` MUST accept a `1.y` file with
  `y > x` and MUST ignore keys it does not recognize.
- **MAJOR bump** — incompatible change: renaming or removing a key, changing a
  value's encoding, changing the meaning of an existing key, or changing the
  sparseness or output-category semantics. A reader MUST reject a file whose
  MAJOR it does not implement, and MUST say so rather than guessing.
- Adding `reservation.addr` for a multiprocessor family is a MINOR change
  (§3.4). Removing `cia` from `initial`, or making `undefined` optional, would
  be MAJOR.

`vector.schema.json` is the schema for **exactly one** minor version and is
deliberately strict — `additionalProperties: false` throughout the closed parts
of the vocabulary, so that a generator typo fails validation instead of being
silently dropped. That strictness is a *publishing* gate, not a runtime reader
rule; the ignore-unknown-keys rule above governs runtime readers, and the two
are not in conflict.

Vector *content* is versioned separately from the format: vectors are
correctable artifacts (the honest-framing rule in README.md). A corrected vector set gets a new release and
a changelog entry, not a format version bump.

---

## 11. What the `mmu/` family will add — and why v1 does not preclude it

Nothing in this format needs to change for the `mmu/` family (the mmu/ family design). The
properties that keep it open, and which a future revision MUST preserve:

1. **`mem` is byte-granular and physical.** The hashed page table is just
   sparse memory: PTEs are `initial.mem` entries, and R/C (referenced/changed)
   bit updates are ordinary memory-write outputs in `final.mem`. If `mem` had
   been made effective-address-based or page-granular, the family would need a
   new construct.
2. **The full MMU state is already in the vocabulary**: `msr` (with `it`/`dt`
   set), `sr0`–`sr15`, `batu0`–`batu3`/`batl0`–`batl3`, `sdr1`. §3's table is
   complete for the 601 — nothing new to name.
3. **The randomization envelope is defined per family, not globally**
   (RUNNING.md §3). In `mmu/`, translation state is listed input and is never
   randomizable.
4. **Effective addresses are free; physical addresses are not.** Virtual
   addresses may range anywhere — that is the point of translation — but every
   physical address (BAT targets, PTE real page numbers, the page table located
   by SDR1) stays inside the window (§7).
5. **`accesses` can express a page-table walk** without ordering claims, which
   is all the model can substantiate.

The one runner-visible addition the family brings is not a format change but a
procedural rule: the model has **no TLB** and re-walks the page table on every
access, rewriting R/C bits each time, whereas real 601 silicon consults its
unified TLB and updates R/C on reload. The two agree only from a **cold TLB**,
so a hardware runner MUST invalidate the TLB before every `mmu/` vector
(RUNNING.md §6).

---

## 12. Model / manual divergences a vector author must know

Verified against the pinned commit. Items 1–4 are the divergence list; items 5–11 were
found while writing this specification.

1. **Invalid instruction forms trap in the model** (decode → `ILLEGAL` →
   program exception with SRR1 bit 12), whereas MPC601UM §5.4.7 says invalid
   forms are boundedly undefined without trapping. Such encodings MUST NOT
   appear in a normative tier; they go to `model-choice/` (§9).
2. **Undefined SPR bits read back written values.** SDR1, HID0 and PIR return
   what was written in bit positions MPC601UM Table 2-14 calls
   undefined/zero. No normative vector's pass/fail may hinge on those bits;
   where an instruction writes them, they belong in `undefined`.
3. **Boundedly-undefined results generally.** Wherever the architecture leaves
   a result undefined the model necessarily picks one legal answer. That is
   what `undefined` (§4.8) is for. The model's own convention for MQ is
   "leave unchanged" (`p601_regs.sail`) — a choice, and vectors must mark it
   as such rather than assert it.
4. **IABR compare modes `111` and `100` are unimplemented**; `HID0[LM]` timing
   is simplified; **there is no TLB**, so R/C bits are written on every access
   (§11). Low relevance to core vectors, decisive for `mmu/`.
5. **`sc` defines SRR1[0:15] as the instruction's own bits 16–31**
   (`take_exception(E_SystemCall, CIA + 4, lo)` in
   `model/ppc_insts_system.sail`), where the architecture leaves them
   undefined. The model follows the 601's ch. 10 `sc` page. Two further 601
   deviations live in the same instruction: bit 30, which the architecture
   requires to be 1, is ignored during decode; and `sc` with LK = 1 — an
   invalid form architecturally — executes and links, putting `CIA + 4` in LR.
   These are 601 behavior per the manual, so they are normative, but a vector
   asserting them will fail a generic PowerPC emulator.
6. **`sc` is intercepted by the harness halt convention.** `sc` with
   `GPR0 = 0x46000D1E` halts the model instead of vectoring
   (`ppc_debug.sail`). This is not architectural. Vectors for `sc` MUST NOT
   use that GPR0 value, and `gpr0` is consequently in the read-set of every
   `sc` vector.
7. **Data accesses consult the segment register with `MSR[DT] = 0`** (§7.4) —
   a 601 deviation from the architecture, where T=1 handling requires
   `MSR[DT] = 1` and a matching BAT always wins. Load-bearing for the
   randomization envelope.
8. **An instruction fetch fault from an I/O-controller-interface segment sets
   no SRR1 bits**, where the architecture sets manual bit 3
   (`inst_access_fault`, commented in `ppc_exceptions.sail`). ISI-from-I/O
   vectors are `mmu/`-family and this must be expected.
9. **`eciwx`/`ecowx` are accepted with `MSR[DT] = 0`** as well as 1, where the
   architecture requires 1. Their unaligned behavior is boundedly undefined
   rather than an alignment exception, so the model performs no alignment
   check on them.
10. **`E_Trace` and `E_RunMode` share the `0x02000` vector on the 601** —
    there is no `0x00D00` trace vector and no `0x00E00` FP-assist vector
    (§4.7).
11. **The alignment exception is unreachable in the core family within the
    default window** (§7.5). This is not a model/manual divergence but a
    generation constraint that follows from §7.3 plus D7, and it contradicts
    the brief's assumption (M1.7) that a core-tier alignment-exception vector
    is available.

Two model-internal latches are **not representable in v1**: `DEC_pending` and
`ext_int_pending`. They are absent from the DECISIONS.md §3 vocabulary by
design — vectors do not test asynchronous interrupt delivery (the hidden- and timing-state rules) —
and are held `false` on input by the harness and by conforming runners. One
visible consequence: an `mtspr DEC` that drives manual bit 0 from 0 to 1 latches
`DEC_pending` (`set_dec` in `ppc_regs.sail`), and v1 vectors cannot express
that side effect. Such vectors are still valid — the latch cannot affect the
single step they describe — but they under-specify the machine.
