# `generator/values/` — boundary-value libraries

**Why this exists.** the boundary-value rationale: *branch coverage is blind to data corners.*
A carry-out computed by bit arithmetic never branches, so a suite can reach
100% branch coverage of the model with no vector that ever carries across
bit 31. Coverage closure (§8.2) tells you every *decision* was taken; these
libraries supply the *data* the decisions are blind to.

Everything here is Python 3, standard library only (DECISIONS D5). Nothing
here talks to the model or the harness: these are pure operand pools and
classifiers that the generation core cross-products into encoding-derived
candidates.

```
values/
├── integers.py           integer corners, carry/overflow tuples, MQ corners
├── addresses.py          window-relative address corners
├── fp.py                 TestFloat case generation + directed FP hard cases
├── testfloat_tables.py   GENERATED: TestFloat 3e operand tables, verbatim
├── bins.py               functional coverage bins + fill-tracking registry
└── tests/                stdlib unittest; 112 tests, all passing
```

Run the tests from `generator/`:

```
python3 -m unittest discover -s values/tests -t .
```

---

## 1. `integers.py` — integer corners

Two shapes. **Scalar sets** are independent values for one operand slot;
**tuple sets** are combinations that only bite together (an addend *pair* that
carries out of bit 31, a dividend/divisor *pair* that overflows). Each set
carries a `why` naming the bug class it catches, and every entry inside a set
carries an inline rationale comment.

| set | n | catches |
|---|---|---|
| `extremes` | 9 | sign-extension slips, off-by-one range checks at ±2^31 |
| `walking_ones` | 32 | bit-index errors in rotates/masks/shifts/cntlzw |
| `walking_zeros` | 32 | stuck-at-one in and/andc/nand, mask complementation |
| `byte_patterns` | 12 | byte-lane and endianness errors, extsb/extsh boundaries |
| `sign_boundary` | 6 | cmp-vs-cmpl, mulhw-vs-mulhwu signedness |
| `shift_amounts` | 10 | 0 / 31 / 32 / 63 — the three architectural discontinuities |
| `shift_count_registers` | 9 | rB bits above 5 must be ignored (the ch.10 "bit 16" trap) |
| `rotate_amounts` | 32 | every SH value; rotation never branches |
| `mq_corners` | 7 | POWER mul/div/`*q` merge behaviour, and proving MQ *unwritten* |
| `xer_ca` / `xer_so` / `xer_ov` | 2 each | carry-in, sticky SO, non-sticky OV |
| `xer_bc` | 12 | string byte counts: 0 (no-op), partial, exact, wrap past r31 |
| `xer_cmpb` | 6 | lscbx compare byte |
| `cr_field_values` | 16 | CR-logical and BI/BO bit indexing |
| `spr_markers` | 6 | SPR round-trip, incl. the SDR1/HID0/PIR masking divergence |
| **`carry_across_bit31`** | 12 | **the corner the boundary-value rationale names**: every (CA, OV) combination, including the two where they disagree |
| `subtract_borrow` | 8 | subf records a *carry*, not a borrow — the inverted-CA bug |
| `multiply_corners` | 10 | mullw/mulhw/mulhwu disagreeing across the word boundary |
| `divide_signed` | 12 | truncation toward zero in all four sign combinations, plus both undefined cases |
| `divide_unsigned` | 8 | quotients no signed divide can produce |
| `power_divide` | 9 | div's 64-bit (rA‖MQ) dividend; the one *defined* overflow |
| `compare_signedness` | 7 | pairs on which cmp and cmpl disagree |
| `mask_fields` | 10 | MASK(MB,ME) wrap, and MB = ME+1 meaning *all ones* |
| `sra_carry` | 10 | sraw/srawi's branch-free XER[CA] rule |

195 scalar values across 16 sets, 86 tuples across 9 sets; `GENERAL_POOL` is
the 80-value deduplicated pool for an unconstrained GPR slot.

The test-suite does not merely check the sets are non-empty — it *replays the
model's arithmetic in Python* and asserts, for instance, that
`carry_across_bit31` really reaches all four (CA, OV) combinations and that
`divide_signed` really covers all four sign combinations of truncation. A
corner that stops earning its place fails a test.

## 2. `addresses.py` — window-relative address corners

Per the test-memory-window rules in spec/FORMAT.md **no address here is absolute**. Corners are offsets; a
`Window` resolves them:

```python
from values.addresses import Window, all_corners
w = Window(base=0x00100000, size=0x00010000)   # DECISIONS D7 default
for corner in all_corners(w):
    addr = w.resolve(corner)                    # validated on every resolve
```

`Window.check` enforces both safety invariants over the **whole span** of an
access, not just its first byte:

1. every byte lies inside the window;
2. nothing ever touches the reserved exception-vector range `0x0`–`0x2FFF`.

75 corners in the default window:

| kind | n | catches |
|---|---|---|
| `alignment` | 15 | every misalignment residue for widths 1/2/4/8 |
| `page-cross` | 19 | every split of an operand across a 4 KiB boundary, plus the two non-crossing neighbours |
| `window-edge` | 8 | the first and last access of each width that fits |
| `segment` | 8 | 256 MiB segment adjacency (see the limitation below) |
| `span` | 16 | lmw/lswi/lscbx operands of 4/5/32/128 bytes vs. the page boundary |
| `cache` | 5 | dcbz's 32-byte sector masking |
| `code` | 4 | `cia` placement, including the last word of a page and of the window |

`base_displacement()` splits a target into the `(rA value, D)` pair a D-form
instruction needs, keeping both halves sensible.

**Honest limitations.**

* *Segment crossings do not exist in the default window.* A 64 KiB window at
  1 MiB contains no multiple of 256 MiB, so `segment_boundary_corners` emits
  closest-approach corners and says so in each `why`. It *does* emit real
  crossings for a window placed across a boundary, and the test-suite proves
  that with `Window(base=0x0FFF8000, size=0x10000)`. Core vectors run with
  translation off (the translation-off rule for core vectors in spec/RUNNING.md), where a segment boundary has no architectural
  effect at all; genuine segment behaviour belongs to the `mmu/` family
  (§8.6), which may choose effective addresses freely.
* *Corners that cannot fit a given window are silently dropped* (a one-page
  window has no page crossings). `all_corners` then re-validates whatever
  survives, so a leak is still a hard error.
* *Nothing here knows about translation.* These are physical addresses.

## 3. `fp.py` + `testfloat_tables.py` — the FP operand library

### What was imported from TestFloat, exactly

The boundary-value rationale says *"do not invent operands — import Berkeley TestFloat operand
sets"*. TestFloat ships **no operand data files**: `testfloat_gen` generates
its cases algorithmically from four constant tables per format. So:

* **The tables are verbatim.** `testfloat_tables.py` was extracted
  mechanically from `source/genCases_f32.c` and `source/genCases_f64.c` of
  [Berkeley TestFloat Release 3e](https://github.com/ucb-bar/berkeley-testfloat-3)
  by parsing the C array initialisers. The file retains TestFloat's BSD-3
  copyright notice as its licence requires. Sizes match TestFloat's own
  `enum` declarations exactly, and the test-suite asserts them:

  | table | f32 | f64 | role in TestFloat |
  |---|---|---|---|
  | `QIN` | 22 | 22 | exponent/sign patterns for **input** operands, incl. the inf/NaN exponent |
  | `QOUT` | 50 | 64 | exponent/sign patterns spanning the **output** range |
  | `P1` | 4 | 4 | significand extremes: 0, 1, max, max−1 |
  | `P2` | 88 | 204 | the level-2 significand pattern set |
  | `QINFWEIGHT{MASKS,OFFSETS}` | 7 | 10 | the weighted-random exponent generator |

* **The sequences are reimplemented faithfully.** `qin_p1`, `qin_p2`,
  `qout_p1`, `qout_p2` reproduce `f*NextQInP1` … in TestFloat's order
  (significand inner, exponent outer). `cases_a`, `cases_ab`, `cases_abc`
  reproduce `genCases_f*_a/ab/abc_next` for **both test levels**, including
  the subcase interleaving — at level 1 the two-operand generator emits six
  subcases per enumerated pair `(rand,rand) (A,rand) (rand,rand) (rand,B)
  (rand,rand) (A,B)`, which is TestFloat's way of covering both the corners
  and their neighbourhoods. Level-1 `ab` yields 6 × 88 × 88 = **46,464**
  pairs per format; the generators are lazy and take a `limit`.

* **The random stream is ours, seeded.** `f*Random`'s *distribution* is
  reproduced exactly (the 3/1/3/1 mix of QOutP3 / QOutPInf / QInfP3 /
  QInfPInf), but the underlying RNG is Python's `random.Random`, not
  TestFloat's `random.c`. Bit-identical reproduction of TestFloat's stream
  would buy nothing: vectors carry their own seed in provenance (the provenance rules in spec/FORMAT.md),
  and it is that seed which makes a run reproducible.

* **What was *not* imported:** TestFloat's *expected results* (SoftFloat is
  the oracle there; here the oracle is powerpc-sail), its verification loop,
  and the extended/quad formats the 601 does not have. IBM FPgen tables are
  not imported either — the boundary-value rationale lists them as "if ambition allows".

### What is PowerPC-specific, and had to be added

* **Single-precision operands live in double registers.** A `fadds` reads
  64-bit FPRs and rounds the result to 24 bits (§2.5.5), so the correct
  single-precision operand set is the f32 TestFloat set **widened exactly** —
  `single_operands_as_doubles()` — not the f64 set truncated.
  `single_to_double` / `double_to_single` mirror the model's
  `fp_single_to_double` / `fp_double_to_single` bit for bit, including single
  denormals becoming *normal* doubles.
* **§2.5.5 makes a single-precision instruction with a non-single operand
  undefined.** `is_single_representable()` is the filter; the undefined map
  marks any case that slips through.
* **All four `FPSCR[RN]` modes** (`ROUNDING_MODES`) and **seven enable-bit
  settings** (`ENABLE_SETTINGS`) — all-disabled, each of VE/OE/UE/ZE/XE alone,
  all-enabled — giving 28 `fpscr_settings()` combinations. Each setting has a
  documented reason: they select genuinely different paths in `fp_deliver`
  (an enabled invalid or zero divide *suppresses the write*; an enabled
  overflow or underflow *scales the exponent* instead of clamping).
* **601 omissions respected**: VXSOFT, VXSQRT and manual bits 20/29 are not
  implemented (`fpscr_implemented = 0xFFFFF1FB`), so no case depends on them
  and no enable setting names them; `fsqrt`/`fres`/`frsqrte`/`fsel`/`stfiwx`
  do not exist on the 601 and are not targeted.

### The 54 directed hard cases

`HARD_CASES` covers ties-to-even in both directions and both precisions,
double rounding, FMA exactness, overflow and underflow thresholds, the
denormal/normal boundary from both sides, signed zeros, every invalid-operation
condition, NaN propagation priority, `frsp`, `fctiw`/`fctiwz` and the compares.

The load-bearing property is that **each case's claim about itself is
machine-checked**. A case says `{"exact_tie": True, "result_exact_value":
1, "result_class": "normal"}`, and `tests/test_fp.py` verifies it with exact
rational arithmetic through an independent rounder (`round_exact`, which is
deliberately *not* a port of the model's `fp_round`). The double-rounding
cases must actually defeat double rounding — the test computes both naive
strategies (product-rounded-first and result-rounded-to-double-first) and
requires the correct answer to differ from at least one.

`round_exact` itself is cross-checked against Python's own IEEE double
arithmetic over hundreds of random TestFloat operand pairs.

### Sanity check against the model

Seven of the hard cases were driven through the built `powerpc-sail` emulator
(assembled with the PowerPC cross toolchain, run as a flat binary, results read
back through GPRs). All seven agreed — including the FMA-cancellation case
(where a product-rounding implementation returns 0 instead of 2⁻⁵³−2⁻¹⁰⁵), the
`fmadds` double-rounding case, and `tiny_but_exact` where the model correctly
leaves `FPSCR[UX]` clear for an exact subnormal result. That is a spot check,
not a proof, and it is not wired into CI here — the generation core (M3.5) is
what runs every case through the harness.

## 4. `bins.py` — functional coverage bins

The boundary-value rationale's last bullet: hand-defined cross-products the model does not branch
on, reported as fill, with unfilled bins treated like uncovered branches.
**1,122 bins in 10 groups:**

| group | bins | axes |
|---|---|---|
| `fp_round_class_enable` | 716 | rounding mode × result class × exception raised × enables |
| `fp_precision_path` | 80 | single/double × operation × result class |
| `fp_nan_propagation` | 11 | which operand's NaN wins × which operand signals |
| `int_rc_oe` | 21 | Rc × OE × result sign × overflow |
| `int_flags` | 16 | carry-in × carry-out × overflow × incoming SO |
| `divide_outcomes` | 76 | instruction × outcome (incl. the undefined ones) × OE × Rc |
| `shift_rotate` | 60 | family × count class × operand sign |
| `mem_width_align` | 40 | width × alignment class × endian mode × load/store |
| `mem_string_multiple` | 72 | instruction × byte-count class × page relationship |
| `exception_outcomes` | 30 | exception kind × MSR[PR] × MSR[EP] |

Impossible cells are excluded with a documented predicate (a `scaled` result
requires an *enabled* overflow or underflow; `divwu` cannot overflow a
quotient), so a group's bin count is the number of combinations that really
should be reachable.

API, as the boundary-value rationale asks:

```python
reg = bins.default_registry()
for bin_id in reg.match(group="int_flags", ca_in=0, ca_out=1, ov=0, so_in=1):
    reg.mark_filled(bin_id, "add.0042")
print(reg.format_report())
for b in reg.unfilled():
    print("UNFILLED", b.id, b.why)
```

plus `to_json()`/`load_json()` so fill state survives across generator runs.
The registry deliberately does **not** classify vectors — the generator has the
model's answer in hand and does that; the registry records and reports.

**Limitation:** bin counts are a target, not a promise. Several groups
(notably `exception_outcomes` with EP=1, and `mem_*` with little-endian mode)
contain bins that only the `model-choice/` or later families can fill; they
will show as unfilled in the core tier and belong in the reviewed work-list
next to `coverage/UNCOVERED.md`, not silently dropped.

## Regenerating `testfloat_tables.py`

It is a generated file. To refresh it from upstream TestFloat, fetch
`source/genCases_f32.c` and `source/genCases_f64.c` from
`ucb-bar/berkeley-testfloat-3`, parse the six named arrays out of each
(`f*QIn`, `f*QOut`, `f*P1`, `f*P2`, `f*QInfWeightMasks`, `f*QInfWeightOffsets`)
and emit them as Python tuples with the BSD notice retained. The test-suite
pins the table sizes to TestFloat's `enum` values, so a bad extraction fails
immediately.
