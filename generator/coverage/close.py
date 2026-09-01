#!/usr/bin/env python3
"""Run the coverage-closure loop against the instrumented harness (the coverage-closure design).

This is the loop the brief describes, wired to the real binary:

    candidate (state, opcode)
        -> one STEP in build/ppc_p601_harness_cov
        -> that step's branch bitmap, from --coverage-per-step
        -> keep it only if it covers something nothing kept so far covers
        -> saturate, re-minimize, store the bitmaps, publish UNCOVERED.md

Two things about the wiring are worth knowing before changing anything here.

**Batching is forced by buffering, not chosen.** The coverage runtime writes
per-step lines with plain stdio and flushes only when the buffer fills or the
process exits (`c/harness_cov.c`), so a caller cannot read step *k*'s bitmap
while the process is still alive without racing the buffer. The loop therefore
runs a batch of candidates, closes the process, reads the whole file, and only
then offers the batch to `OnlineCover` in arrival order. That is exactly
equivalent to a per-candidate online decision -- every candidate is executed
regardless of the keep/discard verdict, so the verdict cannot change what runs
-- and it costs one model init (~5 ms) per batch. Fixing it properly means an
fflush in the submodule's C, which is not this milestone's to touch.

**Coverage is measured, never inferred.** Every batch cross-checks the decoded
per-step bitmaps against the accumulated `--coverage-out` dump, which the same
process writes independently in the stock sailcov format. If a span appears in
a per-step bitmap but not in the accumulated set, the bitmap decoding is wrong
and the run aborts rather than reporting a number nobody measured (the CI plan in .github/workflows/ci.yml:
a silently-vacuous green is the failure mode this project keeps guarding
against).

Usage:
    python3 generator/coverage/close.py --smoke 'vectors/smoke/*.json.gz'
    python3 generator/coverage/close.py --instruction add --count 200
    python3 generator/coverage/close.py --list-instructions
"""

from __future__ import annotations

import argparse
import glob
import random
import re
import shutil
import sys
import tempfile
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator

# Import through the `generator.` package prefix, never bare -- `encodings` is
# a stdlib package name (see generate.py's note on the same import).
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from generator.core.harness import Harness, HarnessError  # noqa: E402
from generator.core.state import State  # noqa: E402
from generator.coverage import closure  # noqa: E402
from generator.coverage.closure import CoveredVector, Location, OnlineCover  # noqa: E402

#: The core whose coverage build is used when none is named.
DEFAULT_CORE = "p601"


def binary_path(core: str = DEFAULT_CORE) -> Path:
    return REPO / "powerpc-sail" / "build" / f"ppc_{core}_harness_cov"


def branches_path(core: str = DEFAULT_CORE) -> Path:
    # The submodule generates per-core, into build/gen-<core>/.
    return (REPO / "powerpc-sail" / "build" / f"gen-{core}"
            / "harness-cov" / "model.branches")


DEFAULT_BINARY = binary_path()
DEFAULT_BRANCHES = branches_path()
DEFAULT_UNCOVERED = REPO / "generator" / "coverage" / "UNCOVERED.md"
DEFAULT_BITMAPS = REPO / "generator" / "coverage" / "bitmaps"


# --- Candidates -------------------------------------------------------------


@dataclass
class Candidate:
    """One (state, opcode) pair to step, with the id it will be kept under.

    The state is a *factory*, not a State. generate.py's `build_state` fills
    the whole 64 KiB test window (deliberately -- a load from zeroed memory
    hides its dependency on the base register), so a materialized State carries
    65 536 dict entries. A batch of a thousand of those is ~10^8 entries and
    the loop simply stops: the first version of this file held the batch in
    memory and thrashed instead of running. Building each state immediately
    before its STEP and dropping it after keeps the batch cost flat.
    """

    vector_id: str
    make_state: "Callable[[], State]"
    opcode: int
    mnemonic: str = ""


def smoke_candidates(patterns: Iterable[str], seed: int) -> Iterator[Candidate]:
    """Replay an existing tier through the instrumented harness.

    Candidate *generation* belongs to generate.py; this loop only needs
    (state, opcode) pairs, and an already-emitted tier is a source of verified
    ones. Measuring what the shipped smoke tier actually covers is also the
    number the project most needs, since the tier definitions in spec/FORMAT.md defines that tier as the
    minimized closure set -- a claim nobody had checked against the model.

    The unlisted state is filled by replay.py's envelope randomizer, i.e. the
    same way spec/RUNNING.md says a conforming runner fills it, seeded so the
    measurement repeats exactly.
    """
    from generator import replay  # deferred: replay.py is not this loop's dependency
    from generator.core import emit
    from generator.core.state import parse_value

    files = []
    for pattern in patterns:
        hits = [Path(p) for p in glob.glob(pattern)]
        files.extend(h for h in (hits or [Path(pattern)]) if h.suffix in (".gz", ".json"))
    if not files:
        raise SystemExit(f"no vector files matched: {list(patterns)}")

    for path in sorted(files):
        doc = emit.read_file(path)
        mnemonic = path.name.split(".")[0]
        for index, vec in enumerate(doc["vectors"]):
            # crc32, not hash(): str.__hash__ is salted per process unless
            # PYTHONHASHSEED is set, so a tuple hash would silently reshuffle
            # the envelope randomization between runs -- and a coverage number
            # that moves when nothing changed is a number nobody can act on.
            # (replay.py seeds the same way and has the same exposure.)
            stamp = f"{seed}:{path.name}:{index}".encode()
            yield Candidate(
                vector_id=f"{path.name}#{index}:{vec['name']}",
                make_state=(lambda v=vec, s=stamp:
                            replay.build_replay_state(v, random.Random(zlib.crc32(s)))),
                opcode=parse_value(vec["opcode"]),
                mnemonic=mnemonic,
            )


def generated_candidates(
    wanted: list[str] | None, per_instruction: int, seed: int
) -> Iterator[Candidate]:
    """Fresh candidates from generate.py's own field models and value libraries.

    Imported, never reimplemented: generate.py owns what a legal candidate is
    (the encoding-model rule in generator/encodings/README.md -- never a uniform-random 32-bit word), and a second opinion
    living here would drift from it silently.
    """
    from generator import generate as gen
    from generator.encodings import table

    encodings = table.load()
    if wanted:
        missing = set(wanted) - set(encodings.mnemonics())
        if missing:
            raise SystemExit(f"unknown instruction(s): {sorted(missing)}")
    instructions = [i for i in encodings if not wanted or i.mnemonic in wanted]
    for inst in instructions:
        rng = random.Random(zlib.crc32(f"{seed}:{inst.mnemonic}".encode()))
        for index, (word, _fields) in enumerate(
            gen.candidate_opcodes(inst, rng, per_instruction)
        ):
            # A fresh Random per candidate, seeded from the id: the state is
            # built later (see Candidate), so it must not depend on how far a
            # shared generator has been advanced by then.
            stamp = zlib.crc32(f"{seed}:{inst.mnemonic}:{index}".encode())
            yield Candidate(
                vector_id=f"{inst.mnemonic}#{index:04d}:0x{word:08X}",
                make_state=lambda st=stamp: gen.build_state(random.Random(st), st),
                opcode=word,
                mnemonic=inst.mnemonic,
            )


# --- Running a batch through the coverage binary ----------------------------


@dataclass
class BatchResult:
    covered: list[tuple[Candidate, set[str]]] = field(default_factory=list)
    errors: Counter = field(default_factory=Counter)
    accumulated: dict[str, set[str]] = field(default_factory=dict)
    per_step_spans: dict[str, set[str]] = field(default_factory=dict)


def run_batch(
    candidates: list[Candidate],
    binary: Path,
    branches_path: Path,
    locations: dict[str, Location],
    kinds: tuple[str, ...],
    workdir: Path,
) -> BatchResult:
    """Step a batch and return each candidate's own branch set."""
    per_step = workdir / "cov.perstep"
    accumulated = workdir / "cov.acc"
    accumulated.unlink(missing_ok=True)  # --coverage-out appends; a stale file would lie

    result = BatchResult()
    executed: list[Candidate | None] = []
    args = [
        "--coverage-branches", str(branches_path),
        "--coverage-per-step", str(per_step),
        "--coverage-out", str(accumulated),
    ]
    with Harness(binary=binary, extra_args=args) as harness:
        for cand in candidates:
            try:
                harness.step(cand.make_state(), cand.opcode)
                executed.append(cand)
            except HarnessError as exc:
                # The step still ran and still consumed a per-step line, so the
                # index must advance; but a step the harness complained about
                # (checkstop, footprint overflow, sail throw -- HARNESS.md §5)
                # is a candidate generate.py would drop, and coverage credited
                # to an unusable vector would be coverage no suite can claim.
                executed.append(None)
                result.errors[str(exc).split(";")[0][:60]] += 1

    steps = closure.parse_per_step(per_step.read_text(encoding="utf-8"), kinds)
    if len(steps) != len(executed):
        raise SystemExit(
            f"coverage/harness disagree: {len(executed)} steps sent, "
            f"{len(steps)} per-step lines written. Refusing to guess the pairing."
        )
    for (index, branch_keys), cand in zip(steps, executed):
        if cand is not None:
            result.covered.append((cand, branch_keys))

    result.accumulated = closure.parse_accumulated(accumulated.read_text(encoding="utf-8"))
    spans: dict[str, set[str]] = {k: set() for k in closure.KINDS}
    for _index, branch_keys in steps:
        for key in branch_keys:
            loc = locations.get(key)
            if loc:
                spans[loc.kind].add(loc.span)
    result.per_step_spans = spans
    return result


def cross_check(batch: BatchResult) -> str:
    """Per-step bitmaps must be a subset of the same process's accumulated set.

    What this does and does not prove, precisely. Both outputs are written by
    `harness_cov.c` from the same `bm_set()` calls, so this is *not* a second
    opinion on the instrumentation -- if the model failed to instrument a
    branch, neither file would know. What differs is the writing: the per-step
    line is a raw bitmap this module decodes id-by-id, while the accumulated
    dump is written by the C walking its own bitmap and printing spans from its
    own id->span table. Agreement therefore proves the decoding is right --
    byte order, bit order within the byte, id space alignment -- which is
    exactly the part that was guessed before this milestone and the part that
    would silently corrupt every coverage number if it were wrong.

    Only a subset is expected, not equality: the accumulated set also holds
    whatever the model touched outside a STEP, i.e. initialization.
    """
    for kind in closure.KINDS:
        stray = batch.per_step_spans[kind] - batch.accumulated[kind]
        if stray:
            raise SystemExit(
                f"coverage decoding is wrong: {len(stray)} {kind} span(s) appear in a "
                f"per-step bitmap but not in the accumulated dump, e.g. "
                f"{sorted(stray)[0]}. Not reporting a coverage number from this."
            )
    return " ".join(
        f"{kind}:{len(batch.per_step_spans[kind])}/{len(batch.accumulated[kind])}"
        for kind in closure.KINDS
    )


# --- Attribution: turning uncovered ids into a reviewable work-list ---------

_LIB_MARKER = "/share/sail/lib/"
_CTOR = re.compile(r"^([A-Z][A-Za-z0-9_]*)\s*[(<]")
# Every file that can contribute instruction semantics, across all cores --
# this is used to CLASSIFY an uncovered location by which file it is in, so it
# is deliberately a union rather than one core's build list.
_INSTRUCTION_FILES = (
    "ppc_insts_int.sail", "ppc_insts_loadstore.sail", "ppc_insts_branch.sail",
    "ppc_insts_fp.sail", "ppc_insts_system.sail", "ppc_insts_cache.sail",
    "ppc_insts_begin.sail", "ppc_insts_end.sail",
    "p601_insts_power.sail",                       # 601 POWER holdovers
    "ppc32_insts.sail", "p603_insts.sail",         # post-601 additions
)


def _definition_index(file: str) -> list[tuple[int, str]]:
    """(line, label) for every top-level definition in a Sail file.

    A bare id is not reviewable; "the model never entered `execute LSWX`" is.
    Only F records carry a name, so B and T records get theirs by looking up
    the enclosing definition in the source the .branches file points at.

    Scattered clauses get the AST constructor appended -- `execute ADDI`,
    `encdec ADDI` -- because "the decoder never decoded this form" and "the
    execute clause never ran" are different work items with different fixes,
    and both are per-instruction. `encdec` clauses put the constructor on the
    following line, so the constructor is looked up across the line break.
    """
    path = Path(file)
    if not path.is_absolute():
        path = REPO / "powerpc-sail" / file
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    def constructor(start: int, text: str) -> str:
        m = _CTOR.match(text.strip())
        if m:
            return m.group(1)
        for follow in lines[start:start + 3]:
            m = _CTOR.match(follow.strip())
            if m:
                return m.group(1)
        return ""

    defs: list[tuple[int, str]] = []
    for lineno, line in enumerate(lines, start=1):
        if line.startswith("function clause execute"):
            _, _, rhs = line.partition("execute")
            name = constructor(lineno, rhs.lstrip(" ("))
            defs.append((lineno, f"execute {name or '?'}"))
        elif line.startswith("function clause "):
            # `function clause read_spr(0b0000000001 /* 1 XER */)`: the
            # argument is a bit pattern, and the comment beside it is the only
            # human-readable identification of *which* SPR this clause serves.
            # Carrying it through is the difference between "an SPR path is
            # uncovered" and "SPR 1 (XER) is never read".
            rest = line[len("function clause "):]
            name = rest.split("(")[0].strip()
            comment = re.search(r"/\*\s*(.*?)\s*\*/", rest)
            defs.append((lineno, f"{name} ({comment.group(1)})" if comment else name))
        elif line.startswith("function "):
            defs.append((lineno, line[len("function "):].split("(")[0].split()[0]))
        elif line.startswith("mapping clause "):
            head, _, rhs = line[len("mapping clause "):].partition("=")
            name = constructor(lineno, rhs)
            defs.append((lineno, f"{head.strip()} {name}".strip()))
        elif line.startswith("mapping "):
            defs.append((lineno, line[len("mapping "):].split(":")[0].split("=")[0].strip()))
    return defs


class Attributor:
    """Maps an uncovered location to a cause, or admits it does not know.

    the coverage-closure design step 5 wants a *reviewed* work-list, not a wall of ids: each
    entry ends up as a hand-crafted vector, a solver-derived one, or a
    documented reason it is unreachable. These rules pre-fill the third column
    with the reason wherever the cause is mechanical -- an instruction the tier
    has no vectors for, a translation path the core family cannot enter, code
    this binary never runs. Anything not mechanically attributable stays
    `UNREVIEWED`, which is the honest answer and keeps the list short enough to
    actually work through.
    """

    def __init__(self, tier_mnemonics: set[str]):
        self.tier = {m.lower() for m in tier_mnemonics}
        self._defs: dict[str, list[tuple[int, str]]] = {}

    def enclosing(self, loc: Location) -> str:
        if loc.name:
            return loc.name
        if loc.file not in self._defs:
            self._defs[loc.file] = _definition_index(loc.file)
        best = ""
        for lineno, label in self._defs[loc.file]:
            if lineno <= loc.l1:
                best = label
            else:
                break
        return best or "?"

    def _instruction_note(self, kind: str, mnemonic: str) -> str:
        if mnemonic not in self.tier:
            return (f"instruction `{mnemonic}` has no vectors in this tier "
                    f"({kind} clause never reached)")
        if kind == "encdec":
            return (f"`{mnemonic}` decodes in this tier, but not this form — "
                    "a field combination layer 1 did not emit (the encoding-model rule in generator/encodings/README.md)")
        return (f"path inside `{mnemonic}` not taken by this tier's operands — "
                "wants directed values (the boundary-value rationale in generator/values/README.md)")

    def note(self, loc: Location) -> str:
        where = self.enclosing(loc)
        file = loc.file
        base = file.split("/")[-1]

        # Sail synthesises bitfield accessors, `undefined_*` and mapping
        # plumbing with no source location at all: the .branches record carries
        # an empty file name. They are model-adjacent generated code, not a
        # decision in the 601's semantics, and no vector can target one
        # directly -- they are covered as a side effect of covering the code
        # that calls them.
        if not file:
            return (f"Sail-generated accessor/mapping (`{loc.name or '?'}`) — no source "
                    "location; reachable only as a side effect of covering its callers")
        if _LIB_MARKER in file:
            return f"Sail library (`{where}`) — helper code, not model semantics"
        if base in ("ppc_assembly.sail", "p601_assembly.sail",
                    "ppc32_assembly.sail", "p603_assembly.sail"):
            return (f"disassembly mapping (`{where}`) — the harness runs with tracing "
                    "off (HARNESS.md §4), so no vector can reach it")
        if base in ("ppc_mmu.sail", "p601_mmu.sail", "ppc32_mmu.sail"):
            return (f"translation path (`{where}`) — unreachable with MSR[IT]=DT=0, "
                    "which core vectors mandate (the translation-off rule for core vectors in spec/RUNNING.md); belongs to the `mmu/` "
                    "family (the mmu/ family design in spec/FORMAT.md)")
        if base == "ppc_debug.sail":
            return f"debug dump (`{where}`) — the harness never calls it"
        if base == "main.sail":
            return ("emulator `main`/ELF load — the harness supplies its own main "
                    "(HARNESS.md §10), so this is unreachable in this binary")
        if base == "ppc_harness.sail":
            return f"harness hook declaration (`{where}`)"
        if where == "run":
            return ("`run()` — the whole-program loop; the harness never calls it "
                    "(HARNESS.md §4), so it is unreachable in single-step mode")
        if where in ("step", "traceable"):
            return (f"`{where}` prologue path — asynchronous interrupt delivery or "
                    "tracing, both excluded from core vectors (the hidden- and timing-state rules in spec/FORMAT.md)")
        if base == "ppc_exceptions.sail":
            return f"exception delivery path (`{where}`) — no tier vector takes it yet"
        if base == "ppc_softfloat.sail":
            return (f"softfloat internal (`{where}`) — needs directed FP operands "
                    "(the boundary-value rationale in generator/values/README.md: coverage is blind to data corners)")
        if where.startswith("execute ") or where.startswith("encdec "):
            kind, _, ctor = where.partition(" ")
            return self._instruction_note(kind, ctor.lower())
        if base == "ppc_insts_fp.sail":
            return (f"FP helper (`{where}`) — needs directed operands, rounding modes "
                    "or enabled exceptions (the boundary-value rationale in generator/values/README.md)")
        if base in _INSTRUCTION_FILES:
            return (f"helper (`{where}` in `{base}`) — reached only from instructions "
                    "or operand values this tier does not exercise")
        if base in ("ppc_sprs.sail", "p601_sprs.sail", "ppc32_sprs.sail",
                    "ppc32_dabr.sail", "p603_sprs.sail", "p604_sprs.sail",
                    "p604e_sprs.sail", "p750_sprs.sail"):
            return (f"SPR path (`{where}`) — no tier vector reads or writes this SPR "
                    "(or not in the mode this clause needs)")
        if base == "ppc_mem.sail":
            return f"memory path (`{where}`) — width/alignment case the tier misses"
        if base in ("ppc32_regs.sail", "p601_regs.sail") or (
                base == "ppc_regs.sail"
                and where in ("set_dec", "get_dec", "rtc_tick")):
            return (f"timing path (`{where}`) — the RTC, time base and DEC are "
                    "frozen in the harness "
                    "(HARNESS.md §4) and excluded from core tiers (the hidden- and timing-state rules in spec/FORMAT.md)")
        if base.endswith("_core.sail") or base == "ppc32_core.sail":
            return (f"core hook (`{where}` in `{base}`) — exception vectoring, "
                    "breakpoints or core configuration the tier does not drive")
        return f"UNREVIEWED — `{where}` in `{base}`"


# --- The loop ---------------------------------------------------------------


def _display(path: Path) -> str:
    """Repo-relative when it can be, absolute otherwise (a --bitmaps elsewhere)."""
    try:
        return str(path.relative_to(REPO))
    except ValueError:
        return str(path)


def summarize_by_kind(keys: Iterable[str]) -> Counter:
    counts: Counter = Counter()
    for key in keys:
        counts[key[0]] += 1
    return counts


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = p.add_argument_group("candidate source (pick one)")
    src.add_argument("--smoke", action="append", metavar="GLOB",
                     help="replay an existing tier, e.g. 'vectors/smoke/*.json.gz'")
    src.add_argument("--instruction", action="append", metavar="MNEMONIC",
                     help="generate fresh candidates for this instruction (repeatable)")
    src.add_argument("--generate", action="store_true",
                     help="generate fresh candidates for every instruction")
    p.add_argument("--count", type=int, default=64,
                   help="candidates per instruction when generating (default 64)")
    p.add_argument("--batch", type=int, default=500,
                   help="candidates per harness process (default 500)")
    p.add_argument("--limit", type=int, default=0, help="stop after this many candidates")
    p.add_argument("--saturation", type=int, default=2000,
                   help="stop after this many consecutive candidates add nothing")
    p.add_argument("--kinds", default="FBT",
                   help="coverage id spaces to close over: F function entries, "
                        "B branches, T branch targets (default FBT)")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    p.add_argument("--branches", type=Path, default=DEFAULT_BRANCHES)
    p.add_argument("--bitmaps", type=Path, default=None,
                   help=f"where to store kept vectors' bitmaps (default {DEFAULT_BITMAPS}/<tag>.json)")
    p.add_argument("--uncovered", type=Path, default=DEFAULT_UNCOVERED)
    p.add_argument("--tag", default="smoke", help="name for this run's bitmap file")
    p.add_argument("--detail", choices=("group", "branch"), default="group",
                   help="UNCOVERED.md rows: one per cause (default) or one per branch id")
    p.add_argument("--no-report", action="store_true", help="do not write UNCOVERED.md")
    p.add_argument("--reminimize", type=Path, metavar="BITMAPS.json",
                   help="re-run set-cover over stored bitmaps and exit; no harness, "
                        "no candidates. This is what the coverage-closure design step 4 stores them for: "
                        "after a model bump, the suite is re-minimized against the new "
                        "branch table without regenerating a single vector")
    p.add_argument("--list-instructions", action="store_true")
    args = p.parse_args(argv)

    if args.reminimize:
        stored = closure.load_bitmaps(args.reminimize)
        minimized = closure.minimize(stored)
        covered = closure.total_branches([cv.branches for cv in minimized])
        print(f"{len(stored)} stored -> {len(minimized)} after re-minimization, "
              f"{len(covered)} locations covered")
        for cv in minimized:
            print(f"  {cv.vector_id}")
        return 0

    if args.list_instructions:
        from generator.encodings import table
        for inst in table.load():
            print(inst.mnemonic)
        return 0

    kinds = tuple(k for k in closure.KINDS if k in args.kinds.upper())
    if not kinds:
        p.error("--kinds must name at least one of F, B, T")
    for path in (args.binary, args.branches):
        if not path.exists():
            p.error(f"missing {path} — build it with: "
                    "make -C powerpc-sail harness-cov  (PATH=/opt/sail/bin:$PATH)")

    locations = closure.load_branches(args.branches)
    instrumented = {k: v for k, v in locations.items() if v.kind in kinds}
    print(f"model instruments {len(locations)} locations "
          f"({', '.join(f'{k}:{sum(1 for l in locations.values() if l.kind == k)}' for k in closure.KINDS)})"
          f"; closing over {len(instrumented)} of kinds {''.join(kinds)}")

    if args.smoke:
        candidates: Iterator[Candidate] = smoke_candidates(args.smoke, args.seed)
        source = f"tier replay {args.smoke}"
    elif args.instruction or args.generate:
        candidates = generated_candidates(args.instruction, args.count, args.seed)
        source = f"generated, {args.count}/instruction"
    else:
        p.error("pick a candidate source: --smoke, --instruction or --generate")

    cover = OnlineCover()
    errors: Counter = Counter()
    tier_mnemonics: set[str] = set()
    workdir = Path(tempfile.mkdtemp(prefix="ppc-cov-"))
    checked = ""
    try:
        batch: list[Candidate] = []
        exhausted = False
        while not exhausted:
            batch.clear()
            for cand in candidates:
                batch.append(cand)
                if len(batch) >= args.batch:
                    break
            else:
                exhausted = True
            if not batch:
                break
            result = run_batch(batch, args.binary, args.branches, locations, kinds, workdir)
            checked = cross_check(result)
            errors.update(result.errors)
            for cand, branch_keys in result.covered:
                tier_mnemonics.add(cand.mnemonic)
                cover.offer(CoveredVector(cand.vector_id, branch_keys))
            print(f"  {cover.considered:6d} candidates | {len(cover.kept):4d} kept | "
                  f"{len(cover.covered):5d} locations | cross-check {checked}")
            if cover.saturated(args.saturation):
                print(f"  saturated: no new coverage in {args.saturation} candidates")
                break
            if args.limit and cover.considered >= args.limit:
                print(f"  stopping at --limit {args.limit}")
                break
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    if not cover.considered:
        # Reporting closure over zero executed candidates would be the vacuous
        # green this loop exists to prevent (CI item 1).
        print("no candidates were executed", file=sys.stderr)
        return 2

    minimized = closure.minimize(cover.kept)
    covered = closure.total_branches([cv.branches for cv in minimized])
    assert covered == cover.covered, "minimization lost coverage"

    bitmaps = args.bitmaps or (DEFAULT_BITMAPS / f"{args.tag}.json")
    closure.save_bitmaps(bitmaps, minimized)

    by_kind_cov = summarize_by_kind(covered)
    by_kind_all = summarize_by_kind(instrumented)
    print()
    print(f"source            {source}")
    print(f"candidates run    {cover.considered}"
          + (f"  ({sum(errors.values())} harness-rejected)" if errors else ""))
    print(f"kept (online)     {len(cover.kept)}")
    print(f"kept (minimized)  {len(minimized)}")
    for kind in kinds:
        total = by_kind_all[kind]
        got = by_kind_cov[kind]
        print(f"  {kind}: {got}/{total} = {100.0 * got / total:.2f}%")
    print(f"total             {len(covered)}/{len(instrumented)} = "
          f"{100.0 * len(covered) / len(instrumented):.2f}%")
    print(f"bitmaps           {bitmaps}")
    for reason, count in errors.most_common(5):
        print(f"  harness error x{count}: {reason}")

    if not args.no_report:
        attributor = Attributor(tier_mnemonics)
        missing = set(instrumented) - covered
        notes = {key: attributor.note(instrumented[key]) for key in missing}
        buckets: dict[str, int] = defaultdict(int)
        for key in missing:
            buckets[instrumented[key].file.split("/")[-1]] += 1
        context = [
            f"- source: {source}, seed {args.seed}",
            f"- candidates executed: **{cover.considered}**; kept online: "
            f"**{len(cover.kept)}**; after re-minimization: **{len(minimized)}**",
            f"- per-kind: " + ", ".join(
                f"{k} {by_kind_cov[k]}/{by_kind_all[k]}" for k in kinds),
            f"- bitmaps for re-minimization: `{_display(bitmaps)}`",
            "",
            "Uncovered locations by source file:",
            "",
            "| File | Uncovered |",
            "|---|---|",
        ] + [f"| `{name}` | {count} |"
             for name, count in sorted(buckets.items(), key=lambda kv: -kv[1])]
        n = closure.write_uncovered_report(
            args.uncovered, set(instrumented), covered, notes, instrumented, context,
            grouped=args.detail == "group",
        )
        print(f"uncovered         {n} -> {args.uncovered}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
