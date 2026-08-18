# Integrating powerpc-test vectors into your emulator

For emulator authors. **You do not need Sail, the model, this repository's
submodule, or any of its build tooling** — a released tier is a directory of
gzipped JSON files and the reference runner is portable C with no dependencies
beyond libc and zlib.

If you have used [SingleStepTests](https://github.com/SingleStepTests) (né Tom
Harte's ProcessorTests) for the 68000 or 6502, this will feel familiar: per-
opcode JSON files with `initial` and `final` state. One thing is deliberately
different, and it is the interesting part — see §3.

> **Status: no tier has been released yet.** The vector format and the
> reference runner are being built (see [TODO.md](TODO.md); the first tagged
> smoke tier is milestone M3.8). This document describes the contract you will
> integrate against, so you can plan for it and push back on it early — that
> feedback is more valuable now than after v0.1.0 ships. Where it describes a
> release artifact that does not exist yet, it says so.

---

## 1. Read this before you trust a single vector

These vectors are generated from the [`powerpc-sail`](https://github.com/pappadf/powerpc-sail)
formal model of the PowerPC 601. That model **has not been validated against
real 601 silicon.** Its own checks are synthetic: it typechecks, it runs a few
dozen hand-written assembly programs, it exercises its disassembler.

Three consequences, and they are the whole reason this section is first:

1. **A vector asserts conformance to the model, not conformance to hardware.**
   Passing means your emulator agrees with a careful, manual-derived formal
   model. That is a strong and useful statement. It is not the same as "matches
   a real 601".

2. **The model contains bugs, and so do the vectors derived from it.** They are
   **versioned, correctable data artifacts** — exactly as SingleStepTests'
   vectors were shipped, found wrong in places by the community, and corrected
   across releases. Every released file carries a provenance block naming the
   exact model commit it came from, so you always know which revision you are
   disagreeing with.

3. **When your emulator disagrees, it is genuinely uncertain who is wrong.** Do
   not assume the vector is right and grind your emulator until it matches. If
   you have hardware knowledge, silicon, or a well-tested emulator, your
   disagreement is *evidence*, and we want it: it is how the model gets better.
   See §6.

Eventually a bare-metal runner on real 601 hardware (the hardware-runner design in hardware/README.md) will upgrade
the claim from "conformance to the model" to "conformance to silicon", and
those results flow back upstream as the hardware validation powerpc-sail's own
README asks for. Until then, the framing above is exact.

---

## 2. The format in five minutes

### 2.1 Getting a tier

Tiers ship as GitHub Release assets (they will be at
`github.com/pappadf/powerpc-test/releases`; nothing is published yet):

| Tier | Size | What it is |
|---|---|---|
| `smoke` | small, seconds to run | the minimized coverage-closure set — run this in your CI on every commit. Also lives in-tree under `vectors/smoke/` |
| `full` | hundreds of MB | thousands of vectors per instruction, SingleStepTests scale |
| `mmu` | later | translation-on vectors, where the MMU state is the point |
| `model-choice` | later | **non-normative** — cases where the model picks one legal answer among several, or diverges knowingly. Never treat these as pass/fail conformance |

One gzipped JSON file per instruction mnemonic (`add.json.gz`,
`fmadds.json.gz`, `lscbx.json.gz`). Each file is a **single JSON object** with
three keys — `format`, `provenance`, `vectors` — so a file can never be
separated from the header that says where it came from.

* **`format`** is a `MAJOR.MINOR` string (`"1.0"`). The reader rule is simple
  and worth implementing on day one: **accept any `1.y`, ignoring keys you do
  not recognise; reject a MAJOR you do not implement, and say so rather than
  guessing.** A MINOR bump only ever adds optional things.
* **Filenames are escaped, and are not authoritative.** Any character outside
  `[a-z0-9]` is escaped; in the 601 set that is only a trailing `.`, written
  `_dot` — so `stwcx.` lives in `stwcx_dot.json.gz`, and `addic.json.gz` and
  `addic_dot.json.gz` are two *different* instructions. Read the mnemonic from
  `provenance.instruction`, which holds the unescaped string.

### 2.2 A vector

```json
{
  "name": "add. 0000",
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
  "reads":  ["cia", "gpr3", "gpr4", "xer.so"],
  "writes": ["nia", "gpr5", "cr0"],
  "undefined": [],
  "accesses": [],
  "exception": null,
  "flags": { "timing": false }
}
```

Six things to internalise:

* **Every value is a hex string**, zero-padded to the element's full width.
  JSON numbers cannot hold 64-bit FPR values safely, so nothing is a number.
* **`initial` lists only what the instruction's result depends on.** Everything
  else is *unlisted*, and unlisted means something specific — §3.
* **Sub-register granularity is by named field.** `cr` is indexed by field
  `"0"`–`"7"`; `xer` splits into `so`/`ov`/`ca`/`cmpb`/`bc`; `fpscr` splits into
  its named fields. The complete table of element names, widths and bit
  positions is in [docs/DECISIONS.md §3](docs/DECISIONS.md) — implement it once
  as a static table (~40 entries) and you are done.
* **`msr` is always fully specified** and is never randomizable. Core vectors
  run with translation off (`MSR[IT] = MSR[DT] = 0`, the manual's IR/DR) and
  big-endian, so you do not need an MMU to run them.
* **Memory is sparse, byte-granular, and physical**: `mem` entries are
  `{"addr": "0x...", "bytes": "hex"}` (`accesses` separately lists the reads
  and writes the instruction performed, with widths — **unordered**, because
  the model has no bus or timing model). Every address a core vector touches lies
  inside a 64 KiB test memory window (default base `0x00100000`), recorded in
  the file's provenance. This exists so real hardware, which has ROM and MMIO
  at fixed physical addresses, can run the same vectors.
* **`exception` is an outcome, not a failure.** A vector whose instruction
  traps lists the vector address taken, the written `SRR0`/`SRR1`, `DAR`/`DSISR`
  where applicable, and the MSR transformation, with `final.nia` at the
  exception vector. Alignment, program, `sc`, `tw`, FP-unavailable and DSI cases
  are a large, bug-prone slice of behaviour and they are tested like any other.

### 2.3 Three output categories, not two

For every element of architected state, after the instruction, exactly one of:

1. **Specified** — listed in `final` with a value. It must equal that value.
2. **Undefined** — named in the `undefined` list. It *was* written, but the
   architecture does not define with what. **Do not check its value, and do not
   assume it unchanged.** (The 68k suites hit exactly this with undefined flag
   bits; the format has it from day one.)
3. **Untouched** — listed nowhere. It must hold whatever value it had before
   the instruction executed.

Category 3 is what makes the write-set checkable for free — see next section.

---

## 3. The sparseness contract, and why you should turn randomization *on*

This is the one place the format departs from the SingleStepTests model, and
it is the project's main advantage over fixed-full-state suites. It is worth
the two minutes it takes to understand.

A vector does not pin the whole register file. It lists only the state the
result depends on. The semantics of omission is a **universally quantified
claim**:

> For **all** values of unlisted state, executing this instruction from this
> input state produces exactly this output state, and modifies nothing else.

That is a strictly stronger statement than "from *this* full machine state you
get *that* full machine state" — and it hands you a free verification lever:

**A conforming runner MAY set every unlisted element to any value, on every
replay, as many times as it likes.** You SHOULD, and the reference runner does
by default.

Why this catches bugs a fixed-state suite cannot:

* An emulator that decodes the wrong source register reads a register the
  vector never listed. With a fixed full state, that register might happen to
  hold a value that produces the right answer — the vector passes by
  coincidence. With randomization, it fails almost surely, on the first replay
  or the second.
* Spurious flag dependencies (consulting `XER[CA]` for an instruction that does
  not, reading a CR field that is not an input) fail the same way.
* **The randomized state doubles as an output check.** Anything you randomized
  and the vector did not list must still hold your random value afterwards. So
  every replay verifies the *write-set* — that the instruction did not clobber
  something it should not have — with no extra work and no extra data in the
  file.

The counterintuitive part is that this makes the vector *smaller and stronger
at the same time*, and that a failure under randomization is a real bug even
though the "same" vector passes with randomization off. It is not flakiness.

**The randomization envelope is bounded**, and the bounds matter — see
`spec/RUNNING.md` for the normative list. In outline: unlisted GPRs, FPRs, CR
fields, LR, CTR, MQ, SPRG0–3, SRR0/SRR1, DAR, DSISR, unlisted XER and FPSCR
fields, and memory outside any page the vector touches are **freely
randomizable**. `MSR` (always fully specified), the MMU registers, the
debug/mode registers (HID0/HID1/IABR/DABR), the time registers, PIR, EAR and
the reservation are **held** at vector-specified or safe values. Randomizing
those would change what instruction is even executing.

**When you hit a failure, re-run with randomization off.** If it still fails,
it is a plain disagreement about the instruction's semantics. If it only fails
with randomization on, you have found either a read-set bug in your emulator or
a missed input dependency in the generator — and we very much want to know
which, because the latter is our bug and it is the one failure mode this design
has to work to avoid (the sparseness contract in spec/FORMAT.md).

---

## 4. Adapting the reference runner

`runners/reference/` is portable C with no dependencies beyond libc and zlib,
and it is **the executable definition of the spec**: where `spec/FORMAT.md` is
ambiguous, what the reference runner does is the answer. Adapting it is the
supported path, and it means you never have to write a vector loader,
randomizer, comparator or failure reporter.

The shape of the work:

1. **Replace the `step()` shim** with a call into your emulator. Everything
   else — decompression, JSON parsing, the state vocabulary, envelope
   randomization, the three output categories, exception checking, the failure
   report — is done for you.
2. **Implement two directions of state transfer**: load a full architected
   state into your core, and read it back out. The runner hands you every
   element it randomized as well as every element the vector listed, so your
   "set state" path needs to cover the whole inventory in DECISIONS §3, not
   just what a given vector mentions.
3. **Place the opcode yourself.** The vector's `opcode` field holds the four
   instruction bytes and they are **not** repeated in `initial.mem`: a runner
   must write them at `cia` before executing (DECISIONS D1). This is normative,
   and it is the single most likely thing to get wrong on day one — the model
   really fetches from `cia`, and so does real hardware.
4. **Execute exactly one instruction**, including exception delivery if it
   traps.
5. Build and run:

```sh
make -C runners/reference
runners/reference/ppcvec --seed 12345 --replays 8 path/to/smoke/
```

If your emulator is not C, the runner is small enough to port, and the format
is plain JSON — plenty of people will write their own loader. If you do, work
from `spec/FORMAT.md` and `spec/RUNNING.md`, and treat the reference runner as
the tie-breaker.

### Requirements on any conforming runner

From `spec/RUNNING.md`, in brief: you MUST implement the three output
categories; MUST treat exception vectors as ordinary comparisons; MUST NOT
check values listed as `undefined`; MUST report per-vector pass/fail plus the
first differing state element; SHOULD randomize within the envelope, and MUST
log the seed when you do.

---

## 5. Interpreting a failure

The runner reports the **first differing state element**. Work down this list
before concluding the vector is wrong — most first-day failures are one of the
first four:

1. **Did you place the opcode bytes at `cia`?** (§4.3.) A missing fetch usually
   presents as an illegal-instruction or wildly wrong `nia`.
2. **Endianness.** Core vectors run big-endian (the 601's `HID0[LM]` little-
   endian mode is held off). Hex strings are values, not byte streams; `mem`
   `bytes` *are* a byte stream, in address order.
3. **Are you comparing an element the vector marked `undefined`?** Those are
   written with architecturally undefined values. Any comparison against them
   is wrong, and it will look like a "nearly passing" flag mismatch.
4. **Sub-register granularity.** Comparing whole-word `XER` or `CR` against a
   vector that specifies only `xer.ca` or `cr0` will fail on bits the vector
   never claimed anything about.
5. **Does it reproduce with randomization disabled?** (§3.) The answer changes
   the diagnosis completely, and it is the first thing an issue report is asked
   for.
6. **Is it a `timing` vector?** Files flag vectors that read the RTC or DEC
   with `"flags": {"timing": true}`. Those counters advance on their own on
   real hardware; the model freezes them. If your emulator ticks them, skip
   these or special-case them.
7. **Is it from `model-choice/`?** That family is explicitly non-normative:
   invalid instruction forms (the model traps; the architecture says the result
   is boundedly undefined) and `MSR[EP]=1` exception vectors. Disagreement
   there is expected and is not a conformance failure.

---

## 6. Reporting a disagreement

**Please report it.** A disagreement is one of: a bug in your emulator (fine —
the suite did its job), a bug in the model (valuable — it flows upstream and
improves the model for everyone), or a bug in the generator (the most important
one to catch). We cannot tell which from a report that says "add. fails".

Open a **"Vector disagreement"** issue and give it:

* the vector file and the vector's `name`, and the tier;
* the **provenance block** from the file's header, verbatim — it names the
  generator and model commits, so we know exactly which revision you are
  disagreeing with;
* which emulator, and its version;
* the **first differing element**, with expected and actual values;
* **whether it reproduces with randomization disabled**, and the seed if not.

That set is the difference between a triage that takes ten minutes and one that
takes a week. The issue template asks for exactly these fields.

If you have evidence from **real 601 silicon**, say so prominently. Hardware
evidence outranks the model, by design (the honest-framing rule in README.md, §11), and that report will be
treated as a model bug until proven otherwise.

---

## 7. Explicitly out of scope

So you do not go looking for them:

* **Cycles and timing.** The model has no bus or timing model. Memory accesses
  are reported as an unordered set with widths; there is no transaction
  ordering and no cycle counts.
* **Asynchronous interrupt delivery.** External interrupts and decrementer
  interrupts are not tested by single-instruction vectors; the hidden pending
  latches are forced to benign values.
* **Caches.** `dcbz` has its architectural effect; other cache ops are no-ops
  in the model. There is no cache state to compare.
* **The reservation address.** `stwcx.` on the 601 succeeds based on the
  *existence* of a reservation, not on address match, so the reserved address
  is not observable from a single processor and the format carries only
  `{"valid": bool}` (DECISIONS §1). Multiprocessor behaviour is not modelled.
* **Multi-instruction sequences.** One instruction per vector, always. Nothing
  here tests pipelining, serialization or ordering between instructions.
