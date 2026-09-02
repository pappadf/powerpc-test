# Undefined-outputs map — human review list

Every judgement in `entries.py` that a human should confirm against the
MPC601UM before the first release tier ships. Nothing here is a blocker for
generating vectors: each item is already resolved in the **safe** direction
(marked undefined when in doubt, per the three output categories in spec/RUNNING.md — an unmarked-but-undefined
output makes correct emulators fail, which is the worse error). What is at
stake is how much checking the suite gives up.

Two kinds of item:

* **Over-marked?** — we mark something undefined and might be giving up a real
  check. Cost: a silently weaker suite.
* **Under-marked?** — we treat something as defined and might be wrong. Cost:
  correct emulators fail. These are the ones to read first.

The test-suite enforces that every entry with `confidence` of `likely` or
`review`, and every `DEFINED_BY_601` judgement, appears in this file by id.

---

## Item 1 — HID0 undefined bits (over-marked, wide)

Entries: `mtspr_hid0_undefined_bits`, `mfspr_hid0_undefined_bits`
(confidence `review`).

Table 2-14 says HID0 reads **zero** in its undefined bit positions, and
`model/cores/p601/p601_sprs.sail:62-64` records that the model does not
implement the mask (`TODO: masks`) — so the model reads back everything
written. That divergence is real and the undefined-SPR-bit divergence in spec/FORMAT.md names it.

**What needs confirming:** the exact bit list. Table 2-22 defines HID0's
fields; the model breaks out only CE (manual 0), EM (16) and LM (28), and
describes the rest as checkstop sources and their enables. Without the table
in hand we could not write a mask, so **the whole register is marked
undefined** whenever an `mtspr`/`mfspr` names SPR 1008.

**Consequence:** no vector can check any HID0 bit, including CE/EM/LM which are
certainly defined. That is a real loss — HID0[LM] is the little-endian mode
bit, so the endianness axis of the `mem_width_align` coverage bins cannot be
checked through HID0 read-back (it can still be *set* and its effect on
accesses observed, which is what matters).

**Action:** read Table 2-22, write the mask into `bit_mask`, and narrow the
marking to a partial one when the format grows sub-register granularity.

## Item 2 — PIR field position (over-marked, narrow)

Entries: `mtspr_pir_undefined_bits`, `mfspr_pir_undefined_bits`
(confidence `likely`).

`p601_regs.sail:140` calls PIR (HID15, SPR 1023) a "4-bit processor ID tag" and
`p601_sprs.sail:82-83` records `TODO: only the 4-bit PID field exists; other
bits read zero`. The map assumes the field is **manual bits 28-31** (sail
3..0), giving `bit_mask = 0xFFFFFFF0`.

**What needs confirming:** that the PID field really is the low four bits.
§2.3.3.13.5 will say. The whole-element marking emitted by v1 is correct
either way — only the recorded mask would be wrong.

## Item 3 — dcbz's alignment DSISR (over-marked, wide)

Entry: `dcbz_alignment_dsisr_bits` (confidence `certain` for the *fact*, listed
here for the *granularity*).

`ppc_exceptions.sail:177-180` cites Table 5-13: `DSISR[22:26] is undefined for
dcbz`. The bits themselves are not in doubt; the problem is that v1 element
names stop at `dsisr`, so marking bits 22-26 marks the whole register, and the
vector then checks *none* of DSISR — including bits 15-21, which identify the
instruction for software emulation and are the interesting part of an alignment
exception.

**Options for the generator, in preference order:**

1. don't emit `dcbz` alignment vectors at all in the core tier (the exception
   is reachable only with W or I set in the WIM bits, which core vectors do not
   otherwise exercise);
2. emit them with `dsisr` marked and accept the loss;
3. grow the format a sub-register form (`dsisr[15:21]`), which is a spec change
   and out of scope for M3.

The map records `bit_mask = 0x000003E0` so option 3 costs nothing later.

## Item 4 — lwarx/stwcx. misaligned within a page (over-marked, judgement)

Entry: `lwarx_stwcx_misaligned_not_crossing` (confidence `review`).

The model (ppc_insts_cache.sail) executes a misaligned `lwarx`/`stwcx.` on
the **601** as written unless one of its boundary rules fires, in which case
the alignment exception is the defined outcome; on every later core a
misaligned EA faults outright (§4.5.6), which is defined and must be
asserted, so the entry is now gated to `core == "p601"` and to EAs where no
boundary rule fires (no 256 MB crossing; no 4 KB crossing with MSR[DT]
set — the predicate's original form tested only the 4 KB crossing and
ignored MSR[DT], which is how an externally reported reservation-less
`stwcx.` at 0xFFFFFFFE shipped asserting cr0).

"Boundedly undefined" is a statement about the *instruction*, not about a
particular output, so deciding **which** outputs to mark is a judgement. The
map marks what the instruction can observably affect: `gpr<rD>` and
`reservation` for `lwarx`; the stored word, `cr0` and `reservation` for
`stwcx.`.

**What needs confirming:** whether these encodings should be generated at all.
The cleanest answer is that they belong in `model-choice/` (the divergence list in spec/FORMAT.md item 1)
alongside the other invalid forms, in which case the entry becomes dead code
for the core tiers and can keep its conservative marking harmlessly.

## Item 5 — stfs below the single range (over-marked, judgement)

Entry: `stfs_operand_below_single_range` (confidence `likely`).

`ppc_insts_fp.sail:192-211` marks its own code `UNDEF`, reasoning that below
biased exponent 874 "the operand cannot be represented as a single at all, and
the manual defines no result", and delivers a signed zero by continuing the
denormalising shift.

**What needs confirming:** whether the ch. 10 `stfs` page's shift description
in fact defines the result for this range (the model's comment reads it as
"the natural reading" rather than as a definition). If it does, the stored
bytes are defined and the entry should be deleted — at which point `stfs` of a
very small double becomes a checkable case rather than a marked one.

## Item 6 — CR0 granularity on the undefined divides (over-marked, narrow)

Entries: `divw_undefined_quotient`, `divwu_undefined_quotient`,
`power_divide_undefined_on_overflow` (all `certain`).

The manual leaves CR0's **LT/GT/EQ** undefined on these paths but CR0[SO] is a
copy of XER[SO] and stays defined. v1 names CR fields whole (`cr0`), so the
marking gives up the SO check on these few vectors. Recorded for completeness;
the fix is the same sub-register granularity as item 3.

---

# Judgement calls in the other direction — treated as DEFINED

These are places where the *architecture* leaves something undefined but the
**601 defines it**, so the map does **not** mark them. Getting one of these
wrong makes correct emulators fail, so they deserve the closest reading. Each
is listed in `DEFINED_BY_601` in `entries.py` with its citation.

| id | why it is treated as defined | risk if wrong |
|---|---|---|
| `mffs_high_half` | Table 3-15: the 601 reads the high half of frD as all ones | an emulator writing something else fails |
| `fctiw_high_half` | §3.4.3: the 601 fills 0xFFF80000 | same |
| `sc_srr1_low_half` | ch. 10 SC page: SRR1[0:15] gets instruction bits 16-31 | same |
| `load_store_update_invalid_forms` | ch. 10 lbzu/stwu pages define both asymmetric behaviours | same |
| `lmw_lswi_base_in_range` | §3.5.6: the base register is skipped | same |
| `bcctr_bo2_clear` | ch. 10 bcctrx page defines the decrement/target split | same |
| `cmp_l_bit` | ch. 10 cmp page: "the state of the L operand does not affect the operation of the 601" | same |
| `fp_enabled_exception_suppression` | §5.4.7: the write is *suppressed* — "unchanged" is architected, not undefined | marking it would weaken every enabled-exception vector |

All eight rest on explicit 601 statements quoted in the model source, which is
why they are `DEFINED_BY_601` rather than map entries. The one to re-read first
is `sc_srr1_low_half`, because it is the only one where the vector's expected
value is derived from the instruction encoding rather than stated as a constant.

---

# Known gaps — undefined behaviour NOT in the map

Recorded so that their absence is a decision rather than an oversight.

1. **BAT-entry overlap** (`p601_mmu.sail:38-45`, §6.7.1). Two valid BAT entries
   covering one address give an undefined result "and may include a spurious
   violation of the memory protection mechanism, a machine check exception, or
   a check stop condition"; the model resolves it as "lowest-numbered entry
   wins". This is not a per-instruction condition — it is a property of the
   *input state* — so it does not fit the `(mnemonic, context)` shape. The
   `mmu/` family (the mmu/ family design in spec/FORMAT.md) must simply never generate overlapping BATs.
2. **Invalid instruction forms generally** (the divergence list in spec/FORMAT.md item 1). The model traps
   where the architecture requires boundedly-undefined non-trapping results, for
   every reserved field in every format. That is a whole-vector routing decision
   (`model-choice/`), not an output marking, and belongs to the encodings layer.
3. **Timing-dependent state.** RTC/DEC values are not undefined, they are
   time-varying; the hidden- and timing-state rules in spec/FORMAT.md handles them with the `timing` flag instead.
4. **`mfspr` of an unimplemented SPR** is a defined no-op on the 601
   (§2.2.5, §2.6) — rD is genuinely unchanged, so it is category 2
   ("untouched"), not category 3.
