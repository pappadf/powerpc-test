# `generator/undefined/` — the undefined-outputs map (M3.4)

**Why this exists.** Wherever the architecture says a result is undefined, the
model necessarily picks *one* legal answer — and on powerpc-sail that answer is
almost always "leave the register unchanged", a policy
`model/cores/p601/p601_regs.sail` states outright. A vector generated naively
from the model would then assert that choice. A **correct** emulator that
picked a different legal answer would fail it.

The three output categories in spec/RUNNING.md's third output category exists for exactly this: the location is
written (or may be), and the runner must neither check its value nor assume it
unchanged. This package decides which locations those are.

The flagship case makes the danger concrete:

> `mulli` leaves MQ **undefined** (Tables 2-6/2-7). The model leaves MQ
> unchanged. A vector must mark `mq` undefined — **not** assert it unchanged —
> or it wrongly fails every emulator that clobbers MQ, which real 601 silicon
> is free to do.

```
undefined/
├── entries.py     the map: 20 entries over 59 mnemonics, + 8 DEFINED_BY_601
├── elements.py    the canonical flat element-name vocabulary and validator
├── REVIEW.md      every judgement a human still needs to confirm
└── tests/         stdlib unittest; 52 tests, all passing
```

Run the tests from `generator/`:

```
python3 -m unittest discover -s undefined/tests -t .
```

## API

```python
from undefined import undefined_outputs, explain, undefined_bit_masks

undefined_outputs("divwo.", {"ra_value": 0x80000000, "rb_value": 0xFFFFFFFF,
                             "rd": 5, "rc": 1})
# ['mq', 'gpr5', 'cr0']

undefined_outputs("divw.", {"ra_value": 100, "rb_value": 7, "rd": 5, "rc": 1})
# ['mq']            — an ordinary division defines its quotient
```

* `undefined_outputs(mnemonic, condition_context) -> [element names]` is the
  call the generator makes; the result goes straight into the vector's
  `undefined` list.
* `explain(mnemonic, ctx) -> [Applied]` keeps the reasoning: which entry fired,
  its manual citation, and whether it fired **conservatively** (see below), so
  the generator can log why a marking is there.
* `undefined_bit_masks(mnemonic, ctx) -> {element: mask or None}` reports how
  much of each register is really at stake. v1 emits whole element names
  either way; the masks exist for review and for a future format with
  sub-register granularity.

Mnemonics are spelled in full, including their option-bit suffixes
(`divw`, `divw.`, `divwo`, `divwo.`), so there is no suffix-parsing ambiguity.

### The condition context

A flat dict; every key is optional. Register numbers (`rd`, `ra`, …), option
bits (`rc`, `oe`, `lk`), pre-step register values (`ra_value`, `mq_value`,
`frb_value`, …), `xer_bc`, `spr`, `ea`, `exception`, `fpscr_ve`,
`lscbx_match`. `entries.py`'s module docstring is the reference.

**Missing keys are handled asymmetrically, on purpose:**

* A missing key that a *condition* needs makes the entry apply
  **conservatively** — the output is marked, and `explain()` flags
  `conservative=True`. Marking is the safe direction: a runner simply skips
  the check.
* A missing key that an *element name* needs (a register number, which the
  encoding always knows) raises `MissingContext` naming the entry and the key.
  That is a generator bug, not a data-dependent condition, and it must be loud
  — silently dropping an element would leave a real undefined output unmarked.

## What the map covers

**20 entries over 59 mnemonic spellings.** Confidence: 14 `certain`,
3 `likely`, 3 `review`.

| entry | outputs | condition |
|---|---|---|
| `mq_left_undefined_by_muldiv` | `mq` | always, for `mulli`/`mullw`/`mulhw`/`mulhwu`/`divw`/`divwu` and all their option forms (Tables 2-6/2-7) |
| `divw_undefined_quotient` | `gpr<rD>`, `cr0` if Rc | divisor 0, or 0x80000000 ÷ −1 |
| `divwu_undefined_quotient` | `gpr<rD>`, `cr0` if Rc | divisor 0 |
| `power_divide_undefined_on_overflow` | `gpr<rD>`, `mq`, `cr0` if Rc | any `div`/`divs` quotient overflow **except** the defined −2³¹ ÷ −1 |
| `mcrf_lk_set_leaves_lr_undefined` | `lr` | LK set (invalid form) |
| `lscbx_partial_and_post_match_registers` | the partial register, and those after the match | XER[BC] ≠ 0 |
| `lscbx_zero_count_cr0` | `cr0` | XER[BC] = 0 with Rc |
| `clcs_undefined_for_other_queries` | `gpr<rD>` | rA is not one of the four defined queries |
| `clcs_cr0_always_undefined` | `cr0` | always, with Rc |
| `fctiw_fprf_undefined` | `fpscr.fprf` | always **except** a trap-enabled invalid operation |
| `single_precision_operand_not_representable` | `fpr<frD>`, `fpscr.fprf/fr/fi/xx` | any operand not representable as a single (§2.5.5) |
| `stfs_operand_below_single_range` | the stored `mem:0x…+4` | biased exponent < 874 |
| `mtspr_/mfspr_sdr1_reserved_bits` | `sdr1` / `gpr<rD>` | SPR 25 — manual bits 16-22 (mask `0x0000FE00`) |
| `mtspr_/mfspr_hid0_undefined_bits` | `hid0` / `gpr<rD>` | SPR 1008 |
| `mtspr_/mfspr_pir_undefined_bits` | `pir` / `gpr<rD>` | SPR 1023 (mask `0xFFFFFFF0`) |
| `dcbz_alignment_dsisr_bits` | `dsisr` | on an alignment exception — DSISR[22:26] (mask `0x000003E0`) |
| `lwarx_stwcx_misaligned_not_crossing` | `gpr<rD>`/memory, `cr0`, `reservation` | EA not word-aligned and not crossing a page |

The three SPR families are the undefined-SPR-bit divergence in spec/FORMAT.md's known divergences: SDR1, HID0 and
PIR currently read back written values in bit positions Table 2-14 calls
undefined or zero, and the model's own source marks each with a `TODO: masks`.
No vector's pass/fail may hinge on those bits, so both directions — the write
(`mtspr`) and the read-back (`mfspr`) — are marked.

Every entry carries the **manual citation and the model file:line** it was
derived from. The model's comments cite MPC601UM sections and tables
throughout, which is the derivation path the boundedly-undefined rule in spec/FORMAT.md intends, and the
test-suite enforces that every citation names both `MPC601UM` and a `model/`
path.

## What the map deliberately does *not* mark

`DEFINED_BY_601` records eight places where the **architecture** leaves
something undefined but the **601 defines it**, with the citation and the
reason. Marking them would have been the lazy-safe choice and would have
silently weakened the suite:

`mffs` high half (all ones), `fctiw` high half (0xFFF80000), `sc`'s SRR1[0:15]
(the instruction's low half), the load/store-with-update invalid forms (loads
suppress the update, stores update r0), `lmw`/`lswi` with the base in range
(skipped), `bcctr` with BO[2] clear, the `cmp` L bit (ignored), and FP
enabled-exception suppression — which is not undefined at all: "unchanged" is
the architected result, so it belongs in category 2.

Each is listed in `REVIEW.md` so the judgement is reviewable rather than
inferred from an absence.

## Honest limitations

1. **Granularity.** The v1 element vocabulary (DECISIONS §3.2) names CR fields,
   XER fields and FPSCR fields, but has no sub-register form for a bit range
   inside `dsisr`, `sdr1`, `hid0` or `pir`. So an entry whose real scope is
   "bits 22-26" marks the whole register and gives up the checks on the rest.
   `bit_mask` records what was really at stake; `REVIEW.md` items 3 and 6
   quantify the loss. The same applies to CR0 on the undefined divides, where
   only LT/GT/EQ are undefined and SO stays defined.
2. **HID0 is marked whole**, because Table 2-22's undefined-bit list was not
   available when the map was written. That is the widest over-marking in the
   file and `REVIEW.md` item 1 is where to fix it.
3. **`lscbx` without a match offset.** If the context does not say where the
   matched byte was, every register in the transfer is marked. The generator
   should supply `lscbx_match` from the harness footprint to narrow it.
4. **State-level undefinedness is out of scope.** BAT-entry overlap (§6.7.1)
   is undefined but is a property of the input state, not of an instruction,
   so it does not fit the `(mnemonic, context)` shape; the `mmu/` family must
   simply not generate overlapping BATs. Likewise invalid instruction *forms*
   are a routing decision (`model-choice/`), not an output marking.
5. **The map is derived from the model's comments, not from the manual
   itself.** That is the intended path (the boundedly-undefined rule in spec/FORMAT.md) and the comments are
   unusually careful, but they are one remove from the source. `REVIEW.md`
   lists every place where that distance mattered.

## The correctness policy

An output wrongly marked undefined weakens the suite silently; an output
wrongly marked defined makes vectors fail on correct emulators. **The second
is worse**, so where the evidence is thin the entry is included, its
`confidence` is set to `likely` or `review`, and it is written up in
`REVIEW.md` for a human to confirm. Nothing here is a silent guess — and the
test-suite enforces it: every `likely`/`review` entry and every
`DEFINED_BY_601` judgement must appear in `REVIEW.md` by id, or the tests fail.
