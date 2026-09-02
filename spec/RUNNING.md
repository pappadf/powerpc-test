# Runner conformance requirements

**Format version 1.0. Status: normative.**

This document defines what a conforming powerpc-test vector runner MUST,
SHOULD and MAY do. The file format itself is specified in
[FORMAT.md](FORMAT.md). The reference runner (`/runners/reference/`) is the
executable definition of this document: where the two disagree, the reference
runner's behavior governs and the prose is fixed.

The key words **MUST**, **MUST NOT**, **REQUIRED**, **SHALL**, **SHALL NOT**,
**SHOULD**, **SHOULD NOT**, **RECOMMENDED**, **MAY** and **OPTIONAL** in this
document are to be interpreted as described in **RFC 2119**.

A "runner" is any program that replays vectors against an implementation under
test (IUT) — a software emulator, the powerpc-sail model itself, or a
bare-metal harness on real 601 silicon.

---

## 1. What the vectors assert

Vectors assert **conformance to the powerpc-sail model**, not to silicon. The
model has not been validated against real 601 hardware. A runner MUST NOT
present a vector failure as proof of an emulator bug without qualification; it
is a disagreement with the model at the recorded `provenance.model.commit`.

---

## 2. The replay procedure

For each vector, a conforming runner MUST perform the following, in order.

1. **Reject unsupported versions.** If the file's top-level `format` has a
   MAJOR version the runner does not implement, the runner MUST refuse the file
   with a diagnostic naming the version. It MUST accept a higher MINOR of a
   MAJOR it implements, ignoring keys it does not recognize
   (FORMAT.md §10).
2. **Establish a base state.** Set every architected state element either to
   its value in `initial`, or — if unlisted — to a randomized value drawn from
   the envelope (§3), or to the mandated default for an envelope-excluded
   element (§3.3). `MSR` MUST be taken from `initial.msr`, which is always
   present.
3. **Place memory.** Apply every `initial.mem` entry. Then apply randomized
   window bytes where permitted (§3.4).
4. **Place the opcode.** Write the four bytes of `opcode`, most significant
   byte first, at `initial.cia`. This is REQUIRED; see §4.
5. **Point the machine at `cia`.** Arrange for the next instruction executed to
   be the one at `initial.cia`. A runner whose IUT has a single program counter
   sets `PC = initial.cia`.
6. **Execute exactly one instruction**, including exception delivery if it
   traps. The runner MUST NOT execute a second instruction, and MUST NOT
   execute the handler at the exception vector.
7. **Compare** every element of architected state and every byte of the test
   memory window against the three output categories (§5).
8. **Report** the result (§9).

A runner MUST NOT allow state to leak between vectors. Either reset all state
between vectors, or set every element explicitly on every replay.

Runners MUST hold time still for the duration of a replay: the decrementer MUST
NOT tick and the RTC MUST NOT advance, except where a `flags.timing` vector
explicitly exercises them (§7). A software runner MUST make this exact; a
hardware runner cannot and SHOULD skip `timing` vectors instead.

---

## 3. The randomization envelope

A conforming runner **MAY** set any architected state element not listed in
`initial` to any value **within the envelope for the vector's family**, freshly
on every replay, and **MAY** replay a vector as many times as it likes.
Randomizing is **RECOMMENDED**: it is what turns the sparseness claim
(FORMAT.md §6.1) from a promise into a test, and the randomized values double
as a free write-set check, since after execution every unlisted element MUST
still hold its randomized value.

A runner that randomizes **MUST** log the seed it used and **MUST** be able to
reproduce an identical run from that seed (§8).

The envelope is defined **per vector family**, not globally. The family is the
tier: `smoke/` and `full/` are the **core** family; `mmu/` is the **mmu**
family; `model-choice/` uses the envelope of whichever family the vector would
otherwise belong to.

### 3.1 Core family — freely randomizable

A runner MAY assign an arbitrary value to any of the following that the vector
does not list in `initial`:

| Element | Notes |
|---|---|
| `gpr0` – `gpr31` | Any 32-bit value. |
| `fpr0` – `fpr31` | Any 64-bit pattern, including signalling NaNs and non-canonical encodings — an FPR is not interpreted until an instruction reads it. |
| `cr0` – `cr7` | Per field, independently. |
| `lr`, `ctr` | Any 32-bit value. |
| `mq` | Any 32-bit value. |
| `sprg0` – `sprg3` | Pure scratch; nothing reads them implicitly. |
| `srr0`, `srr1` | Overwritten by any exception; nothing reads them except `rfi`. |
| `dar`, `dsisr` | Same. |
| `xer.so`, `xer.ov`, `xer.ca`, `xer.cmpb`, `xer.bc` | Per field, independently; unlisted fields only. |
| `fpscr.<field>` | Per field, independently; unlisted fields only. See §3.2 for the one caveat. |
| Window memory | Per §3.4. |

### 3.2 Core family — the FPSCR caveat

`fpscr.rn`, `fpscr.ve`, `fpscr.oe`, `fpscr.ue`, `fpscr.ze` and `fpscr.xe`
change the *result* of floating-point instructions, not merely their status
bits. A correct generator therefore lists every one of them that the
instruction under test consults, and a runner MAY randomize the rest. This
needs no special rule — it is the ordinary sparseness contract — but it is
called out because it is the most likely place for a generator read-set bug to
manifest, and a runner that randomizes FPSCR aggressively is the most likely
place for such a bug to be caught. Runners SHOULD randomize FPSCR fields.

### 3.2.1 `fpscr.vx` and `fpscr.fex` are DERIVED — normative

`fpscr.vx` and `fpscr.fex` are **not stored state**. MPC601UM Table 2-1 says of
each that it "is the logical OR" of other FPSCR bits, that `mtfsf`, `mtfsfi`,
`mtfsb0` and `mtfsb1` "cannot set or clear" it explicitly, and that "this is
not a sticky bit".

Therefore:

- A vector **MUST NOT** list `fpscr.vx` or `fpscr.fex` in `initial`.
- A runner **MUST NOT** randomize them, and **MUST NOT** apply the §3.3
  mandated-default rule to them either. Instead, after establishing all other
  FPSCR bits, a runner **MUST** compute:

  ```
  VX  = VXSNAN | VXISI | VXIDI | VXZDZ | VXIMZ | VXVC | VXCVI
        | VXSOFT | VXSQRT                       (post-601 cores only)
  FEX = (VX & VE) | (OX & OE) | (UX & UE) | (ZX & ZE) | (XX & XE)
  ```

  (VXSOFT and VXSQRT are unimplemented on the 601, where they have no
  element names and contribute nothing; on every later core they are
  ordinary sticky invalid-operation bits and join the OR — FORMAT.md §3.3.)

Randomizing them independently produces an initial state no 601 can be in —
`VX = 0` while `VXSNAN = 1` — and any implementation that derives them, as the
manual describes, then fails on the randomizer's choice rather than on its own
behavior. This was reported by an external 601 core against `mtfsb0`/`mtfsb1`
and would have affected every FPSCR-touching instruction.

`fpscr.fx` is different: it is genuinely sticky and stored, set by an
instruction that causes an exception bit to transition 0 → 1. It remains
randomizable like any other unlisted field.

### 3.3 Core family — excluded, with mandated defaults

The following MUST NOT be randomized. If the vector does not list them, the
runner MUST set them to the default in the table. Defaults are mandated rather
than left to the runner because "hold at a harmless value" is not reproducible,
and because several of these elements silently change instruction outcomes.

| Element | Default when unlisted | Why excluded |
|---|---|---|
| `msr` | — (always listed; REQUIRED in `initial`) | Read by every step for IT/DT/PR/FP/EE/EP; it selects real vs translated mode, privilege, whether FP instructions are available, and the exception prefix. Randomizing it would change the instruction's meaning, not merely its inputs. |
| `sr0` – `sr15` | `0x00000000` | **Read by every data access even with `MSR[DT] = 0`** (FORMAT.md §7.4): `translate_addr` checks the segment `T` bit before `MSR[DT]`, and `nonforced_io_segment()` is consulted unconditionally by `lwarx`, `stwcx.`, `lscbx`, `dcbz` and every FP load/store. A random `T = 1` segment turns an ordinary load into a data access exception. |
| `sdr1` | `0x00000000` | Locates the hashed page table. Irrelevant with translation off, decisive in `mmu/`; holding it fixed keeps the two families' state disciplines identical. |
| `batu0` – `batu3`, `batl0` – `batl3` | `0x00000000` | Consulted only with translation on, but a valid BAT (`batl[V]`) that matched would silently relocate an address. |
| `hid0` | `0x00000000` | `HID0[LM]` selects little-endian mode, which changes the addressing of every access and the alignment-fault rules wholesale. `CE`/`EM` gate checkstop behavior. Note this is **not** the 601 reset value (`0x80010080`), deliberately: the reset value's `CE` bit affects nothing a vector can reach, and zero is easier to state and reproduce. |
| `hid1` | `0x00000000` | `HID1[RM] = 0b10` plus an `M` of `010`/`110` arms the IABR instruction breakpoint, which takes a run-mode exception *instead of executing the instruction*. |
| `iabr` | `0x00000000` | Compare address for the above. |
| `dabr` | `0x00000000` | `DABR[SA] ≠ 0b00` arms the data address breakpoint, which is compared **before translation and independently of `MSR[DT]`** and inhibits the access entirely, producing a DSI with DSISR bit 9. |
| `pir` | `0x00000000` | Processor ID tag. Readable by `mfspr`; on real hardware a runner may be unable to change it, so pinning it keeps software and hardware runners comparable. |
| `ear` | `0x00000000` | `EAR[E]` gates `eciwx`/`ecowx`: with `E = 0` they take a DSI with DSISR bit 11, with `E = 1` they reach an unmodelled device. |
| `dec` | `0x00000000` | Free-runs on real silicon; a decrementer that reaches zero with `MSR[EE] = 1` delivers an asynchronous exception, which is out of scope. |
| `rtcu`, `rtcl` | `0x00000000` | Free-run on real silicon. |
| `fpscr.ni` | `0x0` | Post-601 cores only. Enables the non-IEEE mode, whose semantics (flushing denormalized results) the model does not implement — the bit is state only. A randomized `NI = 1` would make an implementation that honours the mode diverge from a vector asserting IEEE results. `vxsoft` and `vxsqrt`, by contrast, are ordinary randomizable sticky bits (§3.2.1). |
| `reservation` | `{"valid": false}` | A stray reservation changes `stwcx.` from "fails, writes CR0" to "stores". Not randomizable in either direction. |
| `DEC_pending`, `ext_int_pending` | `false` | Model-internal latches, not representable in v1 (FORMAT.md §12). Vectors do not test asynchronous interrupt delivery. |
| Memory outside the window | untouched | The harness's own code, stack and handlers live there. |

### 3.4 Core family — memory randomization

Within the test memory window declared by `provenance.mem_window`, a runner
MAY set any byte to a random value **except**:

- bytes covered by an `initial.mem` entry, and
- the four bytes `[cia, cia+4)` holding the opcode.

Byte-granular randomization is permitted in the core family because
translation is off: there is no page-table, R/C-bit or PTE machinery that could
be disturbed. Randomized bytes are then subject to the untouched rule (§5): any
byte not covered by `final.mem` and not named in `undefined` MUST still hold
its randomized value after the step.

A runner MUST NOT randomize memory outside the window, and MUST NOT require
memory outside the window to be readable.

### 3.5 The `mmu/` family

For `mmu/`-family vectors the envelope is narrower, because the translation
state *is* the input under test:

- `msr` (with `IT`/`DT` set), `sr0` – `sr15`, `sdr1`, and all four BAT pairs
  are **listed input** and MUST NOT be randomized. They have no defaults; a
  well-formed `mmu/` vector lists every one it depends on.
- Memory randomization is **page-granular, not byte-granular**: a runner MUST
  NOT randomize any byte inside a 4 KiB physical page that the vector touches.
  A page is touched if it contains any `initial.mem` or `final.mem` byte, any
  address named in `accesses`, the opcode at `cia`, or any part of the hashed
  page table located by `sdr1`. Bytes in untouched pages inside the window MAY
  be randomized.
- Everything in §3.1 that is not translation state remains freely
  randomizable.

### 3.6 On real hardware

On real 601 silicon the envelope shrinks further: some state has privileged
side effects, some cannot be pinned at all, and `DEC`/`RTC` free-run. The
hardware runner documents its own subset in `/hardware/`. This is a
documentation concern, **not** a format change: a hardware runner that
randomizes less is still conforming, because randomization is MAY, not MUST.

---

## 4. Opcode placement is the runner's job

The four opcode bytes are **not** carried in `initial.mem`. A conforming runner
**MUST** write them at `initial.cia`, most significant byte first, before
executing (decision D1; FORMAT.md §5).

A runner **MUST NOT** inject the instruction into a decode latch while leaving
memory unchanged. The 601's alignment-exception DSISR is a re-encoding of the
excepting instruction word (`dsisr_align_image`), so an IUT that never fetched
the word cannot produce the right DSISR; and real hardware fetches from `CIA`
regardless.

A runner **MUST NOT** treat the instruction fetch as a checkable memory access.
`accesses` never lists it (FORMAT.md §4.5), and an IUT that prefetches, caches
or fetches a whole cache line is still conforming.

---

## 5. The three output categories

For each element of architected state and each byte of the test memory window,
after executing the instruction, exactly one of the following applies. A
conforming runner **MUST** implement all three.

1. **Specified** — the element is listed in `final` with a value. The runner
   **MUST** verify that it equals that value.
2. **Untouched** — the element is listed in neither `final` nor `undefined`.
   The runner **MUST** verify that it equals whatever value it held
   immediately before execution, including a runner-randomized value.
3. **Clobbered-undefined** — the element is listed in `undefined`. The runner
   **MUST NOT** check its value and **MUST NOT** assume it is unchanged. It
   **MUST NOT** report a difference there as a failure, and **SHOULD NOT**
   report it at all except under an explicit diagnostic mode.

Category 2 is not optional. A runner that checks only the elements named in
`final` is **not conforming**: verifying that nothing else moved is half the
value of the suite, and it is the half that catches spurious writes.

Comparison granularity **MUST** follow the vocabulary. `cr` is compared field
by field, `xer` and `fpscr` field by field, `gpr`/`fpr`/`sprg`/`sr`/`batu`/
`batl` element by element, and memory byte by byte. A runner **MUST NOT**
compare whole `CR`, `XER` or `FPSCR` words against a vector that specifies only
some fields — the unlisted fields are category 2 and are compared against their
pre-execution values, which under randomization are not zero.

A runner **MUST** treat elements it cannot observe in its IUT as a hard error,
not as a pass. If an emulator has no `MQ`, a vector that specifies `mq` cannot
be run and **MUST** be reported as unsupported rather than passing.

---

## 6. Exception outcomes

A vector whose `exception` field is non-null describes a trap as a normal
outcome (the exceptions-are-outcomes rule in spec/FORMAT.md).

- The runner **MUST** treat it as an ordinary state comparison. `final.nia`,
  `final.srr0`, `final.srr1`, `final.msr` and, where present, `final.dar` and
  `final.dsisr` are compared exactly like any other output.
- The runner **MUST NOT** implement a separate "exception expected" code path,
  and **MUST NOT** require the IUT to signal the exception out of band.
- The runner **MUST NOT** execute the handler at the exception vector, and
  **MUST NOT** require memory at that address to be initialized.
- The runner **SHOULD** use the `exception` object only for reporting and
  filtering. It is redundant with `final` (FORMAT.md §4.6); a runner that
  checks it as well as `final` is conforming but is doing the same work twice.
- A vector with `"exception": null` asserts that **no** exception was taken. A
  runner **MUST** fail the vector if its IUT took one, even if the final state
  otherwise matches.

Exception-taking core-family vectors always have `MSR[EP] = 0` and therefore
vector to `0x00000100`–`0x00002000`. `MSR[EP] = 1` vectors are non-normative
and live in `model-choice/` (§8), because `0xFFF0_xxxx` is ROM space on a real
Power Mac and no handler can be installed there.

### 6.1 The cold-TLB rule for `mmu/` vectors

The model has no TLB: it walks the page table afresh on every access and
rewrites the R and C bits every time. Real 601 silicon consults its unified TLB
and updates R/C only on a TLB reload. For a single instruction the two agree
**only from a cold TLB**.

A runner executing `mmu/`-family vectors on real 601 silicon **MUST** invalidate
the entire TLB (`tlbie` over the whole range, or a full flush) immediately
before every such vector. With that rule, one instruction from a cold TLB is
equivalent to model behavior. Software runners whose IUT has no TLB, or whose
TLB is coherent by construction, need do nothing.

A runner **MUST NOT** apply this rule by skipping `mmu/` vectors silently; an
inability to flush the TLB **MUST** be reported as unsupported.

---

## 7. `flags.timing`

`flags.timing == true` means the vector pins `dec`, `rtcu` or `rtcl` in
`initial` and therefore depends on counters that free-run on real hardware.

- Software runners **SHOULD** run `timing` vectors normally, holding time
  still for the duration of the step.
- Hardware runners **MAY** skip `timing` vectors, and **MUST** report them as
  skipped rather than passed.
- A runner **MUST NOT** silently substitute a live counter value for the pinned
  one.
- A runner **MUST** ignore `flags` members it does not recognize (FORMAT.md
  §4.9). `flags` is the format's extension point; an unknown flag is not an
  error.

---

## 8. `model-choice/` is not conformance

A conforming runner **MUST NOT** treat the result of a vector from a file with
`provenance.normative == false` as a conformance pass or failure (decision D6).

- Such results **MUST** be reported in a separate, clearly labelled category —
  the reference runner calls it `informative`.
- They **MUST NOT** contribute to the process exit status.
- A runner **SHOULD** still run them and report agreement/disagreement, because
  the disagreements are exactly the interesting data: they are places where the
  model made a choice the architecture did not require.

A runner **MUST** determine normativity from `provenance.normative`, not from
the directory name. The directory name is a convention; the header is the
contract.

---

## 9. Seeds, replays and reproducibility

- A runner that randomizes **MUST** accept a seed as input and **MUST** log the
  seed it used, whether supplied or self-chosen.
- Given the same seed, the same vector file, the same replay count and the same
  IUT, a runner **MUST** produce identical results — identical randomized
  values, in identical order, with identical output. There is no permitted
  source of nondeterminism.
- A runner **SHOULD** accept a replay count *N* and **SHOULD** default to
  *N* > 1. Each replay **MUST** draw fresh envelope values; replaying with the
  same values *N* times tests nothing new.
- The seed **MUST** be reported in the failure output for every failing vector,
  together with the replay index, so that a single failing replay can be
  reproduced in isolation.
- A runner **SHOULD** derive per-vector randomization from a stream that is a
  function of (seed, vector index, replay index) only, so that a failing replay
  can be reproduced without re-running the vectors before it.

---

## 10. Report format

A conforming runner **MUST** report, per vector, a pass/fail/skip verdict and,
for a failure, **the first differing state element**: its name, the expected
value and the observed value.

- Element names in reports **MUST** use the flat vocabulary of FORMAT.md §3.1
  (`gpr5`, `cr0`, `xer.ca`, `fpscr.fprf`, `mem:0x00100010+4`). Runner-invented
  names defeat the purpose.
- "First" **MUST** be deterministic. The ordering **MUST** be the order of the
  flat-name table in FORMAT.md §3.1, with memory last and ascending by address.
  Two runs of the same failure must name the same element.
- Values **MUST** be printed in the format's own hex encoding, zero-padded to
  the element's width.
- A runner **SHOULD** additionally report the total number of differing
  elements, so a user can tell a single wrong flag from wholesale divergence.
- A runner **SHOULD** report `name`, `opcode` and `asm` from the vector, and
  the file's `provenance.model.commit`, so a bug report identifies which model
  revision is being disagreed with.
- A runner **MUST** distinguish these verdicts: `pass`, `fail`, `skip` (a
  vector the runner chose not to run, e.g. `timing` on hardware),
  `unsupported` (a vector the runner cannot run, e.g. state the IUT lacks), and
  `informative` (a `model-choice/` vector, §8).
- The process exit status **MUST** be non-zero if any vector's verdict is
  `fail` or `unsupported`, and **MUST** be zero if every verdict is `pass`,
  `skip` or `informative`.
- A runner **SHOULD** offer a machine-parsable output mode (one JSON object per
  vector on stdout is RECOMMENDED) in addition to human-readable output.

---

## 11. Conformance checklist

A runner author can work straight through this list. Every item is a MUST
unless marked.

**Loading**

- [ ] Accept `.json.gz` (gzip) and, SHOULD, plain `.json`.
- [ ] Reject a file whose top-level `format` MAJOR is unimplemented, with a
      diagnostic.
- [ ] Accept a higher MINOR and ignore unrecognized keys.
- [ ] Accept lower-case hex and ignore `_` separators inside hex strings.
- [ ] Read `provenance.mem_window` and use it — do not hard-code
      `0x00100000`/`0x00010000`.
- [ ] Read `provenance.normative` and route non-normative files to the
      informative category.

**Setup, per replay**

- [ ] Set every element listed in `initial`.
- [ ] Set every envelope-excluded element to its mandated default when
      unlisted (§3.3).
- [ ] Randomize unlisted, freely-randomizable state (SHOULD) from a seeded,
      reproducible stream.
- [ ] Apply `initial.mem`.
- [ ] Write the 4 opcode bytes at `initial.cia`, big-endian.
- [ ] Point the machine at `initial.cia` (do not set `nia` from the vector).
- [ ] Leave `DEC_pending` and `ext_int_pending` clear; hold time still.

**Execution**

- [ ] Execute exactly one instruction, including exception delivery.
- [ ] Do not execute the exception handler.

**Comparison**

- [ ] Category 1: every element in `final` equals its stated value.
- [ ] Category 2: every other element, and every window byte, is unchanged
      from its pre-execution value.
- [ ] Category 3: every element in `undefined` is neither checked nor assumed
      unchanged.
- [ ] Compare `cr`, `xer` and `fpscr` field by field, never as whole words.
- [ ] Compare `final.nia` against the IUT's post-step program counter; do not
      expect `cia` in `final`.
- [ ] Treat a non-null `exception` as ordinary state comparison, and a null
      `exception` as an assertion that no exception occurred.
- [ ] Report state the IUT cannot represent as `unsupported`, never as `pass`.

**`mmu/` only**

- [ ] Do not randomize translation state.
- [ ] Randomize memory page-granularly, never inside a touched page.
- [ ] On real silicon, invalidate the TLB before every vector.

**Reporting**

- [ ] Per-vector verdict from {`pass`, `fail`, `skip`, `unsupported`,
      `informative`}.
- [ ] On failure: first differing element by the canonical ordering, with its
      flat name, expected value and observed value.
- [ ] Log the seed and the replay index.
- [ ] Exit non-zero iff any `fail` or `unsupported`.
- [ ] Never let a `model-choice/` result affect the exit status.
