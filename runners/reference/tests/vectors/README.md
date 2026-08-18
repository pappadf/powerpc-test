# Runner test fixtures — NOT conformance data

These files exercise the runner: the loader, the randomization envelope, the
three output categories, the report format. They are hand-authored and their
expected values are **plausible but not model-verified**. Nothing here is a
statement about what a PowerPC 601 does.

Real vectors live in `/vectors/`, are generated from the powerpc-sail model,
and carry a real `provenance.model.commit`.

| File | What it exercises |
|---|---|
| `sample.json` | the common shapes: `add.` (CR field), `lwz` (`initial.mem` + `accesses`), `stwcx.` with and without a reservation (`final.mem`, reservation), `sc` and `tw` (exception outcomes, SRR0/SRR1/MSR per FORMAT.md §4.7), `fadds` (FPSCR named fields) |
| `undefined.json` | output category 3: `divs.` by zero, with `gpr4`, `mq` and `cr0` listed in `undefined` |
| `timing.json` | `flags.timing` and `--skip-timing`, via `mfspr r3,DEC` |
| `model-choice.json` | `provenance.normative == false` — deliberately wrong expectations, to prove a disagreement here never reaches the exit status (decision D6) |

`../bad/` holds ~47 deliberately invalid files, one defect each; every one must
be rejected with exit status 3 and a message naming the rule it broke.
