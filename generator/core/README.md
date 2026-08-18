# generator/core/

The pipeline's correctness-critical middle: the harness client, read-set
derivation, and the sparseness self-check.

| Module | Purpose |
|---|---|
| `state.py` | The closed state vocabulary from docs/DECISIONS.md §3.2 — element names, widths, hex encoding, the randomization envelope |
| `harness.py` | Client for the single-step harness wire protocol v1 (DECISIONS.md §4); one process serves many steps, which is what makes coverage closure affordable |
| `readset.py` | Differential probing (group bisection) to derive register read-sets, plus the mandatory self-fuzz that verifies the sparseness claim |

Memory read/write footprints are **exact** — the harness reports them from
hooks at `phys_read`/`phys_write`/`phys_fetch`. Only register reads are
derived by probing, and every derivation is verified by self-fuzz before a
vector may be emitted (the sparseness contract in spec/FORMAT.md).
