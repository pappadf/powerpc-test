# generator/

Turns the pinned `powerpc-sail` model into vector sets with measured coverage.

The generator talks **only** to the single-step harness's wire protocol
(docs/DECISIONS.md §4, and `HARNESS.md` for the protocol as built). It contains
no Sail code and never patches the model (the no-Sail-code-here rule in CONTRIBUTING.md): the model is a
black-box oracle, and the submodule pointer is the record of which oracle
produced which vectors.

Python 3, standard library only (decision D5).

## The pipeline

```
encodings/  ──►  candidate opcode  ──┐
values/     ──►  candidate state  ───┤
                                     ▼
                        core/harness.py  ── one step in the model
                                     │
                                     ├─► exact write-set + memory footprint
                                     ▼
                        core/readset.py  ── probe for the register read-set
                                     │
                                     ├─► self-fuzz: verify the sparseness claim
                                     ▼
                        core/vector.py   ── build the sparse vector
                                     │
                        coverage/        ── keep it only if it covers something new
                                     ▼
                        core/emit.py     ── provenance-stamped file
```

| Directory | Purpose | Brief |
|---|---|---|
| `core/` | Harness client, read-set derivation and self-fuzz, vector construction, file emission | §4.1, §5, §7 |
| `encodings/` | Per-instruction field models from the model's own `encdec` clauses; constrained-random fields plus tagged invalid-form variants | §8.1 |
| `values/` | Boundary-value libraries: integer and address corners, TestFloat-derived FP operands, functional coverage bins | §8.3 |
| `undefined/` | Per-instruction map of architecture-undefined outputs, feeding the vector `undefined` list | §4.2, §3.4 |
| `coverage/` | sailcov parsing, greedy set-cover closure, corpus re-minimization, the `UNCOVERED.md` work-list | §8.2 |
| `selfcheck/` | Pointer to the self-fuzz implementation, which lives beside probing in `core/` | §4.1 |

## Invariants no change may break

These are the properties that make a vector's sparseness claim trustworthy.
They are not style preferences:

- **Never sample uniform-random 32-bit words.** Every candidate opcode comes
  from a per-instruction field model (§8.1).
- **Read-sets are mechanically derived, never reasoned about** — the write-set
  and memory footprint come from the harness exactly; register reads come from
  differential probing (§4.1, decision D4).
- **Every emitted vector passes self-fuzz**, not a sample of them. A failure
  means a probing gap and is investigated, never silently skipped.
- **Over-approximating a read-set is safe; under-approximating is a bug.**
  A listed input that did not matter costs a few bytes. A missing one makes
  the vector fail nondeterministically on a *correct* emulator.
- **Every address stays inside the configured memory window** (§7.6), and no
  data access targets the exception-vector page.
- **Invalid forms never enter a normative tier** — the model traps where the
  manual says boundedly-undefined, so they go to `model-choice/` (§3.4.1).
- **Provenance is read from the live repository**, never from configuration,
  so a file cannot claim a model commit it was not generated against.

## Testing

```sh
python3 -m unittest discover -s generator/core/tests -t .
python3 -m unittest discover -s generator/coverage/tests -t .
python3 -m unittest discover -s generator/values/tests -t .
```

The probing and self-fuzz paths need a built harness; see `HARNESS.md`.
