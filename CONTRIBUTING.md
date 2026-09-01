# Contributing to powerpc-test

This repository generates single-instruction test vectors for the PowerPC 601
from the [`powerpc-sail`](https://github.com/pappadf/powerpc-sail) formal
model. Read [docs/DECISIONS.md](docs/DECISIONS.md) (binding contracts) and
[TODO.md](TODO.md) (the work plan) before making changes of any size. The
normative specifications are [spec/FORMAT.md](spec/FORMAT.md) (the file format)
and [spec/RUNNING.md](spec/RUNNING.md) (what a conforming runner must do).

**If you only want to run vectors against your emulator, you are in the wrong
document** — see [INTEGRATING.md](INTEGRATING.md). Consumers of released
vectors need neither this repository's submodule nor Sail.

---

## 1. Development setup

### 1.1 Clone with the submodule

```sh
git clone --recurse-submodules https://github.com/pappadf/powerpc-test.git
cd powerpc-test
# already cloned without it?
git submodule update --init
```

The `powerpc-sail/` submodule is the oracle, pinned by commit (the submodule-pinning rule).

### 1.2 Install Sail — use the binary release

**This is the single biggest onboarding friction, and the obvious route is the
wrong one.** Most Sail documentation tells you to install via opam, which
means an OCaml toolchain and a long build. You do not need it: upstream
publishes a self-contained binary release.

```sh
mkdir -p ~/.sail-toolchain
curl -fsSL https://github.com/rems-project/sail/releases/download/0.20.2-binary/sail-Linux-x86_64.tar.gz \
  | tar xz -C ~/.sail-toolchain
export PATH="$HOME/.sail-toolchain/sail/bin:$PATH"   # add to your shell rc
sail --version    # -> Sail 0.20.2 (sail2 @ 3b7af38...)
```

Two things that will otherwise cost you an afternoon:

* **Put the whole `bin/` on PATH, not just the `sail` binary.** Sail shells out
  to `z3` for constraint solving — even for `--version`. The release ships its
  own `z3` next to `sail` in that directory. Symlinking only `sail` gives you
  `Fatal error: SMT solver returned unexpected status 127`.
* **Keep the tree intact.** `sail --dir` resolves as `bin/../share/sail`, so
  the standard library is found relative to the binary. The directory is
  relocatable as a whole, but not splittable.

CI installs Sail exactly this way — see
[`.github/actions/setup-sail`](.github/actions/setup-sail/action.yml).

### 1.3 System packages

```sh
sudo apt-get install -y build-essential libgmp-dev zlib1g-dev
```

`libgmp` and `zlib` are what the Sail C runtime links against; `zlib` is also
what the reference runner uses to read `.json.gz` vector files. A PowerPC cross
assembler (`gcc-powerpc-linux-gnu`) is optional — only the submodule's own
`make test` needs it.

### 1.4 Python

Python 3 is the generator language (DECISIONS D5), **standard library only**
for the core pipeline. One optional extra improves local checking:

```sh
python3 -m pip install jsonschema   # full JSON Schema validation
```

Without it, `make validate-schema` degrades to a JSON syntax check *and tells
you it did*. CI always installs it.

### 1.5 Verify the setup

```sh
make check-pin   # submodule clean and matching the recorded pointer
make emulator    # builds powerpc-sail/build/ppc_p601 (a few minutes)
make lint        # schema + python + size gate; needs no Sail
```

`make help` lists every target.

---

## 2. Ground rules

These come from the brief and are not up for casual revision.

1. **No Sail code in this repository, and no patches to the model** (the no-Sail-code-here rule). powerpc-test treats the built emulator as a black-box oracle behind
   a CLI contract (the harness contract in generator/HARNESS.md, wire protocol in DECISIONS §4). Work that needs
   the model to do something new — notably the single-step harness — goes
   upstream to powerpc-sail, is merged to its `main`, and arrives here as a
   submodule bump. This avoids permanent patch-rebasing and keeps vectors
   asserting what the *model* does rather than what our fork of it does.

2. **The submodule may only ever reference commits reachable from powerpc-sail
   `main`** (the submodule-pinning rule). Never pin a local, unpushed, or branch-only commit:
   the pointer is the provenance record, and a commit no one else can fetch
   makes historical vectors irreproducible. CI enforces this
   (`pin-hygiene`), as does `make check-pin` for the clean/ahead half.

3. **Full tiers never enter git history** (the repository layout in README.md). Only `vectors/smoke/` is
   in-tree. `full/`, `mmu/`, `model-choice/` and soak corpora are hundreds of
   megabytes and ship as GitHub Release assets. They are gitignored, and
   `make check-size` fails on any tracked file over 5 MiB or any path under a
   release-only tier. A large file that reaches `main` cannot be removed
   without rewriting history.

4. **The spec is authoritative; the reference runner resolves its ambiguities**
   (the reference-runner contract in runners/reference/README.md). `spec/FORMAT.md` and `spec/RUNNING.md` are normative prose,
   but where they are silent or unclear, what `runners/reference/` does is the
   answer — and the ambiguity then gets fixed in the prose, in the same PR.
   Never "fix" the runner to match a reading of the spec that the spec does not
   actually state; state it.

5. **Do not start the generator before the spec and a working end-to-end pipe
   exist** (the milestone plan in TODO.md, explicit anti-goal). Sophistication fills an
   already-working pipe.

---

## 3. Build contracts

Components are built by different milestones and by different people, so a
handful of names are contracts. Change them deliberately, in one commit, in
both places.

| Name | Value | Fixed by |
|---|---|---|
| Core selection | `CORE` (default `p601`; one of `p601 p603 p604 p604e p750`) | top-level Makefile, and the submodule's |
| Model emulator | `powerpc-sail/build/ppc_$(CORE)` | submodule Makefile |
| Single-step harness | `powerpc-sail/build/ppc_$(CORE)_harness` | DECISIONS §4 |
| Harness build target | `make -C powerpc-sail harness CORE=$(CORE)` | this Makefile's `harness` |
| Harness wire protocol | line-oriented stdin/stdout, batch | DECISIONS §4.1–4.3 |
| Reference runner binary | `RUNNER_BIN` (default `runners/reference/ppc-runner`) | top-level Makefile |
| Runner build knobs | `CC` and `CFLAGS` declared `?=`, overridable | CI's `runner-build` job |
| Runner invocation | `$(RUNNER_BIN) --harness <path> --seed <n> --replays <n> <tier-dir>` | `RUNNER_FLAGS` |
| Generator entry point | `GENERATOR` (default `generator/generate.py`) | top-level Makefile |
| Generator invocation | `--tier <name> --out <dir> --seed <n>` | `GENERATE_CMD` |

`CORE` runs through everything. The model builds one core at a time and names
every artefact after it, the architected state vocabulary differs per core
(DECISIONS §3), and a vector file records the core it came from in
`provenance.model.core`. Generating vectors for one core and replaying them
against another is not a supported operation and the runner should not be
asked to do it.

Every one of these is a `?=` variable in the top-level `Makefile`: if your
component names something differently, either match the default or change the
default — do not special-case it in CI. CI drives everything through `make`
targets precisely so that what CI runs is what you can run locally.

---

## 4. The test layers, and how to run each

| Layer | Command | Needs | Catches |
|---|---|---|---|
| Lint | `make lint` | python3 | malformed schema, unparseable JSON, python syntax errors, oversized/forbidden files |
| Schema | `make validate-schema` | python3 (+`jsonschema`) | vector files that do not match `spec/vector.schema.json` |
| Pin hygiene | `make check-pin` | git | dirty submodule, checkout ahead of the pointer |
| Provenance | `make check-provenance` | git | vector files claiming a model commit this repo does not pin |
| Dry-run | `make dryrun` | runner + vectors, **no harness** | malformed vectors, runner regressions — *not* model or harness drift: the vector is its own oracle. Includes a negative control that proves the comparison engine still reports faults |
| Round-trip | `make test` | harness (M0) + runner (M1.8) + vectors (M1.7) | format drift, harness drift, non-determinism |
| Self-fuzz | `make selfcheck` | same | missed input dependencies — the sparseness claim (the sparseness contract in spec/FORMAT.md) |
| Model bump | opened automatically on PRs that move the pointer | generator (M3) | semantic model changes, reviewed as a snapshot diff |
| Cross-check | advisory workflow, non-blocking | an independent-implementation adaptation (M3.10) | model bugs and documented divergences |

Two habits worth forming:

* **`make selfcheck` before proposing vectors.** It re-runs the suite with a
  fresh random seed and 16 replays per vector, so a vector that secretly
  depends on unlisted state fails here rather than nondeterministically inside
  somebody else's emulator. It prints its seed; a failure is only useful if you
  quote it (`make test SEED=<seed> REPLAYS=16` reproduces it exactly).
### Why one CI job is a skeleton

Four of the five checks from the CI plan in .github/workflows/ci.yml run today. The fifth — the cross-check
against an independent implementation (§10.5) — needs `runners/crosscheck/`,
which does not exist. That job checks for the directory and reports "NOT RUN"
rather than passing, because a green tick for a cross-check that never
happened would be worse than no job at all.

---

## 5. Milestones

The full plan is in [TODO.md](TODO.md); the shape of it:

| | Milestone | Status |
|---|---|---|
| **M0** | Upstream single-step harness in powerpc-sail (state injection, one step, state dump, footprint, batch, coverage build) | critical path — nothing downstream is testable without it |
| **M1** | Spec written to completion + ~12 hand-written vectors flowing end to end | forces every format decision while change is cheap |
| **M2** | Reference runner complete + CI items 1, 2, 4 | |
| **M3** | Generator layers 1–3, coverage closure, smoke tier v0.1.0 + CI items 3, 5 | |
| **M4** | Full tier via Releases, fuzzing pass, `model-choice/` family | |
| **M5** | Isla symbolic residue, `mmu/` family, hardware runner | |

Work in milestone order. If you must decide an OPEN question (the decisions in docs/DECISIONS.md) to
proceed: decide it, record the decision *and its rationale* in the relevant
spec file or `docs/DECISIONS.md`, and mark it decided in TODO.md's ledger.

---

## 6. Proposing a change to the vector format

**This is the highest-stakes change in the project.** Everything else can be
regenerated; the format is the durable artifact (the project's mission) and every consumer
outside this repository has written a loader against it. Emulator authors will
not re-read the spec because we changed it quietly.

### 6.1 Classify the change first

The format carries a `MAJOR.MINOR` version in each file's top-level `format`
key, and `spec/FORMAT.md` §10 is authoritative on what each bump means. In
those terms:

| Class | Example | Version | Consumer impact |
|---|---|---|---|
| **Editorial** | wording, examples, a clarified sentence with no behavioural content | none | none |
| **Additive** | a new optional key; a new `flags` member; a new `tier` value | MINOR | old loaders keep working; they ignore what they do not know |
| **Restrictive** | a key that was optional becomes required; a value range narrows | MAJOR if readers must change, otherwise MINOR + a generator change | old *files* stay valid, old *generators* do not |
| **Breaking** | renaming or repurposing a key; changing what an existing field means; changing a default (e.g. what an absent `reservation` implies) | MAJOR | old loaders silently misread new files — the worst outcome |

The dangerous class is the one that looks additive but changes the meaning of
absence. Under sparse semantics (the sparseness contract in spec/FORMAT.md), *omission is a claim*: adding a
field whose absence used to mean "unconstrained" and now means "default value"
is a **breaking** change, however small the diff looks.

### 6.2 The process

1. **Open an issue first** using the format-change discussion, describing: the
   problem, the class above, what a consumer with an existing loader
   experiences, and the alternatives rejected. Do not open with a PR — the
   argument is the deliverable, not the diff.
2. **One PR changes all four artifacts together**, or it is incomplete:
   * `spec/FORMAT.md` — the normative prose;
   * `spec/vector.schema.json` — the machine-checkable form, validated against
     both good and deliberately-bad samples;
   * `runners/reference/` — the executable definition (the reference-runner contract in runners/reference/README.md). If the
     reference runner does not implement it, it is not in the format;
   * `CHANGELOG.md` — with the class marked, under `Unreleased`.
3. **Bump the `format` version** for anything other than an editorial change,
   per `spec/FORMAT.md` §10. Released files are self-describing by design: a
   consumer holding one file, with no access to this repository, must be able
   to tell which format revision it is and refuse what it cannot read. Note
   the asymmetry the spec draws — `vector.schema.json` is deliberately strict
   (`additionalProperties: false`) because it is a *publishing* gate, while
   runtime readers must ignore unknown keys within a MAJOR. Do not "fix" one
   to match the other.
4. **Regenerate and re-release the affected tiers.** A format change with old
   files still published under the same release is how consumers end up
   parsing two formats at once. Prefer a new release over editing an old one;
   corrections to *vector data* are handled per §"Correcting a vector" in
   [CHANGELOG.md](CHANGELOG.md).
5. **Never break a released file's meaning retroactively.** Files already
   downloaded cannot be recalled. If a released file is wrong, the answer is a
   new version plus a changelog entry that says what changed and why — not a
   redefinition of the old one.

### 6.3 What does *not* need this process

Correcting a wrong expected output (a model bug, or a generator bug) is a data
correction, not a format change: it needs a CHANGELOG entry and a version bump
of the vector data, and it is expected to happen — the model is unvalidated
against silicon (the honest-framing rule in README.md) and being correctable is a design property, not an
embarrassment.

---

## 7. Pull requests

* Keep the submodule pointer and everything else in **separate PRs** where you
  can. A model bump is a semantic change to what the vectors assert and gets
  its own review (the `Model bump review` workflow comments on it); mixing it
  with unrelated work hides that.
* The PR template's submodule checklist is not decoration — an unreachable or
  dirty pointer breaks reproducibility for every future checkout.
* Run `make lint` locally; it is the same check CI runs and it takes seconds.
* If CI skipped a job you expected to run, say so in the PR rather than
  assuming it passed.
