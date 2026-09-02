# The single-step harness

`build/ppc_p601_harness` in the `powerpc-sail` submodule: a C driver linked
against the Sail-generated PowerPC 601 model that executes **one instruction
per command** and reports, exactly, what that instruction did — the whole
architected state afterwards, which state elements it wrote, and which
physical addresses it read, wrote and fetched.

This is milestone M0 of powerpc-test. It implements the wire protocol of
[`docs/DECISIONS.md` §4](../docs/DECISIONS.md) over the canonical state
vocabulary of §3. Where the implementation deviates from that document, §7
below says so and why; all but one are either forced by the model or an
addition a §4-conformant caller can ignore.

> **The exception, and the one thing to read if you are updating a caller:
> [§7.13](#7-deviations-from-decisionsmd-4-and-why). `FW` is now a true
> write-set rather than a change-set** — an instruction that writes a register
> with the value it already held now appears, and every exception reports
> `FW msr`, `FW srr1` and `FW reservation` whether or not they moved. The set
> only ever grew, so nothing that used to be reported has gone away.

---

## 1. Build and invoke

```sh
export PATH=/opt/sail/bin:$PATH        # Sail 0.20.2 is not on PATH by default
cd powerpc-sail
make harness                           # -> build/ppc_p601_harness
make harness-cov                       # -> build/ppc_p601_harness_cov
make harness-test                      # the self-test, incl. a throughput number
```

```sh
build/ppc_p601_harness  < commands  > responses
```

No configuration, no flags needed. It reads commands on stdin and writes
responses on stdout until `QUIT` or EOF. **One process handles any number of
vectors**, which is the point: process startup is ~5 ms and a vector is ~14 µs,
so a process per vector would cost two orders of magnitude (§8).

Options:

| Option | Meaning |
|---|---|
| `--elements` | print every element name, in canonical order, and exit (149 lines on the 601; the later cores add their own registers and the post-601 FPSCR bits — 164/163/167/170 for p603/p604/p604e/p750) |
| `--help` | usage |

The coverage binary takes three more; see §6.

`--elements` is the cheap way for a runner or generator to assert that its own
static element table agrees with the harness's.

---

## 2. Commands (stdin)

```
RESET                     zero all architected state and clear all memory
SET <elem> <hex>          set one element, flat names from DECISIONS §3.2
MEM <addr> <hexbytes>     write bytes at a physical address
OPCODE <hex>              place the 4 opcode bytes at the current cia
STEP                      execute exactly one instruction, emit a response
QUIT                      exit
```

`SET` and `MEM` accumulate; `STEP` consumes them. State persists across `STEP`,
so a caller that wants vector independence must `RESET` — and the self-test
checks that a `RESET` really does make one vector invisible to the next.

Blank lines and lines whose first non-blank character is `#` are ignored (an
addition, §7.10).

Hex arguments take an optional `0x`/`0X` prefix and tolerate `_` separators, as
DECISIONS §3.1 requires of readers. Values are accepted in either case.

### The usual shape of one vector

```
RESET
SET cia 0x00100000
SET gpr3 0x00000005
SET gpr4 0x00000007
MEM 0x00100010 DEADBEEF
OPCODE 0x7CA32215
STEP
```

**`OPCODE` must come after `SET cia`** — it writes at the address the next
`STEP` will fetch from, and `SET cia` is what establishes that address.

### `cia`, `nia` and where the instruction runs

The model's `step()` begins with `CIA = NIA`, so it is `NIA` that decides which
instruction runs. The harness resolves this without touching `step()`:

> **`SET cia X` sets both `CIA` and `NIA` to X.**

That makes `cia` mean what a test vector means by it — "the address of the
instruction under test" — while `step()` stays completely unmodified (decision
D1: real fetch, real `cur_instr` latch, real decode). `SET nia` after `SET cia`
overrides `NIA`, which is how you ask for anything else; on its own, `SET nia`
is honoured as a plain register write and is what actually selects the
instruction.

`OPCODE` writes at `NIA` for the same reason. After `RESET` or `SET cia` the
two registers are equal, so this is literally "at the current `cia`"; after a
`STEP` they are not, and writing at `CIA` would overwrite the instruction just
executed while the next step fetched whatever happened to sit at `NIA`.

Consequences:

- **`nia` always appears in `FW`.** Every step writes it; it is reported
  unconditionally rather than by diff, so that a branch-to-self does not hide
  it. This is the reporting rule DECISIONS §4.2 left to the implementation.
- **`cia` is reported only when it changed, and normally does not appear** —
  `step()` writes it on every step, but `CIA` was already equal to `NIA` when
  the step began, so that write changes nothing. It is the one element exempt
  from the write-set rule of §7.13, for the reason given in §7.2: `cia` is a
  vector's *input*. It *does* appear when an asynchronous
  interrupt is delivered: `check_interrupts()` runs at the top of `step()` and
  redirects `NIA` to the vector *before* that assignment, so `CIA` lands on the
  vector and the handler's first instruction executes in the same step. A
  caller must treat `FW cia` as "this step was not a plain single instruction"
  and discard the vector. With the default state (`MSR[EE]=0`, both latches
  clear) it cannot happen.
- Consecutive `STEP`s run consecutive instructions, exactly as a program
  would, with no special handling — `OPCODE`, `STEP`, `OPCODE`, `STEP` runs two
  instructions at successive addresses.

### `RESET` is zero, not the model's reset

`RESET` zeroes every element of the vocabulary, plus the interrupt latches, the
reservation, the instruction latch and the halt/checkstop flags, and clears all
memory. It deliberately does **not** call the model's `reset()`, which would
give the 601's architectural power-on state (`MSR[ME]=1`, `MSR[EP]=1`,
`HID0=0x8001_0080`, `NIA=0xFFF0_0100`).

Zero is the right base for vectors, and it happens to be exactly the
configuration DECISIONS §5 assumes:

- `MSR[EP]=0` → exception vectors at `0x0000_0n00`, inside the reserved low
  range, not at `0xFFF0_xxxx`;
- `MSR[PR]=0` → supervisor, so privileged instructions are testable;
- `MSR[IT]=MSR[DT]=0` → translation off, so effective address = physical
  address and the memory window means what it says;
- `HID0[LM]=0` → big-endian.

A vector that wants any of these different sets them explicitly, which is what
"MSR is always fully specified" (§3.1) means anyway.

---

## 3. Response to `STEP` (stdout)

Exactly the lines of DECISIONS §4.2, in the order listed there:

```
S <elem> <hex>            every element of §3.2, in canonical order (149 lines on the 601)
M <addr> <hexbytes>       every byte range the step changed, coalesced
FW <elem>                 every element the step wrote
FMR <addr> <width>        every data read,  width in bytes, decimal
FMW <addr> <width>        every data write
FF <addr> <width>         every instruction fetch
FTR <addr> <width>        every page-table-walk read      (addition, §7.14)
FTW <addr> <width>        every page-table-walk write     (addition, §7.14)
EXC none | EXC <hex>      the vector of the exception taken, if any
HALT <hex>                only if the step hit the halt convention
DONE
```

`DONE` is followed by a flush, so a caller driving the harness synchronously
over a pipe never deadlocks.

There is no `FR` (register read) line: read-sets are the generator's job, by
differential probing (decision D4). The harness reports only what it can
observe exactly.

### Hex formatting

Values are uppercase, `0x`-prefixed, zero-padded to the element's full width in
hex digits — `ceil(bits/4)`:

| element | width | example |
|---|---|---|
| `gpr5`, `cia`, `msr`, `sr3`, `batu0` … | 32 | `0x0000000C` |
| `fpr1` | 64 | `0x3FF0000000000000` |
| `cr0` … `cr7` | 4 | `0x4` |
| `xer.so`, `xer.ov`, `xer.ca`, all 1-bit `fpscr.*` | 1 | `0x1` |
| `xer.cmpb` | 8 | `0xA5` |
| `xer.bc` | 7 | `0x1F` |
| `fpscr.fprf` | 5 | `0x08` |
| `fpscr.rn` | 2 | `0x3` |
| `reservation` | 1 | `0x1` (`0x0` = no reservation) |

`M` lines carry a bare byte string with **no** `0x` prefix — it is a sequence of
bytes, not a scalar (§7.4).

### What each footprint line means, exactly

- **`FW`** is a true **write**-set, not a change-set (§7.13). It comes from a
  hook the model calls at every register write (`harness_note_write`,
  `model/ppc_harness.sail`), so an instruction that writes a register with the
  value it already held **does** appear. Entries are per *named element*, so
  sub-fields stay exact: an instruction that sets carry reports `FW xer.ca` and
  nothing else of XER. The state diff is still computed and unioned in as a
  cross-check — if it ever shows an element the hook did not claim, the response
  carries `ERR write-tracking-gap` (§5) and the write-set is not to be trusted.
- **`FMR`/`FMW`/`FF`** come from hooks at `phys_read`/`phys_write`/`phys_fetch`,
  the functions in `model/ppc_mem.sail` that all memory traffic funnels through.
  Addresses are **physical**, after translation and after the little-endian
  address munge — the address the bus would see. Accesses are reported in the
  order they happened, **not deduplicated**: a string or multiple instruction
  emits one line per word. Widths are in bytes.
- **`FTR`/`FTW`** are the MMU's own traffic, not the instruction's: the page
  table walk's PTE reads and its reference/change-bit writeback (§6.8.4,
  §6.9.2). They come from `phys_read_pte`/`phys_write_pte`, which exist only to
  be a separate hook site. With translation off — which is every core-tier
  vector — there are none. A caller that wants the old, merged behaviour folds
  `FTR` into `FMR` and `FTW` into `FMW`.
- **`FF`** is the instruction fetch for the step. Per D1 it is present for every
  step that got as far as fetching — the one exception is an instruction access
  fault, where translation failed before any fetch happened, which needs
  `MSR[IT]=1` and so cannot occur in a core-tier vector. Callers building core
  vectors discard it. With `MSR[IT]=1` the walk that translated the fetch is
  reported as `FTR`/`FTW`, so the fetch's own line stays alone in `FF`.
- **`M`** is a byte-exact diff. The write hook is called *before* the write
  lands, so the harness has the old bytes for free; a store of the value already
  in memory therefore produces `FMW` but no `M`. Adjacent changed bytes are
  coalesced into one line (a `dcbz` comes out as one 32-byte range).
- **`EXC`** comes from a hook in `take_exception`, not from guessing at the
  state diff — so a branch to `0x0700` is not mistaken for a program exception,
  and an exception that happens to rewrite `SRR0`/`SRR1` with the values they
  already held is still seen. The value is the full vector address
  (`exception_base() | offset`, so it already accounts for `MSR[EP]`).

---

## 4. Determinism

Guaranteed, and checked three ways by `make harness-test`: the same vector twice
in one process, the same 200-vector batch in two processes, and a 200-vector
batch run twice back to back in one process. All byte-identical.

The harness switches off every source of non-determinism from C, with **no**
model change:

| source | how it is frozen |
|---|---|
| RTC and decrementer | `tick_ns = 0` makes `core_tick()` a complete no-op: no accumulated nanoseconds, no ticks, so `RTCU`/`RTCL`/`DEC` never move and no DEC exception is ever latched |
| `DEC_pending`, `ext_int_pending` | cleared by `RESET`; set only by an explicit `SET` |
| instruction trace | `trace_enabled = false` |
| step / cycle limits | `step_limit = 0`, and `run()` is never called, so `cycle_limit_reached()` — the only thing in the Sail C runtime that counts across steps — is never reached |
| wall clock, environment, addresses | never consulted |

These are re-applied before every `STEP`, not just at `RESET`, so an instruction
that writes one of the underlying registers cannot un-freeze the next step.

---

## 5. Errors

A malformed or unrecognised line produces one `ERR <message> [<detail>]` line
and is otherwise ignored. The harness never exits on bad input and never
crashes; a bad line in a batch of a million must not take the batch down.

```
ERR unknown element nosuch
ERR bad hex value zz
ERR value too wide for element cr0
ERR address out of range 0x100000000
ERR opcode out of range 0x1FFFFFFFF
ERR bad hex bytes AABBZZ
ERR odd number of hex digits ABC
ERR no hex bytes 0x
ERR unknown command BOGUS
```

`ERR` is also used, inside a `STEP` response, for the handful of conditions
protocol v1 has no line for (§7.5). They appear after `EXC`/`HALT` and before
`DONE`:

| line | meaning |
|---|---|
| `ERR checkstop` | the step took a machine check with `MSR[ME]=0` and checkstop enabled — the model has suspended processing (§5.4.2.2) |
| `ERR sail-throw` | a Sail `throw` escaped `step()` (the model raises `Model_internal_error` for the few things it does not implement, e.g. a real I/O-controller-segment transaction). The reported state is whatever it was when the throw happened; treat the vector as unusable |
| `ERR multiple-exceptions` | the step took more than one exception; only the first is in `EXC` |
| `ERR footprint-overflow` | the harness could not allocate room for another access or another dirty byte, so the footprint lines are truncated. The tables grow on demand, so this now means the process is out of memory |
| `ERR memory-tracking-overflow` | more than ~4.2 M distinct bytes have been written since the last `RESET`; `RESET` falls back to clearing all memory wholesale, so this is a performance note, not a correctness one. Unreachable for a vector confined to the 64 KiB window — see §7.14 for what it used to mean |
| `ERR write-tracking-gap` | an element changed value that the model's write hook never claimed, i.e. a register write in the model has no `harness_note_write` beside it. The `FW` lines are still complete (the diff is unioned in), but the *value-preserving* half of the write-set is no longer trustworthy. This is a bug report about the model, not a property of the vector — it should never appear |

None of these can occur in a well-formed core-tier vector. A strict parser may
treat any `ERR` inside a `STEP` response as "discard this vector".

---

## 6. Coverage build — what Sail 0.20.2 actually provides

**Findings, precisely:**

- `sail --help` lists **`--c-coverage <file>`** ("Turn on coverage tracking and
  output information about all branches and functions to a file"). It works.
  For this model it instruments **320 function entries, 1190 branches and 2821
  branch targets** (4331 locations), written to `<file>` at generation time as
  `F <id>, "name", "file", l1, c1, l2, c2` / `B <id>, ...` / `T <id>,
  <target-id>, ...`.
- **`--c-no-main`** also exists and is what lets the harness supply its own
  `main()`.
- The coverage **runtime** ships as
  `/opt/sail/share/sail/lib/coverage/libsail_coverage.a` (a Rust static
  library) with the five entry points of `lib/sail_coverage.h`.
- **The `sailcov` post-processing tool does NOT ship in this install.**
  `/opt/sail/bin` contains only `sail` and `z3`. So the *format* is available
  and produced, but rendering it into annotated source needs `sailcov` built
  from the Sail repository separately. Nothing in this build depends on it.

**What we do with that, and why not the stock library.** The stock runtime
accumulates every location reached into one global set and dumps it at process
exit. That answers "what did the whole run cover?" but cannot answer the
question the generator's set-cover loop asks — "what did *this* step cover?" —
because the sets are never cleared and cannot be read mid-run. So
`c/harness_cov.c` provides the same five entry points with a per-step bitmap as
well as the accumulated set, and `libsail_coverage.a` is deliberately not
linked.

```sh
build/ppc_p601_harness_cov \
    --coverage-branches build/harness-cov/model.branches \
    --coverage-per-step cov.perstep \
    --coverage-out      cov.acc          < commands > responses
```

| option | effect |
|---|---|
| `--coverage-out FILE` | at exit, append the accumulated coverage in the stock library's own format, so `sailcov` reads it unchanged |
| `--coverage-per-step FILE` | append one line per `STEP`: `<step-index> F:<hex> B:<hex> T:<hex>` |
| `--coverage-branches FILE` | pre-size the bitmaps from the `.branches` file so every per-step line has the same width (1094 characters for this model). Without it, lines are only as wide as the largest id seen so far |

Each hex string is a bitmap: bit *i* set means id *i* was reached during that
step, ids counting from 0. The ids are exactly the ones in the `.branches` file.

Decoding it exactly: **bytes ascend left to right, two hex digits each, and
within a byte the bit is counted from the least significant** — id *i* is
`byte[i >> 3] >> (i & 7) & 1`. `harness_cov.c` sets it with
`map[i >> 3] |= 1 << (i & 7)` and prints with `%02X`. This sentence used to say
only "most significant nibble of each byte first", which pins how a byte is
*printed* but not the bit order inside it; the two readings disagree for every
id whose low three bits are neither 0 nor 7. The order above was measured
against the accumulated dump, not assumed — decoded this way every id maps to a
span the same run reports covered, and decoded the other way most do not. Sail allocates all three id spaces
densely from 0, and branch-target ids are globally unique rather than per-branch,
so a flat bitmap indexed by id is both compact and stable across runs of the
same binary — which is what makes bitmap diffing meaningful.

**The response stream on stdout is identical between the two binaries.** All
coverage output goes to the side files. The generator can therefore run the
coverage binary for the closure loop and the plain one for emission without any
protocol difference.

Cost: the coverage binary is about the same speed as the plain one with
coverage output off, and ~2.9× slower with `--coverage-per-step` on (see §8).

---

## 7. Deviations from DECISIONS.md §4, and why

Additions and two genuine choices. Only §7.13 changes what an existing caller
sees; everything else is either forced by the model or a line a §4-conformant
caller can ignore.

**7.1 `SET cia X` also sets `NIA`.** *Forced by the model.* `step()` begins with
`CIA = NIA`, so setting only `CIA` would have the step overwrite it and execute
somewhere else entirely. The alternative — modifying `step()` — is exactly the
model divergence D1 was decided to avoid. See §2.

**7.2 `nia` is always reported in `FW`; `cia` is reported only when it
changed.** §4.2 leaves this to the implementation. Both are written by `step()`
on every step, so under §7.13's rule both would appear on every line of every
vector. `nia` is worth that — it is the instruction's real output and reporting
it by diff would lose a branch-to-self. `cia` is not: it is the address the
vector *asked* to run at, an input, and a caller reads it from the vector rather
than from the write-set. It is therefore suppressed when unchanged and reported
when it moved — which happens when an asynchronous interrupt is delivered (see
§2), exactly the case a caller most needs to notice. This is the one place the
write-set is deliberately not literal.

**7.3 `SET` accepts two names outside §3.2: `dec_pending` and
`ext_int_pending`.** *Required by §4.3*, which says the harness forces both
false "unless explicitly `SET`" — but §3.2 gives them no names. They are
settable and are zeroed by `RESET`; they are **not** emitted in `S` and never
appear in `FW`, so the response stays exactly the canonical element list. The
gap this leaves is noted in §9.

**7.4 `M` byte strings have no `0x` prefix.** §3.1's "all scalar values are hex
strings with a `0x` prefix" is about scalars; a byte range is not one, and
`0x`-prefixing a 32-byte `dcbz` range reads as a 256-bit number, which it is
not. The `MEM` command **accepts both forms**, so a caller that prefixes is
never wrong.

**7.5 `ERR` lines may appear inside a `STEP` response.** For the five conditions
in §5 that v1 has no line for. Reporting them beats silence: a step that
checkstopped, or whose footprint was truncated, must not be mistaken for a clean
one. A strict parser can ignore any line it does not recognise, or treat `ERR`
as "discard".

**7.6 Only the first exception of a step is reported in `EXC`.** §4.2 has one
`EXC` line. A step can in principle take more than one — an asynchronous
interrupt is delivered at the top of `step()` and then the handler's first
instruction is fetched and executed in the same step — and when it does, `ERR
multiple-exceptions` says so and the final `nia` says where control ended up.
With the default state (`MSR[EE]=0`, both latches clear) it cannot arise.

**7.7 `SET` is a raw write; no architectural masking is applied.** `SET msr
0xFFFFFFFF` stores `0xFFFFFFFF`, where `mtmsr` would mask through
`msr_implemented = 0x0000FD70`. Likewise `SET dec` does not run `set_dec()`, so
it never latches a decrementer exception, and `SET rtcl` ignores
`rtcl_implemented`. This is deliberate on two grounds: `SET` is state
*injection*, and must round-trip (what you set is what `S` reports back); and
the alternative would silently rewrite a vector's stated initial state. The
generator is responsible for only emitting architecturally reachable values —
which it does anyway, since MSR is "always fully specified" and never
randomized.

**7.8 `RESET` is all-zero, not the model's `reset()`.** See §2; the zero state
is precisely the one DECISIONS §5 assumes.

**7.9 Output hex is uppercase; input accepts either case.** §3.1's own examples
are uppercase (`"0x0000000C"`).

**7.10 Blank lines and `#` comments are ignored.** Purely so that command
scripts and fixtures can be readable.

**7.11 `OPCODE` writes at `NIA`, not `CIA`.** Identical to §4.1's "at the
current `cia`" after a `RESET` or a `SET cia`, which is every ordinary use (7.1
keeps them equal). Different only after a `STEP`, where writing at `CIA` would
clobber the instruction just executed and leave the next step fetching
whatever was at `NIA` — a silent way to produce a plausible but wrong vector.

**7.12 Out-of-range values are rejected, not truncated.** `SET <elem>` with a
value wider than the element, and a `MEM` address or `OPCODE` word wider than
32 bits, each produce an `ERR` and change nothing. Masking them would turn a
caller's bug into a wrong vector. A malformed `MEM` byte string likewise writes
*nothing*: the whole string is validated before the first byte lands, so a bad
line really is ignored rather than half-applied.

**7.13 `FW` is a write-set, not a change-set — and this one is a behaviour
change.** *This is the only deviation that alters what an existing caller sees,
and a caller that models `FW` as "these locations changed" must be updated.*

Until M0.8 the write-set was inferred by snapshotting the C globals around
`zstep()` and diffing them. A diff cannot see a write that stores the value
already present, and that is not a corner case: `crand 0x1c,0x1d,0x1c` computes
`CR[28] = CR[29] & CR[28]`, writing a bit inside the field it reads, so
all-zeros *and* all-ones are both fixed points and **no** choice of input makes
the write visible. The vector then told a runner to expect a field unchanged
that the instruction rewrites — a miss in the dangerous direction (the footprint contract).

The model now reports its register writes directly, through
`harness_note_write` in `model/ppc_harness.sail`. Consequences for a caller:

- an instruction that writes a register with the value it already held now
  appears in `FW` — `or r3,r3,r3` reports `FW gpr3`, `addic r4,r3,0` with
  `r3 = 0` reports `FW xer.ca`;
- **every exception now reports `FW msr`, `FW srr1` and `FW reservation`** even
  when none of the three changed value, because `take_exception` writes all
  three unconditionally (§5.2.2, Table 5-6, §3.5.7);
- the write-set is a superset of the old one. Nothing that used to be reported
  has gone away, so a caller that only *checks* `FW` entries still passes;
  a caller that asserts the *absence* of an entry may not.

The diff is still computed, and is unioned into `FW` rather than replaced by
it, because the hook is placed by hand at each of the 95 register-write sites
in the model — there is no choke point for register assignment in Sail. If a
future model change adds a write nobody hooked, the diff catches it and the
response says `ERR write-tracking-gap` (§5) instead of reporting a write-set
that quietly disagrees with what the model did.

What remains inexact, precisely: **a write is reported at the granularity of the
named element, not the bit.** `take_exception` clears eight MSR bits and is
noted once as `msr`, which is right because `msr` is one element; but
`fpscr_raise` ORs a mask into the whole FPSCR and is noted as a write of every
FPSCR field, since that is what the assignment does. Reads are unaffected —
there is still no `FR` line and read-sets remain the generator's job (D4).

**7.14 `FTR`/`FTW`: two new footprint lines for page-table-walk traffic.**
*Purely additive; a caller that does not know the tags can ignore them, and one
that wants the old behaviour folds them into `FMR`/`FMW`.*

With translation on, every access drags an MMU walk behind it — the PTEG
search's reads and the reference/change-bit writeback (§6.8.4, §6.9.2) — and
those used to be reported as if the instruction had made them. That
over-reports rather than under-reports, so it was safe, and with translation
off it cannot happen at all; but the `mmu/` vector family needs the two apart,
and with `MSR[IT]=1` the *fetch*-side walk's reads landed in `FMR`, making an
instruction that touches no data look like a load. The walk now goes through
`phys_read_pte`/`phys_write_pte` (`model/ppc_mem.sail`), which differ from
`phys_read`/`phys_write` in nothing but the access kind they report.

Concretely, for `generator/core/harness.py`: its `_read_response` **raises**
`HarnessError` on any response tag it does not recognise, so `FTR` and `FTW`
have to be added to the `("FMR", "FMW", "FF")` tuple with kinds of their own
(`"walk-read"` / `"walk-write"`) before it can drive a vector with translation
on. Nothing else in it needs to change for this deviation: with `MSR[IT]` and
`MSR[DT]` clear — every core-tier vector — the two lines never appear.

**7.15 The memory-tracking limit grows.** `RESET` clears memory by replaying the
bytes written since the last one; the table remembering them held exactly 65536
entries, which is precisely the size of the vector format's 64 KiB window. A
vector that populated its whole window and then touched one byte outside it
overflowed, and every `STEP` after that carried `ERR memory-tracking-overflow`
— harmless (the fallback is a wholesale `kill_mem()`, which is correct) but
indistinguishable, from the caller's side, from a real footprint problem. The
table now starts at the same size and doubles, up to ~4.2 M distinct bytes,
past which the wholesale clear is the cheaper branch anyway. The `ERR` line
still exists and still means the same thing; it is simply out of reach now.

The per-step footprint tables grew the same way, so the old fixed caps (512
accesses, 1024 dirty bytes) are gone: `ERR footprint-overflow` now means an
allocation failed. Nothing is ever dropped silently — an unreported access
would produce a wrong read-set, which is the failure this project exists to
prevent.

---

## 8. Measured throughput

Benchmark: 50 000 vectors of `RESET` + 4 × `SET` + `OPCODE` + `STEP` (`add.
r5,r3,r4`), one process, `-O2`, on a 2-core development container.

Two columns, because the container was shared with other builds for part of the
session and wall-clock numbers moved by 2–3× with the neighbours' load. The
first is the best observed on an otherwise-idle machine; the second is CPU time
(`user`+`sys`), which stayed stable throughout and is the safer planning figure.

| configuration | idle machine | CPU-time basis | notes |
|---|---|---|---|
| plain harness, response to `/dev/null` | **≈ 73 000 vectors/sec** | ≈ 41 000/sec | 13.8 µs per vector at best |
| plain harness, response to a file | ≈ 51 000 vectors/sec | ≈ 35 000/sec | 145 MB of responses; 2.9 kB each |
| coverage binary, no coverage output | ≈ 68 000 vectors/sec | ≈ 39 000/sec | instrumentation is nearly free when nothing is written |
| coverage binary, `--coverage-per-step` | ≈ 25 000 vectors/sec | ≈ 13 000/sec | 55 MB of bitmaps for 50 000 steps |

Process startup is ~5 ms (model init), so batching pays for itself after a
handful of vectors and is essential at scale — a process per vector would be
~200 vectors/sec.

The self-test's own 5 000-vector mixed batch (five different opcodes, two of
which take exceptions) reports its rate as an `INFO` line each run; expect
15 000–27 000 vectors/sec depending on machine load.

### Cost of the M0.8/M0.9/M0.10 changes

Measured by running the same command files through the pre-M0.8 binary and the
current one, alternating, ten times each, and taking the best of each — the only
way to get a stable comparison on a shared 2-core container:

| benchmark | before | after | delta |
|---|---|---|---|
| 50 000 × `add. r5,r3,r4`, response to `/dev/null` | 67 975/sec | 65 169/sec | **−4.1 %** |
| 20 000 × the self-test's mixed batch | 28 869/sec | 28 106/sec | **−2.6 %** |

That is the whole cost of exact write reporting: 95 extra calls' worth of hook
sites in the model, of which a handful run per instruction. The memory-tracking
and footprint tables moved to the heap, which costs one allocation per process
rather than anything per step. (The absolute numbers are lower than the 73 000
above because the machine was busier; the comparison is the point, not the
level.)

The response is dominated by the per-core `S` lines (149 on the 601) — 2.9 kB of the ~3 kB. A future
protocol revision that let a caller ask for only the elements it cares about
would be the single biggest win available, and would not change anything else
here.

---

## 9. Known gaps

- **`DEC_pending` and `ext_int_pending` changes are invisible in `FW`.** An
  `mtspr DEC` that flips bit 0 from 0 to 1 latches a decrementer exception
  request, and no canonical element name exists for that latch, so the change is
  not reported. Only affects `timing`-tier vectors. Fixing it needs two names in
  DECISIONS §3.2, not a harness change.
- **The write-set is exact per element, not per bit.** A write that covers a
  whole register is reported as a write of every element inside it, which is
  what the assignment does but is coarser than a caller might want: `fpscr_raise`
  ORs a mask into the whole FPSCR, so any FP instruction that raises an exception
  bit reports all 23 `fpscr.*` elements as written. XER and CR are *not* coarse —
  their sub-field writes carry a bit mask and land on the right element. See
  §7.13.
- **The hook is placed by hand at 95 sites**, because Sail offers no choke point
  for register assignment and the instruction semantics assign registers
  directly as often as they go through an accessor. A model change that adds a
  write without adding a hook beside it is caught by the state diff and reported
  as `ERR write-tracking-gap` (§5) — but only on a step where the value actually
  changes, so the guarantee is "a regression is caught the first time a test
  exercises it", not "impossible".
- **`cur_instr` is not exposed.** It is model-internal (the alignment
  exception's DSISR image reads it), it is always the opcode under test, and it
  has no canonical name.
- **The reserved address is not modelled**, per DECISIONS §1. `reservation`
  carries the valid flag only.
- **`sailcov` is not installed** (§6), so the accumulated coverage file cannot
  be rendered into annotated source in this environment without building it
  from the Sail repository.

---

## 10. What changed in `powerpc-sail`

Two rounds. The first (branch `single-step-harness`, merged as PR #1) added the
harness itself with a Sail diff of **one new file of declarations and four call
sites**. The second (branch `harness-exact-writes`, M0.8/M0.9/M0.10) is the one
that is not tiny: making the write-set exact needs a hook at **every** register
write, and Sail has no choke point for register assignment.

| file | change |
|---|---|
| `model/ppc_harness.sail` | **new in round 1, extended in round 2.** Declares the three hooks, the five access-kind constants and the register ids for the architected common state, with the rationale. Nothing architectural. |
| `model/ppc_mem.sail` | three hook calls in `phys_read`, `phys_write`, `phys_fetch`; two hook calls for the reservation; **new** `phys_read_pte`/`phys_write_pte`, identical to the width-4 read and write except for the access kind they report. |
| `model/ppc_mmu.sail` | three call sites switched to the PTE accessors, so the walk's traffic is reported apart from the instruction's. |
| `model/ppc_exceptions.sail` | the exception hook at the end of `take_exception`, plus write hooks for SRR0, SRR1, MSR, NIA, DAR, DSISR. |
| `model/ppc_regs.sail` | write hooks in `wGPR`, `wFPR`, `wCRfield`, `wCRbit`, `write_msr`, `set_dec`, `wSR`; the XER and FPSCR field masks, **derived from the bitfield definitions** (`[Mk_Xer(zeros(32)) with CA = 0b1].bits`) so they cannot drift from the layout. |
| `model/ppc_sprs.sail`, `model/cores/p601/p601_sprs.sail` | one hook call per `write_spr` clause (29 in total). |
| `model/ppc_insts_*.sail`, `model/cores/p601/p601_insts_power.sail` | one hook call beside each direct register assignment in the instruction semantics (44 in total). |
| `model/cores/p601/p601_regs.sail` | the core's own register ids, in the 0x80-and-up range the common file reserves for a core. |
| `model/cores/p601/p601_core.sail` | three hook calls in the RTC tick. |
| `c/harness_hooks.h`, `c/harness_hooks_noop.c` | the prototypes and id constants, and the do-nothing implementation every non-harness build links. |
| `c/harness.c`, `c/harness_cov.[ch]` | the driver and the coverage runtime. |
| `test/harness/run.sh` | the self-test: 29 cases. |
| `Makefile` | `ppc_harness.sail` moves ahead of `ppc_regs.sail` in the source list, since the accessors now call into it. |

Totals for round 2: **95 hook call sites** across 12 model files, +275/−75 lines
of Sail. Every call site is the same one-line shape (`harness_wrote(hw_lr);`, or
`harness_note_write(hw_xer, hw_xer_ca);` where the register has named
sub-fields), placed immediately before the assignment it describes.

**The model is unchanged behaviourally.** `make check` passes, and all 53
existing `make test` programs pass byte-identically — the hooks are pure
observation and the no-op implementation compiles to a `ret`. Additionally,
82 400 vectors covering all 206 instruction forms with randomized operands
produced no `ERR write-tracking-gap`, i.e. the state diff and the hook agree
everywhere the diff can see.

### Before the submodule pointer moves

Per the submodule-pinning rule in CONTRIBUTING.md this work must be **merged upstream into `powerpc-sail` main
before the parent repo's submodule pointer is bumped**. Round 1 is merged;
until round 2 is, build from the `harness-exact-writes` branch in the submodule.
Nothing in the parent repo has been committed for this milestone except this
file.
