# powerpc-test — single-instruction test vectors for 32-bit PowerPC

Test vectors for validating PowerPC emulators, generated from the
[`powerpc-sail`](https://github.com/pappadf/powerpc-sail) formal model — and,
eventually, for validating that model against real silicon.

The model covers five 32-bit PowerPC parts — **601, 603, 604, 604e and 750
(G3)** — and every part of this repository is parameterised by which one, via
`CORE=`:

```sh
make emulator CORE=p750     # build the oracle for the G3
make harness  CORE=p750
```

Their architected state is not the same set (the 601 has MQ, the real-time
clock and one unified BAT array; the later cores have the time base and split
IBAT/DBAT arrays, and their own breakpoint, performance monitor and thermal
registers), so **a vector is only meaningful against the core it was generated
from**. Every file says which in `provenance.model.core`; a reader that finds
the key absent may assume `p601`, because everything released before the model
covered more than one core is a 601 file.

`vectors/smoke/` — the tier committed here — is a 601 tier, and `CORE`
defaults to `p601` accordingly.

A vector is a triple: **input state** (the architected register and memory
state the instruction's result depends on), **one instruction** (the 32-bit
opcode), and **output state** (the state the instruction produces). The direct
inspiration is [SingleStepTests](https://github.com/SingleStepTests) (Tom
Harte's ProcessorTests) for the 68000 and friends: per-opcode JSON files that
any emulator can replay without integrating a reference implementation.
Nothing like it exists for PowerPC.

What makes these vectors different from that precedent is that **inputs are
sparse**. A vector lists only the state its result depends on, which makes it a
*universally quantified* claim: for all values of everything unlisted, this
instruction produces exactly this result and touches nothing else. A runner may
therefore randomize every unlisted register on every replay, and an emulator
that reads a register it shouldn't fails almost surely — where a fixed
full-state vector would pass by coincidence.

## A note on AI

**AI tools were used in the making of this project** — writing the generator
and the reference runner, drafting the specification, and deriving the vectors.
That is worth stating plainly up front, because these vectors are offered as a
*reference* against which other people will judge their emulators, and you
should know how they were produced before trusting them as ground truth.

## What the vectors assert — honest framing

The `powerpc-sail` model **has not been validated against real PowerPC
hardware** for any of the five cores, and neither have these vectors. They
assert **conformance to the model, not to silicon**.

- The model *will* contain bugs. Vectors are **versioned, correctable
  artifacts** — exactly as SingleStepTests' vectors were shipped, found wrong in
  places by the community, and corrected across releases. Every file carries
  provenance (generator commit, model commit, seed), so a consumer knows
  precisely which model revision they are disagreeing with.
- If your emulator disagrees, that is a bug report worth filing either way: it
  is either a bug in your emulator or a bug in the model, and both are useful.
  See [INTEGRATING.md](INTEGRATING.md) for how to report one.
- A future bare-metal runner for real hardware ([hardware/](hardware/)) is what
  would upgrade the claim from "conformance to the model" to "conformance to
  silicon", and its results would flow back into `powerpc-sail` as the hardware
  validation its README asks for.

## Status

> **Pre-release.** No vector tier has been released yet; the in-tree `smoke`
> tier is generated, verified, and replayed by CI, but it does not yet cover
> the whole instruction set.

| Piece | State |
|---|---|
| Vector format specification — [spec/FORMAT.md](spec/FORMAT.md), [RUNNING.md](spec/RUNNING.md), JSON Schema, dependency-free validator | **done** |
| Single-step harness over the model (upstream, in `powerpc-sail`) | **done** — exact write-sets, memory footprints, ~65k vectors/sec |
| Generator — encoding models for all 206 encodings, boundary-value libraries, undefined-output map, read-set derivation with self-fuzz | **done** |
| Portable C reference runner — the executable definition of the spec | **done** |
| `smoke` tier | **1154 vectors over all 206 encodings**; not yet the minimized closure set it is meant to be |
| Coverage closure loop | runs; the tier measures **49.6%** of the model's 4331 instrumented locations |
| `full` tier at SingleStepTests scale | not started |
| `mmu/` and `model-choice/` families | format supports them; not yet generated |
| Bare-metal hardware runner | not started — deliberately last |

## Validation

> These checks establish that the vectors are *self-consistent and faithful to
> the model*. None of them can catch a bug in the model itself; that is what
> the cross-check and the hardware runner are for, and neither exists yet.

1. **Round-trip** — every vector is replayed back through the model by the C
   reference runner, with all unlisted state randomized afresh on each replay.
   Currently 1890 executions per seed across four seeds, zero failures.
2. **A second, independent replayer** (`generator/replay.py`, Python) checks
   the same tier. A format misunderstanding has to occur twice, in two
   languages, to escape — and this has already caught a real defect the C
   runner did not.
3. **Self-fuzz at generation time** — before a vector is emitted, everything
   outside its derived read-set is randomized N times and the outputs must be
   byte-identical. A vector that fails is rejected and reported, never shipped;
   the whole point is that a missed input dependency would make a *correct*
   emulator fail nondeterministically.
4. **Schema and spec validation** — every file is checked against
   `spec/vector.schema.json` and against `spec/validate.py`, which enforces the
   rules JSON Schema cannot express (window confinement, `undefined`/`final`
   disjointness, provenance agreement).
5. **Provenance and pin hygiene** — CI fails if the submodule is dirty, ahead of
   the recorded pointer, references a commit unreachable from `powerpc-sail`
   `main`, or if any vector claims a model commit other than the pinned one.

## Three audiences

### 1. Vector consumers (emulator authors)

You need **none** of this repository's tooling, the submodule, or Sail.
Download a tier, read [INTEGRATING.md](INTEGRATING.md), and either adapt the
reference runner in [runners/reference/](runners/reference/) — you replace one
function — or write your own loader against [spec/FORMAT.md](spec/FORMAT.md).
The `smoke` tier lives in-tree under [vectors/smoke/](vectors/smoke/).

### 2. Generator contributors

```sh
git clone --recurse-submodules https://github.com/pappadf/powerpc-test.git
cd powerpc-test
make emulator harness      # builds the pinned model (needs Sail)
make test                  # replay the smoke tier through it
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the toolchain, and
[docs/DECISIONS.md](docs/DECISIONS.md) for the contracts every component
implements against. This repository contains **no Sail code and no patches to
the model**: the model is a black-box oracle behind a documented wire protocol,
and the submodule pointer records which oracle produced which vectors.

### 3. Hardware-runner users

Later milestone. [hardware/](hardware/) will hold a bare-metal supervisor-mode
harness for real 601 machines, fed vector batches over serial.

## Building

Needs a C compiler and `zlib` for the reference runner — nothing else, so it
can be dropped into your own tree. Generating vectors additionally needs the
`sail` compiler (developed against 0.20.2; the relocatable
[binary release](https://github.com/rems-project/sail/releases) works without
an OCaml toolchain), `z3`, `libgmp-dev` and Python 3.

```sh
make -C runners/reference    # ./ppc-runner, the only thing consumers build
make emulator harness        # the model and its single-step harness
make generate                # regenerate a tier
make test                    # round-trip the smoke tier
make lint                    # schema, python, size gate
```

## Layout

```
spec/               The vector format — the durable artifact everything else
                    conforms to: FORMAT.md, RUNNING.md, JSON Schema, validator
generator/          Turns the model into vector sets with measured coverage
runners/reference/  Portable C reference runner; the executable definition of
                    the spec, and what emulator authors adapt
vectors/smoke/      The small in-tree tier; larger tiers ship as releases and
                    never enter git history
hardware/           Bare-metal 601 runner (later milestone)
docs/DECISIONS.md   The binding contracts: state vocabulary, wire protocol,
                    memory window, and the reasoning behind each
powerpc-sail/       The formal model, as a pinned git submodule
```

## License

MIT, matching `powerpc-sail`. See [LICENSE](LICENSE).
