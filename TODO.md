# TODO — work plan for powerpc-test

Binding contracts: [docs/DECISIONS.md](docs/DECISIONS.md). Normative specs:
[spec/FORMAT.md](spec/FORMAT.md) and [spec/RUNNING.md](spec/RUNNING.md). Read
the cited sections before starting a task — those decisions are settled.

Ground rules that no change may break:

- powerpc-test contains **no Sail code and no patches to the model** (the no-Sail-code-here rule in CONTRIBUTING.md). The model is a black-box oracle behind the wire protocol.
- The submodule may only reference commits reachable from powerpc-sail `main`
  (the submodule-pinning rule in CONTRIBUTING.md).
- Full tiers never enter git history; only `vectors/smoke/` is in-tree.
- **Never emit a vector whose sparseness claim has not been verified**, and
  never drop a candidate without counting it. Silence about a dropped
  candidate is indistinguishable from coverage.

---

## Status

| Milestone | State |
|---|---|
| **M0** — upstream single-step harness | **Complete and merged upstream** (powerpc-sail PR #1, `4ca53ef`). Submodule pointer bumped; CI items 1–3 are live. |
| **M1** — spec + skeleton + end-to-end | **Complete.** |
| **M2** — reference runner + CI 1, 2, 4 | **Complete**; CI 1/2 now live. |
| **M3** — generator layers 1–3 + closure | **Mostly complete.** Coverage loop written but not yet driven end-to-end; tier covers 56 of 206 encodings. |
| **M4** — full tier, fuzzing, model-choice | Not started. |
| **M5** — Isla, `mmu/`, hardware runner | Not started. |

What exists and is verified today:

- **320 vectors across 56 instructions** in `vectors/smoke/`, every one with a
  mechanically derived and self-fuzz-verified read-set, architecture-undefined
  outputs marked from the citation-backed map, and provenance naming the merged
  model commit `7966de4`.
- **Round-trip green**: the C reference runner replays the whole tier through
  the Sail model, 6 randomized replays per vector across 4 seeds -- 1890
  executions per seed, zero failures -- plus an independent Python replayer at
  3 further seeds, and 56/56 files valid against both the schema and
  `spec/validate.py`.
- **308 unit/integration tests** across `generator/{core,coverage,values,
  undefined,encodings}`, plus the runner's own C suite (~15,700 checks) and
  the harness's 21 self-tests.
- Harness throughput **~73,000 steps/sec** native.

---

## M0 — the upstream single-step harness (landed)

- [x] M0.1–M0.6 — protocol, state injection, one-step execution, footprint
      hooks, batch mode, coverage build. See `generator/HARNESS.md`.
- [x] **M0.7 — merged upstream** (powerpc-sail PR #1) and the submodule pointer
      bumped to `4ca53ef`. CI items 1-4 now run unconditionally.

      The readiness-detection script that used to gate them has since been
      removed: once every component it looked for existed, it gated nothing,
      and it had been wrong in both directions — first reporting M0 absent
      after the merge (it grepped for a literal binary name the Makefile
      parameterises), then reporting the model-bump regeneration ready when
      `make generate` could not in fact regenerate a tier. A probe wrong in
      the "not ready" direction silently withholds CI coverage; wrong the
      other way it promises coverage that fails. Jobs now run unconditionally,
      so a missing input is a failure rather than a skip.
- [x] **M0.8 — register writes are reported exactly.** Implemented on submodule
      branch `harness-exact-writes` (`dbaa5b4`), **not merged**. Sail 0.20.2
      offers no systemic register-write instrumentation, so this is an explicit
      hook (`harness_note_write(reg, mask)`) at **95 call sites** across 12
      model files -- far more than M0's four, and that cost was taken
      deliberately rather than hooking only the accessors, which would
      under-report and so be worse than the status quo. The XER/FPSCR bit masks
      are derived from the bitfields themselves, so they cannot drift from the
      layout. The state diff is kept alongside and raises
      `ERR write-tracking-gap` if the two ever disagree; 82,400 fuzzed vectors
      across all 206 forms found no gap. Throughput cost ~4%.

      `crand 0x1c,0x1d,0x1c` now reports `FW cr7` from both fixed points, which
      is the case that escaped into the tier and was caught only by the
      independent runner. Remaining inexactness: granularity is per named
      element, so `fpscr_raise` reports all 23 `fpscr.*` elements -- coarse,
      but literally what the assignment does, and coarse is the safe direction.
- [x] **M0.9 — MMU walk traffic is separated**, reported as `FTR`/`FTW`. The
      Python client distinguishes it via `StepResult.walk_accesses()`; core
      vectors are unaffected (translation off) and the `mmu/` family (M5.2)
      now has what it needs.
- [x] **M0.10 — the memory-tracking limit is gone.** Root cause was exact: the
      table held 65536 entries and the window is `0x10000` bytes, so a vector
      filling its window plus one byte outside overflowed. Tables now grow on
      demand; no access can be truncated.
- [x] **M0.11 — merged upstream** (powerpc-sail PR #2). Submodule pointer is
      `7966de4`; the tier is regenerated against it and provenance names it.

## M3 — finishing the generator

- [x] M3.1 language (Python 3) · M3.2 encodings (206/206 parsed, 77,818
      opcodes cross-validated against the real decoder) · M3.3 value libraries
      · M3.4 undefined map · M3.5 generation core.
- [x] **M3.5a — the undefined map is wired in.** `mullw`/`divw`/`divwu`/
      `mulhw` mark `mq` undefined, the POWER divides mark their quotient, and
      the FP ops mark the §2.5.5 single-representable cases. Two bugs surfaced
      wiring it: filtering the map's verdict against the observed write-set
      produced empty lists everywhere (the model leaves undefined results
      unchanged, so no write is seen -- the verdict is unioned into the
      write-set instead), and a fabricated `ea` for a store that never happened
      named a reserved-page address that neither validator checked.
      `spec/validate.py` now checks memory names in `undefined`.

- [ ] **M3.5b — wire the value libraries into candidate generation.**
      `generate.py` currently uses its own small `_INT_CORNERS` list. The real
      boundary-value libraries (`generator/values/`: integer corners, TestFloat
      operand sets, window-relative address corners) are unused, so FP
      coverage in particular is far weaker than it should be — FP is both the
      most valuable target and the most likely home of model bugs (the 601 scope in docs/DECISIONS.md).
- [x] **M3.6 — the coverage loop runs end to end** (`generator/coverage/close.py`;
      `make minimize` re-runs set-cover from stored bitmaps with no harness).
      Real numbers against model `4ca53ef`: the build instruments **4317
      locations** (306 function entries, 1190 branches, 2821 branch targets).

      **The shipped smoke tier is not the minimized closure set the tier definitions in spec/FORMAT.md says
      it is.** Replayed through the instrumented harness it covers 1297/4317 =
      **30.0%**, and only 20.5% of branch *targets* -- the "both arms" metric
      that matters most. 82 of its 328 vectors carry all of that coverage; the
      other 246 are redundant on this metric. A larger generated run
      (all 187 instructions, 1475 candidates) reaches 50.5% and keeps 241.
      Neither run saturated: both ran out of candidates rather than stopping
      for lack of new coverage, so 50.5% is a floor, not a ceiling.

      `UNCOVERED.md` attributes 3020 uncovered locations to causes, with only
      9 branches left UNREVIEWED. The largest single cause is simply that 139
      instructions have no vectors in this tier -- which is M3.8, not a
      coverage-loop problem.
- [ ] **M3.6a — close the gap the measurement exposed.** Raising the tier from
      30% needs M3.8 (all 206 instructions) first, then directed FP operands
      for the softfloat internals, then a run that actually saturates. Note
      that a "smoke tier" of 82 vectors carrying the same coverage as 328 is
      itself a finding: the tier should probably *be* the minimized set, per
      §8.5, rather than a fixed count per instruction.
- [ ] M3.7 — report functional-bin fill (`generator/values/bins.py`, 1,122
      bins) and treat unfilled bins like uncovered branches.
- [ ] **M3.8 — generate all 206 encodings**, not the current 56. Then tag
      v0.1.0 and start the changelog. No longer blocked: provenance names the
      merged commit `4ca53ef`, and `generate.py` no longer passes
      `allow_dirty`, so generation now fails outright rather than stamping a
      model commit nobody else could check out.
- [ ] M3.9 — CI model-bump review: the git half is live; the regeneration half
      needs M0 + M3.

## M4 — full tier, fuzzing, model-choice

- [ ] M4.1 — full tier at SingleStepTests scale, GitHub Releases only.
- [ ] M4.2 — coverage-guided fuzzing (libFuzzer/AFL++ over the generated C)
      to shrink `UNCOVERED.md`; feed discoveries back through the normal
      pipeline so they are footprinted and self-fuzzed like anything else.
- [ ] M4.3 — `model-choice/` family. The encodings layer already tags
      invalid-form variants and has **observed** that the model sends them to
      `ILLEGAL`, so this is mostly plumbing. Decision D6 says ship them marked
      `"normative": false`.
- [ ] M4.4 — done ahead of schedule: `INTEGRATING.md` exists.

## M5 — stretch

- [ ] M5.1 — Isla port for the symbolic residue. Only justified by what
      fuzzing fails to close. Check Sail-version compatibility early.
- [ ] M5.2 — `mmu/` family (the mmu/ family design in spec/FORMAT.md). Needs M0.9. The format already
      accommodates it; `RUNNING.md` already carries the per-family envelope and
      the cold-TLB rule.
- [ ] M5.3 — bare-metal 601 hardware runner. Deliberately last.

---

## Known limitations (real, reproducible, not yet fixed)

1. **Write-set detection is heuristic for read-modify-write operations.**
   Diff-based detection cannot see a write of the value already present. The
   generator mitigates with two saturating runs, deterministic sweeps of
   fields ≤ 4 bits, and 10 randomized trials. The real fix is M0.8. A missed
   write is the *dangerous* direction — the vector tells a runner to expect a
   location unchanged that the instruction rewrites.
2. **`tw` still has a read-set derivation gap**, caught by self-fuzz and
   therefore rejected rather than shipped (~1 candidate per run): whether the
   trap fires depends on the operands in a way bisection sometimes fails to
   localize.

   `lscbx` is now fixed, and how it was found is worth recording. Probing
   compared only the memory *write* footprint, so an input that changed which
   addresses were *read* was invisible; `observable()` now compares the read
   footprint too. That alone was not enough, because `lscbx` stops at the
   first byte equal to `XER[CMPB]`, which for ~22 random bytes happens about
   9% of the time — six probe trials miss it more often than not, and
   self-fuzz's eight let roughly half through. Such vectors passed generation
   and then failed a correct implementation only under some runner seeds.
   `READ_SET_FLOOR` in `generate.py` now lists the inputs those instructions
   always consult. **A dependency whose visibility is data-dependent cannot be
   found by sampling** — that is the general lesson, and any future
   instruction with the same shape needs an entry there.
3. **FPSCR read-sets are over-approximated on purpose.** Any step touching
   FPSCR lists every FPSCR field as an input, because FX is set only on a 0→1
   transition and FEX/VX are recomputed ORs, coupling all the bits. Safe, but
   FP vectors are less sparse than they could be.
4. **Generator throughput is Python-bound**: ~90 steps/sec end-to-end versus
   the harness's 73,000. Analysis costs ~100 steps per candidate. Fine for the
   smoke tier, far too slow for M4's full tier — batch the wire protocol or
   move the hot loop out of Python before attempting scale.
5. **Alignment exceptions are unreachable in the core family** with the
   default window (DECISIONS.md D7, FORMAT.md §7.5). They arrive with `mmu/`.
6. **`DEC_pending`/`ext_int_pending` are not expressible** in v1, so an
   `mtspr DEC` that latches an exception request cannot be represented
   (DECISIONS.md §4.1).
7. The values agent's `undefined/REVIEW.md` lists 6 over-marking judgements
   needing human confirmation — most notably HID0 marked undefined wholesale
   because Table 2-22's bit list was unavailable.

## Spec fixes the reference runner surfaced

The runner is the executable definition of the spec, so where it had to choose,
the prose needs a decision (full list in `runners/reference/README.md`):

- [ ] `spec/examples/invalid-hex-width.json` breaks the *emitter* padding rule
      but not any *reader* rule, so a conforming reader and `validate.py`
      disagree about it. Either add "readers MUST reject under-padded values"
      to FORMAT.md §2, or rename the example.
- [ ] RUNNING.md §3.4 should acknowledge partial memory randomization
      (the runner scatters 32 bytes per page by default; full fill is 40×).
- [ ] RUNNING.md §3.3's default table should carry an explicit `nia` row.
- [ ] State that a null `exception` is checked through ordinary state
      comparison rather than out-of-band signalling.
