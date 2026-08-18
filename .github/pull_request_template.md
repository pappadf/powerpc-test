<!--
Thanks for contributing. Delete the sections that do not apply — but read the
submodule checklist even if you think you did not touch the submodule, because
`git submodule update` can move the pointer without you noticing.
-->

## What this changes, and why

<!-- One paragraph. If it changes what a vector asserts, say so in the first sentence. -->

## Type of change

- [ ] Documentation / comments only
- [ ] Tooling, CI, or build
- [ ] Spec change — **vector format** (see CONTRIBUTING.md §6; classify below)
- [ ] Generator or reference runner behaviour
- [ ] Vector data (added, regenerated, or corrected)
- [ ] Submodule pointer bump (model change)

If this is a **format change**, its class (CONTRIBUTING.md §6.1):

- [ ] Editorial &nbsp;&nbsp; - [ ] Additive &nbsp;&nbsp; - [ ] Restrictive &nbsp;&nbsp; - [ ] Breaking

<!--
Reminder: a change that alters what the *absence* of a field means is BREAKING,
however small the diff looks. Sparse vectors make omission a claim (the sparseness contract in spec/FORMAT.md).
-->

## Submodule hygiene (the submodule-pinning rule in CONTRIBUTING.md)

- [ ] `git status` shows **no** unintended change to the `powerpc-sail` pointer
- [ ] If the pointer moved, the new commit is **pushed to and reachable from
      powerpc-sail `main`** — never a local, unpushed, or branch-only commit
- [ ] The submodule working tree is **clean** (no local edits to the model —
      this repository contains no Sail code and no patches, the no-Sail-code-here rule in CONTRIBUTING.md)
- [ ] `make check-pin` passes locally
- [ ] If the pointer moved, I have read the **Model bump review** comment this
      PR's CI posts, and every changed expected output is explainable by the
      upstream commits and is a change I believe is a *fix*

## Checks

- [ ] `make lint` passes locally
- [ ] `make test` / `make selfcheck` pass, or are not applicable yet (say which)
- [ ] No file over 5 MiB and nothing under `vectors/full/`, `vectors/mmu/`,
      `vectors/model-choice/` or `vectors/soak/` is committed — full tiers ship
      via Releases and must never enter git history (the repository layout in README.md)
- [ ] `CHANGELOG.md` updated under `Unreleased`, with the cause tag
      (`[model]`, `[generator]`, `[format]`, `[spec]`, `[coverage]`), if this
      changes anything a consumer can observe
- [ ] Any OPEN question decided here is recorded with its rationale (in
      `docs/DECISIONS.md` or the relevant spec file) and marked in TODO.md

## CI jobs that were skipped

<!--
The cross-check job (CI item 5) reports NOT RUN until an
independent-implementation adaptation exists. If any job you expected to cover
this change did not run, say so here rather than letting a green tick imply
coverage that was not there.
-->
