# generator/selfcheck/

Generation-time verification of the sparseness claim (the sparseness contract in spec/FORMAT.md).

**The implementation lives in [`../core/readset.py`](../core/readset.py)**, next
to the probing that derives the read-set, because the two are one mechanism:
probing proposes a read-set and self-fuzz disproves it. Splitting them across
directories would have let a change to one silently invalidate the other.

- `derive_read_set()` — differential probing by group bisection.
- `self_fuzz()` — randomize everything outside the derived read-set, N times,
  and require byte-identical observable outcomes.

Every emitted vector must pass `self_fuzz`; it is not a sampling check. A
failure means probing missed a dependency, which would make the vector fail
*nondeterministically* on a correct emulator — the worst possible bug report,
and the specific risk the sparse-input design takes on. Such vectors are
rejected and logged for investigation, never silently skipped.

CI re-runs the same check on a random sample of released vectors with a fresh
seed (CI item 2), so a probing gap that slips through generation still has a
second chance to be caught.
