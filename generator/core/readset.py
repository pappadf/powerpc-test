"""Read-set derivation and the sparseness self-check.

This module carries the correctness burden of the whole project. The sparseness contract in spec/FORMAT.md
makes a vector's omissions a *universally quantified* claim -- for all values
of unlisted state, the listed outputs follow -- so a missed input dependency
does not make a vector merely imprecise, it makes it fail nondeterministically
on a *correct* emulator, which is the worst possible bug report.

Two mechanisms, per decision D4 (docs/DECISIONS.md):

1. Differential probing derives the register read-set: perturb candidate input
   elements, re-step, and see whether anything observable changes. Memory
   reads need no probing -- the harness reports them exactly from the hooks in
   ppc_mem.sail.

2. Self-fuzz verifies the result: randomize *everything* outside the derived
   read-set at once, N times, and require byte-identical observables. A
   failure means probing missed a dependency; such a vector is rejected and
   logged for investigation, never silently dropped.

Over-approximation is always safe (a listed input that did not matter only
makes the vector slightly larger); under-approximation is the bug. Every
judgement call here therefore errs toward including.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from .harness import FootprintOverflow, Harness, StepResult
from .state import (ELEMENTS, State, derive_fpscr_summary, is_randomizable,
                    width_of)

# How many perturbations per probe decision. More trials cost linear time and
# reduce the chance that a real dependency happens to be invisible for the
# values tried. Six rather than three because of a real miss: `add.` copies
# XER[SO] into CR0's SO bit, and with three random 1-bit draws there is a 12%
# chance all three land on the baseline value and the dependency goes unseen.
DEFAULT_PROBE_TRIALS = 6

# Fields at or below this width are swept instead of sampled -- for a 1-bit
# field, "random" is a coin flip that can miss the only value that matters,
# while a sweep cannot. Four rather than three so CR *fields* are swept too:
# the CR-logical instructions read and write bits of the same field, and
# `crand 0x1c,0x1d,0x1c` is a fixed point at both all-zeros and all-ones, so
# only an asymmetric bit pattern reveals that it writes at all.
NARROW_FIELD_BITS = 4

# Multiplier cap for the retry when bisection loses a signal it saw at the
# parent level. Bounded because a genuinely joint dependency will never
# localize no matter how many trials it is given.
MAX_PROBE_EFFORT = 9

# Self-fuzz replays. The sparseness contract in spec/FORMAT.md suggests N>=4; 8 is cheap given batch mode.
DEFAULT_SELFFUZZ_TRIALS = 8

# Randomized runs used to union the write-set (see derive_write_set). Lower
# than it once was: the harness now reports writes exactly, so this no longer
# has to recover writes a state diff could not see. What is left is the
# narrower job of catching writes that happen only for *some* inputs.
DEFAULT_WRITESET_TRIALS = 4


def observable(result: StepResult, watch: frozenset[str] | set[str]) -> tuple:
    """The part of a step's outcome a vector actually asserts.

    Comparing only this -- rather than the whole final state -- is what makes
    probing meaningful: unlisted state that was randomized is *expected* to
    differ, and only the written values, the exception, and the memory effects
    are claims.

    `watch` is the write-set from `derive_write_set`, and passing it in rather
    than reading `result.writes` is deliberate. The harness derives writes by
    diffing state around the step, so a write that stores the value the
    location already held leaves no trace; comparing `result.writes` between
    two runs would then report a spurious difference that is an artifact of
    the perturbation, not a dependency.
    """
    written = tuple(sorted((n, result.final.regs.get(n, 0)) for n in watch))
    mem_writes = tuple(
        sorted(
            (a.addr, a.width, result.final.read_bytes(a.addr, a.width))
            for a in result.mem_writes()
        )
    )
    # The *read* footprint is part of the outcome too, not just the writes.
    # For most instructions it is implied by the registers feeding the address,
    # but `lscbx` and the string loads choose how many bytes to read from
    # XER[BC] and XER[CMPB], so perturbing those changes which addresses are
    # read. Comparing writes alone made that invisible to probing, the read-set
    # came out short, and the vector then failed under a runner whose
    # randomization happened to pick a different byte count -- exactly the
    # nondeterministic failure on a correct implementation that the sparse
    # design exists to avoid.
    mem_reads = tuple(
        sorted((a.addr, a.width) for a in result.data_accesses() if a.kind == "read")
    )
    return (written, result.exception, mem_writes, mem_reads)


def derive_write_set(
    harness: Harness,
    initial: State,
    opcode: int,
    baseline: StepResult,
    seed: int = 0,
    trials: int = DEFAULT_WRITESET_TRIALS,
) -> set[str]:
    """The set of locations the instruction writes, over-approximated safely.

    The harness reports writes exactly (M0.8: the model's assignments are
    hooked, and a state diff is kept alongside purely to raise
    `ERR write-tracking-gap` if the two ever disagree). So this no longer
    exists to recover writes a diff could not see -- `add.` rewriting CR0 with
    the value it already held is now reported directly.

    What remains is narrower but still real: an instruction whose write-set
    depends on its inputs writes different things for different inputs, and a
    vector is replayed with all *unlisted* state randomized. Unioning across a
    few randomized runs covers that. In the usual case the dependency is also
    a read, so probing pins it and the variation disappears -- but the union
    costs four steps and does not rely on that having gone right.

    Only runs that reach the **same outcome as the baseline** are unioned. A
    perturbation that redirects the instruction down an exception path is a
    different vector, not more information about this one: folding its
    `SRR0`/`SRR1`/`DAR`/`DSISR` writes in here would put registers in the
    watch set that the baseline never touches, and probing would then read
    their leftover perturbed values as evidence of dependencies that do not
    exist.
    """
    rng = random.Random(seed ^ 0x317E5E7)
    writes = set(baseline.writes)
    free = candidate_elements()

    for trial in range(trials):
        probe = _perturbed(initial, free, rng, trial)
        try:
            result = harness.step(probe, opcode)
        except FootprintOverflow:
            # Perturbation sent the access somewhere wild and the footprint is
            # truncated. Nothing here can be trusted, so contribute nothing --
            # unioning a partial write-set would under-report.
            continue
        if result.exception == baseline.exception:
            writes |= result.writes
        else:
            # A run that took a different exception is a different vector and
            # must not contribute its bookkeeping (that is what put DAR/SRR0
            # in innocent instructions' watch sets) nor its completion-only
            # effects (unioning `reservation` from a run where lwarx did not
            # fault made faulting vectors claim a reservation write).
            #
            # FPSCR is the exception: its status and summary bits are
            # recomputed by the FP operation itself whichever way the
            # exception went, and dropping those runs is why FEX went missing
            # from `final` and correct emulators failed on it.
            writes |= {w for w in result.writes if w.startswith("fpscr.")}
    return writes


def _stable_offset(name: str) -> int:
    """A run-independent per-element offset (Python's hash() is salted)."""
    return sum(name.encode()) % 251


def _random_value(rng: random.Random, name: str, trial: int = 0) -> int:
    """A perturbation value for an element.

    Narrow fields are swept, not sampled. Wider ones are weighted toward
    extremes: a dependency that only shows up at a sign boundary or an
    all-ones pattern is exactly the kind uniform sampling misses, and those
    patterns cost nothing to try.
    """
    bits = width_of(name)
    mask = (1 << bits) - 1
    if bits <= NARROW_FIELD_BITS:
        # Sweep the whole domain across trials, offset per element so that
        # every narrow field is not driven through the same pattern in
        # lockstep -- which would hide a dependency on their combination.
        return (trial + _stable_offset(name)) & mask
    roll = rng.random()
    if roll < 0.15:
        return 0
    if roll < 0.30:
        return mask
    if roll < 0.40 and bits >= 32:
        return 1 << (bits - 1)
    if roll < 0.50 and bits >= 32:
        return mask >> 1
    return rng.getrandbits(bits) & mask


def _overrides(base: State, names, rng: random.Random, trial: int = 0) -> dict:
    """The perturbation as a delta rather than a whole state.

    Unused while probing runs on the reset-every-step path; kept beside
    `_perturbed` so the two cannot drift if the delta path is revived.
    """
    return {name: _random_value(rng, name, trial) for name in names}


def _perturbed(base: State, names, rng: random.Random, trial: int = 0) -> State:
    s = base.copy()
    for name in names:
        s.regs[name] = _random_value(rng, name, trial)
    # `SET` is a raw write with no architectural masking (HARNESS.md), so
    # perturbing an invalid-operation bit leaves VX/FEX stale unless they are
    # recomputed here. A dependency on VX then shows up, correctly, as a
    # dependency on the bits VX summarizes.
    derive_fpscr_summary(s.regs)
    return s


def candidate_elements(exclude: set[str] | None = None) -> list[str]:
    """Elements that could plausibly be read and are safe to perturb.

    Excludes CIA/NIA (set by the vector itself), the reservation (perturbed
    separately and deliberately, since it is one bit and always relevant to
    lwarx/stwcx.), and the non-randomizable machine-configuration registers,
    which vectors always specify rather than leave open.
    """
    exclude = exclude or set()
    return [
        n
        for n in sorted(ELEMENTS)
        if n not in exclude and is_randomizable(n) and n not in ("cia", "nia")
    ]


@dataclass
class ReadSetResult:
    reads: set[str]
    probe_steps: int
    inconclusive: list[str]  # groups kept whole because a split lost the signal


def derive_read_set(
    harness: Harness,
    initial: State,
    opcode: int,
    baseline: StepResult,
    watch: set[str],
    seed: int = 0,
    trials: int = DEFAULT_PROBE_TRIALS,
    candidates: list[str] | None = None,
) -> ReadSetResult:
    """Find which register elements the instruction's outcome depends on.

    Recursive group bisection: if randomizing a whole group never changes the
    observable outcome, no element in it is read, and the group is dismissed
    in one probe instead of |group| probes. That turns a ~150-element scan
    into roughly (reads x log(elements)) steps, which is what makes running
    this on every candidate vector affordable.
    """
    rng = random.Random(seed)
    watch = frozenset(watch)
    base_obs = observable(baseline, watch)
    cands = candidates if candidates is not None else candidate_elements()
    reads: set[str] = set()
    inconclusive: list[str] = []
    steps = 0

    def group_matters(names: list[str], effort: int = 1) -> bool:
        nonlocal steps
        for trial in range(trials * effort):
            probe = _perturbed(initial, names, rng, trial)
            steps += 1
            try:
                if observable(harness.step(probe, opcode), watch) != base_obs:
                    return True
            except FootprintOverflow:
                # Perturbing this group moved the instruction's memory
                # footprint far enough to overflow the harness's tracker. That
                # is not an error to route around -- it is the strongest
                # possible evidence that something in the group feeds an
                # address, so the group matters.
                return True
        return False

    def bisect(names: list[str], effort: int = 1) -> None:
        nonlocal inconclusive
        if not names:
            return
        if not group_matters(names, effort):
            return
        if len(names) == 1:
            reads.add(names[0])
            return
        mid = len(names) // 2
        left, right = names[:mid], names[mid:]
        before = len(reads)
        bisect(left, effort)
        bisect(right, effort)
        if len(reads) > before:
            return
        # The group as a whole changed the outcome but neither half did. Most
        # often that is a weak signal -- a dependency visible for only a few
        # input values -- rather than a genuine joint dependency, so try
        # harder before giving up: retrying at higher effort localizes it and
        # avoids dragging dozens of innocent elements into the read-set.
        if effort < MAX_PROBE_EFFORT:
            bisect(names, effort * 3)
            if len(reads) > before:
                return
        # Still unlocalized. Keep the whole group: over-approximating is safe,
        # guessing which element mattered is not.
        reads.update(names)
        inconclusive.append(",".join(names))

    bisect(list(cands))
    return ReadSetResult(reads=reads, probe_steps=steps, inconclusive=inconclusive)


@dataclass
class SelfFuzzResult:
    ok: bool
    trials: int
    first_divergence: str | None = None


def self_fuzz(
    harness: Harness,
    initial: State,
    opcode: int,
    baseline: StepResult,
    reads: set[str],
    watch: set[str],
    seed: int = 0,
    trials: int = DEFAULT_SELFFUZZ_TRIALS,
) -> SelfFuzzResult:
    """Verify the sparseness claim by randomizing everything unlisted at once.

    This is the check that stands between a subtle probing gap and a vector
    that fails nondeterministically in someone else's CI. It must run on every
    emitted vector (the sparseness contract in spec/FORMAT.md), not on a sample.
    """
    rng = random.Random(seed ^ 0x5EEDF0FF)
    watch = frozenset(watch)
    base_obs = observable(baseline, watch)
    free = [n for n in candidate_elements() if n not in reads]
    for i in range(trials):
        probe = _perturbed(initial, free, rng, i)
        try:
            result = harness.step(probe, opcode)
        except FootprintOverflow:
            # An unlisted element moved the memory footprint, so it is read
            # after all and the sparseness claim is false as it stands.
            return SelfFuzzResult(
                ok=False, trials=i + 1,
                first_divergence="memory footprint moved (unlisted address input)",
            )
        if observable(result, watch) != base_obs:
            return SelfFuzzResult(
                ok=False,
                trials=i + 1,
                first_divergence=_describe_divergence(baseline, result, watch),
            )
    return SelfFuzzResult(ok=True, trials=trials)


@dataclass
class Analysis:
    """Everything needed to emit one vector, with its claims verified."""

    baseline: StepResult
    writes: set[str]
    reads: set[str]
    selffuzz: SelfFuzzResult
    probe_steps: int
    inconclusive: list[str]

    @property
    def ok(self) -> bool:
        return self.selffuzz.ok


def analyze(
    harness: Harness,
    initial: State,
    opcode: int,
    seed: int = 0,
    probe_trials: int = DEFAULT_PROBE_TRIALS,
    selffuzz_trials: int = DEFAULT_SELFFUZZ_TRIALS,
    writeset_trials: int = DEFAULT_WRITESET_TRIALS,
    repairs: int = 2,
    baseline: StepResult | None = None,
) -> Analysis:
    """Full footprint analysis of one (state, opcode): the generator's workhorse.

    Order matters. The write-set comes first because it defines what "the
    outcome" even means; the read-set is then derived against it, and self-fuzz
    tries to break the result.

    `baseline` may be supplied by a caller that already stepped the candidate
    -- the generator does, so it can discard an out-of-window candidate before
    paying for the hundreds of probe steps a full analysis costs.

    On a self-fuzz failure the read-set is *repaired* rather than immediately
    rejected: the same bisection is re-run over the unlisted elements with more
    trials, which localizes the dependency probing missed. Repair is bounded --
    a vector that will not converge is a genuine tracing gap and must be
    reported (the sparseness contract in spec/FORMAT.md), not quietly patched until it passes.
    """
    if baseline is None:
        baseline = harness.step(initial, opcode)
    # Everything below perturbs a few elements of the same base state hundreds
    # of times. Installing the base once turns each of those steps from a
    # 131,072-character memory line into a handful of SETs.
    writes = derive_write_set(
        harness, initial, opcode, baseline, seed=seed, trials=writeset_trials
    )
    rs = derive_read_set(
        harness, initial, opcode, baseline, watch=writes, seed=seed,
        trials=probe_trials,
    )
    reads, probe_steps, inconclusive = rs.reads, rs.probe_steps, list(rs.inconclusive)

    sf = self_fuzz(
        harness, initial, opcode, baseline, reads, watch=writes,
        seed=seed, trials=selffuzz_trials,
    )
    for attempt in range(repairs):
        if sf.ok:
            break
        free = [n for n in candidate_elements() if n not in reads]
        extra = derive_read_set(
            harness, initial, opcode, baseline, watch=writes,
            seed=seed + 1000 * (attempt + 1), trials=probe_trials * 2,
            candidates=free,
        )
        probe_steps += extra.probe_steps
        if not extra.reads:
            break  # cannot localize it -- leave the failure standing
        reads |= extra.reads
        inconclusive.extend(extra.inconclusive)
        sf = self_fuzz(
            harness, initial, opcode, baseline, reads, watch=writes,
            seed=seed + 1000 * (attempt + 1), trials=selffuzz_trials,
        )

    reads = _couple_fpscr(reads, writes)
    return Analysis(baseline, writes, reads, sf, probe_steps, inconclusive)


def _couple_fpscr(reads: set[str], writes: set[str]) -> set[str]:
    """If the step touches FPSCR at all, list every FPSCR field as an input.

    FPSCR's bits are not independent. FX is set only on a 0->1 *transition* of
    an exception bit, so its result depends on the prior value of every status
    bit; FEX and VX are ORs recomputed from the enables and the status bits.
    Probing sees these couplings only when a perturbation happens to flip a
    transition, which makes the derived read-set unstable across seeds -- and
    an unstable read-set here means a vector that fails a correct emulator
    only sometimes.

    Over-approximating is always safe (the sparseness contract in spec/FORMAT.md), and this is a small,
    principled over-approximation: a handful of extra listed inputs on FP
    vectors in exchange for a claim that holds for every FPSCR value.
    """
    touches_fpscr = (any(w.startswith("fpscr.") for w in writes)
                     or any(r.startswith("fpscr.") for r in reads))
    if not touches_fpscr:
        return reads
    return reads | {n for n in ELEMENTS if n.startswith("fpscr.")}


def _describe_divergence(baseline: StepResult, other: StepResult, watch) -> str:
    """Human-readable first difference, for the rejection log."""
    for name in sorted(watch):
        a = baseline.final.regs.get(name, 0)
        b = other.final.regs.get(name, 0)
        if a != b:
            return f"{name}: baseline 0x{a:X}, perturbed 0x{b:X}"
    if baseline.exception != other.exception:
        return f"exception: baseline {baseline.exception}, perturbed {other.exception}"
    return "memory write contents differ"
