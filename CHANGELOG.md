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

### Fixed

- `mtmsr` and `rfi` that turn `MSR[FE0|FE1]` on while `FPSCR[FEX]` is already
  set now take the floating-point enabled program exception, with SRR0 at the
  instruction that would have executed next, SRR1[11] set, and SRR1[15] clear
  on the 601 and set on the later cores (MPC601UM §5.4.7 and Figure 5-1;
  MPCFPE32B §6.4.7, Table 6-16). The model never consulted the FPSCR here, so
  the `mtmsr` vectors claimed no FPSCR dependency and a runner that
  randomized FEX could not pass them on a correct emulator. They now list
  every FPSCR field as read and pin it. Smoke tier regenerated at the new
  model pin; only `mtmsr.json.gz` changes beyond provenance. The reporting
  emulator was right. `[model]`

Resolutions of the 2026-09-02 external report (large 601 tier replay), and
what its investigation exposed. The smoke tier is regenerated at the new
model pin; every entry below says which side was wrong.

- `frsp` with a NaN operand now clears the low 29 fraction bits, per the
  round-to-single model's QNaN/SNaN cases (MPCFPE32B §D.4.1) — frsp is the
  one operation exempted from QNaN payload propagation (§3.3.2). Previously
  the payload propagated intact: `frsp` of `0x7FF800000002BBBB` asserted
  `0x7FF800000002BBBB` where hardware delivers `0x7FF8000000000000`. The
  reporting emulator was right. `[model]`
- `stwcx.` performs the alignment range check before consulting the
  reservation: §5.4.3's "cannot generate an exception" for a
  reservation-less `stwcx.` is scoped to the data access exception, while
  §5.4.6.1's range check runs "before the instruction begins execution". A
  reservation-less `stwcx.` at a faulting EA (the reported `0xFFFFFFFE`, a
  256 MB crossing via the 4 GB wrap) now takes the alignment exception
  instead of completing with CR0 = SO. `lwarx`/`eciwx`/`ecowx` get the same
  up-front check. The reporting emulator was right. `[model]`
- Alignment rules are per-core (`core_alignment_fault`): the 601's blanket
  256 MB-crossing fault no longer leaks onto the 603e/604/604e/750 — none
  of which has it — and those cores now fault a misaligned floating-point
  access, `lmw`/`stmw`, `lwarx`/`stwcx.` and `eciwx`/`ecowx` outright, as
  their §4.5.6 chapters require (with the 603e's DAR = EA + 4 quirk). The
  report's item 4 attributed its twelve 604 X-form load/store disagreements
  to 601/604 differences needing a skip list; they were this model bug —
  do not extend `skip_604` for them. `[model]`
- The FPSCR's implemented-bit mask is per-core (`core_fpscr_implemented`):
  VXSOFT, VXSQRT and NI exist on every core but the 601 and are now sticky,
  FX-transitioning, VX-summarized bits there, with `fpscr.vxsoft`,
  `fpscr.vxsqrt` and `fpscr.ni` joining those cores' element vocabulary
  (FORMAT.md §3.3; `ni` is held, never randomized — the model carries it as
  state without the non-IEEE mode's semantics). The report's item 3 fix
  (narrowing VXSOFT/VXSQRT to match the model) is correct for the 601
  ONLY — do not narrow them on the later cores. `[model]` `[format]`
- The generator's window check inspects the effective address an
  instruction COMPUTED, not just the accesses it performed, so a
  reservation-less `stwcx.`, a cache-control no-op or an `eciwx`/`ecowx`
  can no longer ship an out-of-window EA (FORMAT.md §7.2). All six shipped
  smoke `stwcx.` vectors carried one — one inside the reserved
  exception-vector page — which is how the reported `stwcx.` at
  `0xFFFFFFFE` existed at all. A written DAR is window-checked too (the
  shipped `lmw`/`ecowx` vectors asserted DARs like `0xFFFFFFD2`), and
  `spec/validate.py` now rejects an out-of-window `final.dar`. `[generator]`
- The undefined map's misaligned-`lwarx`/`stwcx.` entry is gated to the 601
  and to EAs where no boundary rule fires: it had tested only a 4 KB page
  crossing, with no look at MSR[DT] or 256 MB boundaries, so the reported
  vector shipped asserting `cr0` where the outcome was an alignment
  exception. On the later cores a misaligned EA faults — defined, never
  marked. `[generator]`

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
