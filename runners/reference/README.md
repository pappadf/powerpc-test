# runners/reference — the portable C reference runner

**The executable definition of the spec.** Where [`spec/FORMAT.md`](../../spec/FORMAT.md)
or [`spec/RUNNING.md`](../../spec/RUNNING.md) is ambiguous, this runner's behavior
governs, and the ambiguity then gets fixed in the prose.

It loads powerpc-test vector files, randomizes the state a vector leaves
unlisted, executes one instruction through a `step()` shim you replace with
your emulator, and checks the three output categories. Portable C99; libc and
zlib are the only dependencies.

```
make                                    # build ./ppc-runner
make test                               # unit tests + end-to-end tests
./ppc-runner --dry-run tests/vectors    # check the runner against its fixtures
./ppc-runner --backend custom vectors/smoke/   # check YOUR emulator
```

---

## Contents

- [Build](#build)
- [Adapting the runner to your emulator](#adapting-the-runner-to-your-emulator) ← **start here**
- [CLI reference](#cli-reference)
- [Report format](#report-format)
- [A worked example](#a-worked-example)
- [What the runner guarantees](#what-the-runner-guarantees)
- [Source layout](#source-layout)
- [Deliberate choices](#deliberate-choices-where-the-spec-left-room)

---

## Build

```sh
make                    # ./ppc-runner
make test               # everything below must pass
make clean
```

Requirements: a C99 compiler, libc, zlib (`zlib1g-dev`, `zlib-devel`,
`brew install zlib`). Nothing else — deliberately, so that you can drop this
directory into your emulator's tree and build it without acquiring a package
manager first. The JSON parser is written here rather than vendored
(`src/json.c`, ~600 lines).

Overridable: `CC`, `CFLAGS`, `LDFLAGS`, `ZLIB_CFLAGS`, `ZLIB_LIBS`. The
default `CFLAGS` are `-std=c99 -Wall -Wextra -Wpedantic -O2`, and the build is
warning-clean under those plus `-Wshadow -Wstrict-prototypes
-Wmissing-prototypes -Wold-style-definition -Wcast-qual -Wundef
-Wredundant-decls`, and clean under `-fsanitize=address,undefined` with
LeakSanitizer.

Everything except `src/step_sail.c` and the directory walk in `src/main.c` is
pure C99; those two use POSIX (`fork`/`exec`/`pipe`, `opendir`) and degrade to
a clear runtime message elsewhere.

---

## Adapting the runner to your emulator

**This is the only section that matters if you are here to test an emulator.**
You change exactly one file: **`src/step_custom.c`**.

### The contract

```c
int custom_step(ppc_backend *self, const ppc_vector *vec,
                const ppc_state *in, ppc_state *out,
                char *err, size_t errlen);
```

> Given `in`, execute **exactly one instruction** — the one whose four opcode
> bytes are already in `in->mem` at `in->e[PPC_E_CIA]` — and leave the
> resulting complete architected state in `out`.

Six things follow from that, and each of them is there for a reason:

1. **`out` already contains a copy of `in`.** Anything you do not write stays
   as it was, which is exactly what the "untouched" output category needs. If
   your emulator has its own state representation: load it from `in`, step it,
   store it back into `out`.

2. **The opcode is already in memory at `cia`.** The runner puts it there,
   big-endian, per decision D1 — vectors do not carry it in `initial.mem`. So a
   fetch-from-memory emulator needs no special case. Do **not** inject the
   instruction into a decode latch while leaving memory unchanged: the 601's
   alignment-exception DSISR is a re-encoding of the fetched instruction word,
   so an emulator that never fetched cannot produce the right DSISR
   (RUNNING.md §4).

3. **Point your program counter at `cia`, not at `nia`.** After the step,
   `cia` must still hold the address of the instruction that executed
   (unchanged), and `nia` must hold the next address, or the exception vector.
   A single-PC emulator sets `PC = in->e[PPC_E_CIA]` before, and writes its
   post-step PC to `out->e[PPC_E_NIA]` after. This mirrors the Sail model,
   whose `step()` begins `CIA = NIA`.

4. **Exceptions are outcomes, not errors.** If the instruction traps, deliver
   the exception — set `nia` to the vector address, write `srr0`/`srr1` and,
   where applicable, `dar`/`dsisr`, transform `msr` — and return
   `PPC_STEP_OK`. Return `PPC_STEP_ERROR` only if your emulator could not run
   the step at all. Do not execute the handler at the vector address.

5. **CR, XER and FPSCR are stored unpacked**, one array slot per named field,
   because the format's granularity is per-field (decision D2). If you keep
   whole words, use the pack/unpack helpers — they implement the normative bit
   tables of DECISIONS.md §3.3/§3.4:
   ```c
   myemu_set_cr(ppc_cr_pack(in));        ppc_cr_unpack(out, myemu_get_cr());
   myemu_set_xer(ppc_xer_pack(in));      ppc_xer_unpack(out, myemu_get_xer());
   myemu_set_fpscr(ppc_fpscr_pack(in));  ppc_fpscr_unpack(out, myemu_get_fpscr());
   ```

6. **State you do not model is `unsupported`, never a pass.** If a vector
   specifies `mq` and your emulator has no MQ, return `PPC_STEP_UNSUPPORTED`
   with a reason in `err`. RUNNING.md §5 requires this, and the runner exits
   non-zero for it.

### The state you read and write

```c
typedef struct {
    uint64_t e[PPC_NELEM];   /* 149 architected elements, DECISIONS.md §3.2 */
    ppc_mem  mem;            /* sparse 4 KiB pages of physical memory       */
} ppc_state;
```

Index `e[]` with the element ids from `src/state.h`:

| | |
|---|---|
| `PPC_E_GPR(0..31)`, `PPC_E_FPR(0..31)` | 32-bit, 64-bit |
| `PPC_E_CR(0..7)` | 4-bit fields; bit 3 = LT, 2 = GT, 1 = EQ, 0 = SO |
| `PPC_E_XER_SO/OV/CA/CMPB/BC` | 1, 1, 1, 8, 7 bits |
| `PPC_E_FPSCR_FX … PPC_E_FPSCR_RN` | 23 named fields; `fpcc` is not one — it is `fprf[3:0]` |
| `PPC_E_CIA`, `PPC_E_NIA`, `PPC_E_LR`, `PPC_E_CTR`, `PPC_E_MSR` | |
| `PPC_E_SRR0`, `PPC_E_SRR1`, `PPC_E_DAR`, `PPC_E_DSISR`, `PPC_E_SPRG(0..3)` | |
| `PPC_E_DEC`, `PPC_E_RTCU`, `PPC_E_RTCL`, `PPC_E_SDR1`, `PPC_E_EAR` | |
| `PPC_E_SR(0..15)`, `PPC_E_BATU(0..3)`, `PPC_E_BATL(0..3)` | |
| `PPC_E_MQ`, `PPC_E_HID0`, `PPC_E_HID1`, `PPC_E_IABR`, `PPC_E_DABR`, `PPC_E_PIR` | |
| `PPC_E_RESERVATION` | valid flag only; the 601 has no observable reserved address |

Use `ppc_state_get(s, id)` / `ppc_state_set(s, id, v)` (the setter masks to the
element's width), or touch `s->e[id]` directly.

Memory:

```c
unsigned char b = ppc_mem_read8(&in->mem, addr);
ppc_mem_read (&in->mem, addr, buf, n);
ppc_mem_write(&out->mem, addr, buf, n);

/* Enumerate the pages a vector actually populated: */
uint32_t *bases;
size_t n = ppc_mem_page_union(&in->mem, NULL, &bases);
for (size_t k = 0; k < n; k++) {
    const ppc_page *p = ppc_mem_find_page(&in->mem, bases[k]);
    myemu_write_phys(p->base, p->b, PPC_PAGE_SIZE);   /* 4096 bytes */
}
free(bases);
```

Absent pages read as zero. Everything a core vector touches lies in the 64 KiB
test window (`0x00100000`–`0x0010FFFF` by default, from
`provenance.mem_window`) — except `final.nia` for an exception-taking vector,
which is the vector address in low memory and is only ever compared, never
executed.

### Step by step

1. Copy this directory into your tree (or build it in place).
2. Open `src/step_custom.c`. It ships as a fully written-out skeleton naming
   every element, guarded by `#if !PPC_CUSTOM_BACKEND_IMPLEMENTED`.
3. Replace the `myemu_*` calls with your emulator's API. Delete the parts you
   do not model — but return `PPC_STEP_UNSUPPORTED` rather than silently
   skipping state a vector actually specifies.
4. Set `#define PPC_CUSTOM_BACKEND_IMPLEMENTED 1`.
5. Add your emulator's objects or library to the link line in the `Makefile`.
6. Run it:
   ```sh
   make
   ./ppc-runner --backend custom --replays 8 --seed 0xC0FFEE vectors/smoke/
   ```

If you would rather not build inside this tree, the alternative is to
implement the harness protocol of DECISIONS.md §4 in your emulator and use the
`sail` backend against it — `src/step_sail.c` is a complete, working client
(and `tests/mock_harness.py` is a complete, working server, in 120 lines of
Python, which is the shortest description of the protocol there is).

---

## CLI reference

```
ppc-runner [options] <file-or-directory>...
```

Positional arguments are `.json` or `.json.gz` files, or directories, which are
walked recursively (sorted, so runs are reproducible).

| Option | Meaning |
|---|---|
| `--seed <n>` | Master seed, decimal or `0x` hex. Default `1`. Always logged. |
| `--replays <n>` | Replays per vector, each with fresh randomized unlisted state. Default `4`. |
| `--filter <mnemonic>` | Only run files whose `provenance.instruction` or file name (without extension) equals this. |
| `--dry-run` | Shorthand for `--backend dry-run`. |
| `--backend <name>` | `dry-run`, `sail` or `custom`. Default `sail`. |
| `--harness <path>` | The powerpc-sail single-step harness. Default `$PPC_HARNESS`, else `powerpc-sail/build/ppc_p601_harness`. |
| `--no-randomize` | Leave unlisted state at zero. Weaker, but it is the first thing to try when reducing a failure to its listed inputs. |
| `--mem-fill <n\|all>` | Random bytes per 4 KiB window page per replay, or `all` for every eligible byte. Default `32`; `0` disables. |
| `--skip-timing` | Skip `flags.timing` vectors, as a hardware runner does. They are reported as `skip`, never as `pass`. |
| `--strict` | Additionally enforce the *emitter* encoding rules of FORMAT.md §2 (upper case, zero-padded, no `_`). Off by default: readers are required to be more tolerant than writers. Use it on generator output. |
| `--fault <e>=<v>` | Self-test aid: corrupt element `<e>` to `<v>` after the step. `<e>` is a flat name, or `mem:0xADDR` with `<v>` a bare hex byte string. |
| `--fail-fast` | Stop at the first failing vector. |
| `--json-report` | Machine-parsable output on stdout (below). |
| `--verbose`, `-v` | Report passing vectors too. |
| `--version`, `--help` | |

### Backends

- **`dry-run`** applies the vector's own `final` state. It proves nothing about
  any emulator; it proves that the loader, the envelope and the comparison
  engine agree with the file. A vector that fails under `--dry-run` is a broken
  vector. This is how you sanity-check a freshly generated tier.
- **`sail`** spawns the powerpc-sail single-step harness and drives it over the
  line protocol of DECISIONS.md §4. This is CI's round-trip check: replaying a
  tier through the model that generated it must pass 100%.
- **`custom`** is your emulator (above). Unmodified, it reports every vector as
  `unsupported`.

### Exit status

| Code | Meaning |
|---|---|
| `0` | Every verdict was `pass`, `skip` or `informative`. |
| `1` | At least one `fail` or `unsupported`. |
| `2` | Usage error. |
| `3` | A file could not be loaded, or the backend could not run. |

A `model-choice/` result (`provenance.normative == false`) never affects the
exit status — decision D6, RUNNING.md §8.

---

## Report format

Five verdicts, per RUNNING.md §10: `pass`, `fail`, `skip`, `unsupported`,
`informative`.

### Human-readable (default)

```
FAIL        vectors/smoke/add.json.gz:7 "add. 0007" replay 2 seed 0x9C210A75D56D1C51
     opcode 0x7CA32215  add. r5,r3,r4
     first difference: gpr5 (specified) expected 0x0000000C observed 0x0000000D
     1 element differ in total; model commit 676ef93417949b8220924866d803f5f2c3d6390a
--
backend custom  seed 0x0000000000000001  randomize on
files 1  vectors 500  replays 4  executions 2000
pass 1999  fail 1  skip 0  unsupported 0  informative 0 (0 disagreed)  filtered 0  errors 0
```

The `(specified)` / `(unchanged)` tag says which output category the mismatch
was found under — whether the vector stated that value, or whether the runner
had randomized it and your emulator moved it.

### Machine-parsable (`--json-report`)

One JSON object per line on stdout: one per non-passing vector (or per vector
with `--verbose`), then exactly one summary object.

```json
{"result":"fail","file":"vectors/smoke/add.json.gz","index":7,"vector":"add. 0007",
 "opcode":"0x7CA32215","asm":"add. r5,r3,r4","replay":2,"seed":"0x9C210A75D56D1C51",
 "model_commit":"676ef93417949b8220924866d803f5f2c3d6390a","element":"gpr5",
 "category":"specified","expected":"0x0000000C","observed":"0x0000000D","differences":1}
{"result":"summary","files":1,"vectors":500,"replays":4,"executions":2000,
 "pass":1999,"fail":1,"skip":0,"unsupported":0,"informative":0,
 "informative_disagreed":0,"filtered":0,"errors":0,"seed":"0x0000000000000001",
 "backend":"custom","randomize":true}
```

`result` is one of `pass`, `fail`, `skip`, `unsupported`, `informative`,
`error` (a file that would not load) or `summary`. Load errors also carry
`message`.

**Reproducing one failure.** `seed` in a failure record is the per-vector seed,
derived from (master seed, file, vector index, replay index) alone — so
re-running with the same `--seed` and `--replays` reproduces it exactly,
regardless of which other files ran.

---

## A worked example

Take a vector for `add. r5,r3,r4`:

```json
{
  "name": "add. 0000",
  "opcode": "0x7CA32215",
  "asm": "add. r5,r3,r4",
  "initial": { "cia": "0x00100000", "msr": "0x00001000",
               "gpr": { "3": "0x00000005", "4": "0x00000007" },
               "xer": { "so": "0x0" } },
  "final":   { "nia": "0x00100004", "gpr": { "5": "0x0000000C" },
               "cr": { "0": "0x4" } },
  "undefined": [], "exception": null, "flags": { "timing": false }
}
```

For each of the four replays the runner:

1. zeroes all 149 elements;
2. **randomizes** every freely-randomizable element the vector does not pin —
   `gpr0`–`gpr2`, `gpr4`–`gpr31`, all 32 FPRs, `cr1`–`cr7`, `lr`, `ctr`, `mq`,
   the SPRGs, `srr0`/`srr1`/`dar`/`dsisr`, `xer.ov`/`xer.ca`/`xer.cmpb`/`xer.bc`,
   and every FPSCR field — and holds `msr`, the segment registers, the BATs,
   `sdr1`, `hid0`/`hid1`, `iabr`, `dabr`, `pir`, `ear`, `dec`, the RTC and the
   reservation at their mandated defaults (RUNNING.md §3.3);
3. sets `gpr3 = 5`, `gpr4 = 7`, `xer.so = 0`, `msr = 0x00001000`,
   `cia = nia = 0x00100000`;
4. scatters random bytes through the window, skipping `initial.mem` bytes and
   the four at `cia`;
5. writes `7C A3 22 15` at `0x00100000`;
6. calls your `step()`;
7. checks that `gpr5 == 0x0000000C`, `cr0 == 0x4`, `nia == 0x00100004`, and
   that **everything else** — all 145 other elements and all 64 KiB of window
   memory — is byte-for-byte what it was before the step.

Step 7 is where the value is. Suppose your decoder reads RB from the wrong bit
field and picks up `r6`:

```
FAIL        add.json:0 "add. 0000" replay 0 seed 0x9C210A75D56D1C51
     opcode 0x7CA32215  add. r5,r3,r4
     first difference: gpr5 (specified) expected 0x0000000C observed 0x93A4F118
```

A fixed-full-state suite would have had `r6 = 0` and this bug would have passed
whenever `r4` happened to be right. Suppose instead you set `xer.ca` on an
instruction that must not touch it:

```
     first difference: xer.ca (unchanged) expected 0x0 observed 0x1
```

Nothing in the vector mentions `xer.ca`. The claim that it does not move is
made by omission, and the randomization is what turns that claim into a test.

To reduce a failure: re-run with `--replays 1 --no-randomize` to see whether it
survives without randomization (a real arithmetic bug) or vanishes (a read-set
or write-set bug), and `--fault` to confirm the runner reports what you think
it does.

---

## What the runner guarantees

Against the RUNNING.md §11 conformance checklist:

- **Loading** — `.json` and `.json.gz`; refuses an unimplemented `format`
  MAJOR by name; accepts a higher MINOR and ignores keys it does not know;
  accepts lower-case hex and `_` separators; reads `provenance.mem_window`
  rather than hard-coding the window; routes `provenance.normative == false`
  to the informative category.
- **Setup** — sets everything `initial` lists; sets every envelope-excluded
  element to its mandated default; randomizes the rest from a seeded,
  reproducible stream; applies `initial.mem`; writes the opcode at `cia`
  big-endian; points the machine at `cia`; holds time still.
- **Comparison** — all three output categories; field-by-field for CR, XER and
  FPSCR; byte-by-byte for memory; `final.nia` against the post-step PC; a
  non-null `exception` as ordinary state.
- **Reporting** — the five verdicts; first differing element by the canonical
  ordering with flat name, expected and observed; total difference count; seed
  and replay index; exit non-zero iff any `fail` or `unsupported`; a
  `model-choice/` result never affects the exit status.

"First differing element" means: the first register element in the
DECISIONS.md §3.2 order, or — if every register agrees — the lowest-addressed
differing memory byte. Two runs of the same failure always name the same
element.

Two checklist items are the caller's, not the runner's: whether the IUT really
executed exactly one instruction, and the cold-TLB rule for `mmu/`-family
vectors on real silicon (there is no software TLB here to flush; the
`hardware/` runner owns that).

---

## Source layout

```
include/runner.h    THE SEAM — the state struct and the one function you write
src/step_custom.c   THE FILE YOU EDIT — a fully written-out skeleton
src/step_dryrun.c   applies the vector's own `final`; tests the runner itself
src/step_sail.c     drives powerpc-sail's harness (DECISIONS.md §4)
src/state.[ch]      the 149-element table: flat names, widths, bit positions,
                    randomization classes; CR/XER/FPSCR pack/unpack
src/mem.[ch]        sparse 4 KiB-page physical memory
src/json.[ch]       strict dependency-free JSON parser: line/column errors,
                    bounded recursion, duplicate keys rejected
src/vector.[ch]     the loader and every format rule it enforces
src/envelope.[ch]   building the pre-execution state, including randomization
src/compare.[ch]    the three output categories and first-difference ordering
src/rng.[ch]        xoshiro256** + splitmix64 (never libc rand())
src/util.[ch]       allocation, hex encode/decode
src/main.c          CLI, replay loop, reports
tests/              unit tests, fixtures, ~47 deliberately invalid files,
                    a mock harness, and the end-to-end script
```

`make test` runs five unit binaries (JSON parser including malformed-input
rejection; the element table, hex round-trips and every CR/XER/FPSCR field's
packing; the loader and its rejections; the comparison engine; the PRNG and
the envelope) and then `tests/run_e2e.sh`, which drives the built binary over
the fixtures, over the spec's own `spec/examples/`, and over the mock harness.

---

## Deliberate choices, where the spec left room

Recorded here because this runner is the executable definition, so its choices
are the answer until the prose says otherwise.

- **`--strict` is not the default.** FORMAT.md §2 requires readers to be more
  tolerant than writers, and lists what a reader MUST reject — a missing `0x`,
  an over-wide value, an out-of-range field. Under-padding (`"0x5"` for a
  32-bit register) is a *writer* rule, so the runner accepts it by default and
  rejects it under `--strict`.
- **`--mem-fill` defaults to a scatter, not the whole window.** RUNNING.md §3.4
  permits randomizing every eligible window byte; randomizing is MAY, so a
  subset is equally conforming, and 32 bytes per page keeps an out-of-process
  emulator cheap to feed. Every unwritten byte is still covered by the
  untouched rule, so stray *writes* are caught either way; what a scatter
  weakens slightly is the detection of stray *reads*. Use `--mem-fill all` when
  that matters.
- **The loader enforces the format's closed vocabularies.** An unknown state
  key, an unknown flat element name, an out-of-range register index, a
  `mem` entry outside the window, an `initial.mem` entry covering the opcode, a
  `reservation.addr`, an element in both `final` and `undefined`, an
  `exception` object that contradicts `final` — all are hard errors, not
  warnings. A typo that is silently ignored turns a broken vector into a
  passing one, which is the failure mode a spec runner exists to prevent.
  `flags` is the one object where unknown keys are ignored: it is the format's
  designated extension point.
- **`nia` is never randomized and defaults to `cia`.** RUNNING.md §3.1 does not
  list it as randomizable, and step 5 of §2 requires the machine to be pointed
  at `cia`; setting `nia = cia` is how a model whose `step()` begins
  `CIA = NIA` gets pointed there.
- **A null `exception` is checked through the state, not out of band.** A trap
  moves `nia`, `srr0`, `srr1` and `msr`, so an unexpected exception fails the
  ordinary comparison. The runner does not require the IUT to signal
  exceptions separately (RUNNING.md §6 forbids requiring that).
- **Packed whole-register spellings are accepted on input.** `"xer":
  "0xA000005A"` and `"cr": "0x40000002"` are read as specifying every field of
  that register. Generated files use the named-field form (decision D2); this
  is a convenience for hand-written vectors. The value+mask form is rejected
  with a message citing D2.
