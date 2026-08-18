# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), with the additions
described under [Versioning policy](#versioning-policy) — because the primary
artifact here is not software but **data**: test vectors that are expected to
be found wrong in places and corrected over time (the honest-framing rule in README.md).

**Every entry that changes what a vector asserts is tagged with its cause**, so
a consumer can tell at a glance whether their emulator's new failure is a model
fix, a generator fix, or a change in the file format:

| Tag | Meaning | What a consumer does |
|---|---|---|
| `[model]` | the underlying powerpc-sail model changed; the vectors now assert different behaviour | investigate — the previous expectation was probably wrong, but check |
| `[generator]` | the model was right; our generation of the vector was wrong | re-download; your emulator was likely correct all along |
| `[format]` | the on-disk format changed | update your loader (see the version rules below) |
| `[spec]` | normative prose changed without a file-format change | re-read the affected section |
| `[coverage]` | vectors added or removed without changing existing expectations | nothing; more or fewer tests |

---

## [Unreleased]

**No vector tier has been released yet.** The repository is in milestones M0–M1
(see [TODO.md](TODO.md)): the upstream single-step harness and the format spec
come before any generation. The entries below describe scaffolding, not
shipped data.

### Added

- Repository skeleton per the repository layout in README.md, with `powerpc-sail` wired as a git
  submodule pinned to `676ef93`.
- `docs/DECISIONS.md`: the seven open questions from the decisions in docs/DECISIONS.md decided, plus
  the canonical state vocabulary and the harness wire protocol that the spec,
  the harness, the reference runner and the generator all share. `[spec]`
- Draft `spec/FORMAT.md`, `spec/RUNNING.md` and `spec/vector.schema.json`, with
  the still-open items marked. `[format]`
- CI (`.github/workflows/`): submodule pin and provenance hygiene (CI item 4)
  live; a lint job covering schema validation, python byte-compilation and a
  size gate that keeps release-scale tiers out of git history (the repository layout in README.md); and
  the round-trip, self-fuzz and model-bump checks. The cross-check (§10.5)
  is a skeleton: it reports "NOT RUN" until an independent-implementation
  adaptation exists, rather than passing for work it did not do.
- `CONTRIBUTING.md` (development setup, ground rules, build contracts, the
  format-change process) and `INTEGRATING.md` (the emulator author's guide:
  honest framing, the format, the sparseness contract, failure triage).
- A model-free `runner-dryrun` CI job and `make dryrun` target: replays the
  smoke tier with each vector as its own oracle, so the loader, randomization
  envelope and comparison engine are covered before the M0 harness exists —
  with a negative control (an injected fault that must be reported) so a
  comparison engine that compares nothing cannot pass it.
- Top-level `make` targets: `harness`, `runner`, `dryrun`, `lint`,
  `validate-schema`, `check-size`, `check-provenance`, `selfcheck`, `status`,
  `help`.
- Issue templates for vector disagreements and suspected model bugs, and a PR
  template carrying the submodule-hygiene checklist.

### Notes

- Nothing in this section changes any published expectation, because nothing
  has been published.

---

## Versioning policy

### What is versioned, and separately

Three things move at different rates and are versioned independently:

| Artifact | Versioned by | Where the version lives |
|---|---|---|
| **Vector data** (a tier, released) | a git tag and a GitHub Release, `vX.Y.Z` | the release, and `provenance.generator.version` inside every file |
| **The vector format** (`spec/`) | `MAJOR.MINOR`, rules in `spec/FORMAT.md` §10 | the top-level `format` key of every file |
| **The model** (powerpc-sail) | a commit sha | `provenance.model.commit`, and the submodule pointer in this repository |

The format version and the data version move independently — `spec/FORMAT.md`
§10 is explicit that a corrected vector set gets a new release and a changelog
entry, **not** a format bump. The one coupling is upward: a format MAJOR bump
forces a data MAJOR bump, because consumers must change their loader to read
the new files at all.

A released file therefore answers, on its own and offline, "what am I, and
where did I come from?" — which is the point: a consumer holding one
`add.json.gz` from a release two years old must be able to work out exactly
which model revision they are disagreeing with, without cloning anything.

### Vector data releases: `MAJOR.MINOR.PATCH`

- **MAJOR** — the file format changed in a way that breaks existing loaders
  (a key renamed or repurposed, the meaning of an absent field changed). Tagged
  `[format]`, and never done quietly; see CONTRIBUTING.md §6.
- **MINOR** — vectors added: new instructions, new tiers, new coverage, new
  *optional* fields that old loaders can ignore. Existing expectations
  unchanged. Tagged `[coverage]` or `[format]`.
- **PATCH** — **corrections**: an expected output that was wrong is now right,
  or a wrong vector was removed. Tagged `[model]` or `[generator]`.

**A PATCH release can change your pass/fail result.** That is not a violation
of the scheme, it is the scheme: these are corrections to data that was
generated from an unvalidated model. The `Fixed` section of a release is the
contract for learning exactly what moved, and every such entry names the
instructions affected and the cause.

### Correcting a vector

The lifecycle of "this vector is wrong":

1. A disagreement is reported (INTEGRATING.md §6) or found in CI's advisory
   cross-check.
2. It is triaged to one of: emulator bug (no change here), **model bug**, or
   **generator bug**.
3. A model bug is fixed **upstream in powerpc-sail** — never patched here
   (the no-Sail-code-here rule in CONTRIBUTING.md). It arrives as a submodule bump, whose PR carries the
   regenerated-tier diff for review as a snapshot test (CI item 3).
4. The affected tier is regenerated at the new pinned commit, so
   `provenance.model.commit` advances with it.
5. A PATCH release ships with a `Fixed` entry naming the instruction(s), the
   old and new expectation in words, the cause tag, and a link to the upstream
   fix or the issue.
6. The previous release is **left standing, not edited**. Files already
   downloaded cannot be recalled; rewriting a published asset means two
   different files exist under one version, which is worse than being wrong in
   a documented way.

Corrections are expected and are not an embarrassment: SingleStepTests shipped,
were found wrong in places by the community, and were corrected across
releases. Being correctable — provenance-stamped, versioned, changelogged — is
a design property of this project (the honest-framing rule in README.md).

### How provenance ties a file to a model commit

Every released file carries a provenance header (the provenance rules in spec/FORMAT.md):

```json
{
  "generator":  { "repo": "powerpc-test", "commit": "<sha>", "version": "1.2.0" },
  "model":      { "repo": "powerpc-sail", "commit": "<sha>" },
  "seed":       "0x...",
  "generated":  "2026-08-17T00:00:00Z",
  "mem_window": { "base": "0x00100000", "size": "0x00010000" },
  "tier":       "smoke",
  "instruction": "add.",
  "count":      500
}
```

Two invariants hold this together, and CI enforces both on every push:

- **the submodule pointer is the pin** — it is recorded in this repository's own
  history, so any historical checkout reproduces the exact oracle that
  generated that era's vectors, and the pointer may only ever name a commit
  reachable from powerpc-sail `main`;
- **`provenance.model.commit` equals that pointer** for every in-tree vector
  file (`make check-provenance`), so a bump that forgets to regenerate cannot
  reach `main` unnoticed.

`mem_window` is part of provenance because a system that cannot supply the
default 64 KiB window at `0x00100000` regenerates the tier with a different one
(the test-memory-window rules in spec/FORMAT.md); the file then says so, rather than the addresses inside it being
unexplainable.

### Release assets

Only `vectors/smoke/` is in git. `full/`, `mmu/`, `model-choice/` and any soak
corpora are hundreds of megabytes and exist **only** as release assets — they
must never enter git history (the repository layout in README.md), and CI's size gate enforces it.

[Unreleased]: https://github.com/pappadf/powerpc-test/commits/main
