"""Coverage closure: greedy set-cover over the model's own branch coverage.

The coverage-closure design makes model branch coverage the closure metric, and this is the
mechanism that resolves the project's central tension. Billions of random
vectors neither guarantee corner cases nor run quickly; one vector per distinct
control-flow decision in the model -- every guard in every execute clause, both
arms -- is the tractable meaning of "all state transitions", and greedy
set-cover makes the kept suite near-minimal. The smoke tier *is* the minimized
closure set.

Two passes, deliberately:

* `OnlineCover` is the cheap streaming filter used during generation -- keep a
  candidate only if it covers a branch nothing kept so far covers. It is greedy
  in arrival order, so it over-keeps.
* `minimize()` re-runs set-cover over the kept set afterwards, which is why
  every kept vector's bitmap is stored alongside it: when the model changes,
  the suite can be re-minimized without regenerating anything.

Branches still uncovered at saturation are not a failure, they are the
work-list (`UNCOVERED.md`): each becomes a hand-crafted or solver-derived
vector, or is documented unreachable.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# --- The three real coverage artifacts --------------------------------------
#
# Everything below was written against captured output of
# `powerpc-sail/build/ppc_p601_harness_cov`, not against a guess; see
# generator/coverage/README.md for the captured samples and the measurement
# that fixed the one thing HARNESS.md leaves unspecified (bit order inside a
# byte). There are exactly three artifacts, and only one of them can drive
# set-cover:
#
#   model.branches   the id -> source-span table, written once at model
#                    generation time by `sail -c --c-coverage`.
#   --coverage-per-step  one line per STEP: `<step> F:<hex> B:<hex> T:<hex>`.
#                    THIS is the set-cover input: it answers "what did *this*
#                    vector cover?", which is the whole basis of the coverage-closure design.
#   --coverage-out   the accumulated set for the whole process, in the stock
#                    libsail_coverage format (spans, no ids). Useful only as a
#                    cross-check: a global set cannot attribute coverage to a
#                    vector, so a closure loop built on it would be vacuous.

# `F <id>, "name", "file", l1, c1, l2, c2`
# `B <id>, "file", l1, c1, l2, c2`
# `T <branch-id>, <target-id>, "file", l1, c1, l2, c2`
#
# The T record's *second* number is the one that indexes the bitmap: Sail
# allocates branch-target ids globally, not per branch (HARNESS.md §6), which
# is what lets all three id spaces be flat bitmaps.
_BRANCHES_F = re.compile(
    r'^F\s+(\d+),\s*"([^"]*)",\s*"([^"]*)",\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)\s*$'
)
_BRANCHES_B = re.compile(
    r'^B\s+(\d+),\s*"([^"]*)",\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)\s*$'
)
_BRANCHES_T = re.compile(
    r'^T\s+(\d+),\s*(\d+),\s*"([^"]*)",\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)\s*$'
)

# One accumulated-dump line: kind then the span, no id. The writer in
# `c/harness_cov.c` always emits all four numbers; the trailing pair is
# optional here only so that a hand-written or older-sailcov file with a
# two-number span still reads, which costs nothing.
_ACC_LINE = re.compile(
    r'^([BFT])\s+"([^"]*)",\s*(\d+),\s*(\d+)(?:,\s*(\d+),\s*(\d+))?\s*$'
)

KINDS = ("F", "B", "T")


@dataclass(frozen=True)
class Location:
    """One instrumentable location: a function entry, branch, or branch target."""

    kind: str          # "F" | "B" | "T"
    id: int            # index into that kind's bitmap
    file: str
    l1: int
    c1: int
    l2: int
    c2: int
    name: str = ""     # function name; F records only
    branch_id: int = -1  # owning branch; T records only

    @property
    def key(self) -> str:
        """The canonical branch identifier used everywhere in this module.

        Ids, not spans: the per-step bitmaps are indexed by id, and spans are
        not even unique per kind -- two branch targets of the same `if` can
        share a span. Keying on spans would silently merge distinct coverage
        obligations and inflate the percentage, which is the one number this
        whole loop exists to state honestly.
        """
        return f"{self.kind}{self.id}"

    @property
    def span(self) -> str:
        return f"{self.file}:{self.l1}:{self.c1}:{self.l2}:{self.c2}"


def parse_branches(text: str) -> dict[str, Location]:
    """Parse a `sail --c-coverage` .branches file into {key: Location}."""
    out: dict[str, Location] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = _BRANCHES_F.match(line)
        if m:
            loc = Location("F", int(m.group(1)), m.group(3), *map(int, m.groups()[3:]),
                           name=m.group(2))
            out[loc.key] = loc
            continue
        m = _BRANCHES_B.match(line)
        if m:
            loc = Location("B", int(m.group(1)), m.group(2), *map(int, m.groups()[2:]))
            out[loc.key] = loc
            continue
        m = _BRANCHES_T.match(line)
        if m:
            loc = Location("T", int(m.group(2)), m.group(3), *map(int, m.groups()[3:]),
                           branch_id=int(m.group(1)))
            out[loc.key] = loc
    return out


def load_branches(path: Path) -> dict[str, Location]:
    return parse_branches(Path(path).read_text(encoding="utf-8", errors="replace"))


def decode_bitmap(kind: str, hex_text: str) -> set[str]:
    """Decode one per-step bitmap into a set of branch keys.

    Bit order, measured rather than assumed. `harness_cov.c` sets bit *i* with
    `map[i >> 3] |= 1 << (i & 7)` and prints the bytes in ascending index order
    with `%02X`, so:

        byte index   = id // 8,   ascending, two hex digits each
        bit in byte  = id % 8,    counted from the LEAST significant bit

    HARNESS.md §6 says only "most significant nibble of each byte first", which
    pins the printing of a byte but not the bit order inside it; the two
    readings differ for every id whose low three bits are not 0 or 7. The
    reading above is the one confirmed against the accumulated dump: decoding
    LSB-first, every id maps to a span the same run reported as covered;
    decoding MSB-first, most of them do not (see README.md §"Bit order").
    """
    if kind not in KINDS:
        raise ValueError(f"unknown coverage kind {kind!r}")
    keys: set[str] = set()
    for index, byte in enumerate(bytes.fromhex(hex_text)):
        for bit in range(8):
            if byte >> bit & 1:
                keys.add(f"{kind}{index * 8 + bit}")
    return keys


_PER_STEP = re.compile(r"^(\d+)\s+F:([0-9A-Fa-f]+)\s+B:([0-9A-Fa-f]+)\s+T:([0-9A-Fa-f]+)\s*$")


def parse_per_step(text: str, kinds: tuple[str, ...] = KINDS) -> list[tuple[int, set[str]]]:
    """Parse a `--coverage-per-step` file into [(step_index, {branch keys})].

    Step indices are the harness's own counter, which restarts at 0 for every
    process and counts every STEP -- including one that answered with an `ERR`.
    A caller pairing candidates with lines must therefore count steps sent, not
    steps that succeeded.
    """
    out: list[tuple[int, set[str]]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = _PER_STEP.match(line)
        if not m:
            raise ValueError(f"unparseable per-step coverage line: {line[:60]!r}...")
        got: set[str] = set()
        for kind, group in zip(KINDS, (2, 3, 4)):
            if kind in kinds:
                got |= decode_bitmap(kind, m.group(group))
        out.append((int(m.group(1)), got))
    return out


# --- The accumulated dump (cross-check only) --------------------------------


def parse_accumulated(text: str) -> dict[str, set[str]]:
    """Parse a `--coverage-out` dump into {kind: {span}}.

    Kind-keyed because the dump carries no ids and a B span and a T span can
    be identical -- collapsing them loses the distinction that branch-target
    coverage exists to make (the coverage-closure design's "both arms").
    """
    out: dict[str, set[str]] = {k: set() for k in KINDS}
    for line in text.splitlines():
        m = _ACC_LINE.match(line.strip())
        if m:
            out[m.group(1)].add(":".join(g for g in m.groups()[1:] if g is not None))
    return out


def parse_coverage(text: str) -> set[str]:
    """Every source span the accumulated dump reports, kind collapsed.

    Kept because it is the shape a sailcov consumer expects, and it is all the
    accumulated dump can honestly offer. It is NOT the closure metric: it
    cannot say which vector reached a span, and it merges B with T. Use
    `parse_per_step` for set-cover and `parse_accumulated` when the kinds
    matter.
    """
    spans = parse_accumulated(text)
    return spans["F"] | spans["B"] | spans["T"]


def read_coverage_file(path: Path) -> set[str]:
    return parse_coverage(Path(path).read_text(encoding="utf-8", errors="replace"))


# --- Closure ----------------------------------------------------------------


@dataclass
class CoveredVector:
    """A candidate vector plus the branch set its execution covered."""

    vector_id: str
    branches: set[str]
    payload: dict | None = None


@dataclass
class OnlineCover:
    """Streaming greedy filter: keep only vectors that add new coverage."""

    covered: set[str] = field(default_factory=set)
    kept: list[CoveredVector] = field(default_factory=list)
    considered: int = 0
    discarded: int = 0
    last_keep_at: int = 0

    def offer(self, cv: CoveredVector) -> bool:
        """Return True if the vector was kept (it covered something new)."""
        self.considered += 1
        new = cv.branches - self.covered
        if not new:
            self.discarded += 1
            return False
        self.covered |= new
        self.kept.append(cv)
        self.last_keep_at = self.considered
        return True

    def saturated(self, window: int = 2000) -> bool:
        """Heuristic stop: no new coverage in the last `window` candidates.

        A counter alone would stop early on a long tail, which is exactly where
        the interesting branches hide; requiring a dry streak is the cheap
        version of the loop-until-dry discipline.
        """
        return self.considered - self.last_keep_at >= window


def minimize(kept: list[CoveredVector]) -> list[CoveredVector]:
    """Greedy set-cover re-minimization of an already-kept set.

    Repeatedly take the vector covering the most still-uncovered branches.
    Greedy set-cover is within a ln(n) factor of optimal and exact minimization
    is NP-hard, which is a trade nobody should reopen for a test suite.

    Ties break on vector_id so the result is deterministic -- a suite that
    reshuffles between runs would make the model-bump diff unreadable.
    """
    remaining = {cv.vector_id: cv for cv in kept}
    uncovered: set[str] = set()
    for cv in kept:
        uncovered |= cv.branches

    chosen: list[CoveredVector] = []
    while uncovered and remaining:
        best = max(
            remaining.values(),
            key=lambda cv: (len(cv.branches & uncovered), cv.vector_id),
        )
        gain = best.branches & uncovered
        if not gain:
            break
        chosen.append(best)
        uncovered -= gain
        del remaining[best.vector_id]
    chosen.sort(key=lambda cv: cv.vector_id)
    return chosen


def total_branches(all_coverage: list[set[str]]) -> set[str]:
    out: set[str] = set()
    for s in all_coverage:
        out |= s
    return out


# --- Bitmap persistence -----------------------------------------------------


def save_bitmaps(path: Path, kept: list[CoveredVector]) -> None:
    """Store each kept vector's coverage alongside the suite.

    the coverage-closure design step 4: this is what lets the suite be re-minimized when the
    model changes, instead of regenerated from scratch.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # Numeric order within a kind (F, B, T), so a model bump's diff shows the
    # branches that moved rather than a lexicographic reshuffle.
    data = {cv.vector_id: sorted(cv.branches, key=sort_key) for cv in kept}
    path.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", encoding="utf-8")


def load_bitmaps(path: Path) -> list[CoveredVector]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [CoveredVector(vid, set(branches)) for vid, branches in sorted(data.items())]


# --- The uncovered work-list ------------------------------------------------


_KEY_RE = re.compile(r"^([FBT])(\d+)$")


def sort_key(branch: str) -> tuple:
    """Order branch keys by (kind, numeric id), not lexicographically.

    Plain string order puts B1000 before B2, which makes a 3000-row work-list
    unreadable and makes two runs' reports needlessly hard to diff.
    """
    m = _KEY_RE.match(branch)
    if not m:
        return (1, len(KINDS), branch, 0)
    # Kinds in the order the harness prints them (F, B, T), not alphabetical,
    # so a report reads in the same order as the per-step line it came from.
    return (0, KINDS.index(m.group(1)), "", int(m.group(2)))


def compress_ids(branches: Iterable[str], max_ranges: int = 12) -> str:
    """Render a set of branch keys as `B12-B18, T340` runs.

    A group of 300 ids is unreadable spelled out and unusable spelled out in
    git. Runs are exact; only the *display* is capped, and the row still
    carries the true count, so nothing is hidden by the cap.
    """
    ordered = sorted(branches, key=sort_key)
    runs: list[tuple[str, int, int]] = []
    for key in ordered:
        m = _KEY_RE.match(key)
        if not m:
            runs.append((key, 0, 0))
            continue
        kind, num = m.group(1), int(m.group(2))
        if runs and runs[-1][0] == kind and runs[-1][2] == num - 1:
            runs[-1] = (kind, runs[-1][1], num)
        else:
            runs.append((kind, num, num))
    parts = [
        (f"{k}{a}" if a == b else f"{k}{a}-{k}{b}") if k not in ("",) and (a or b) else k
        for k, a, b in runs
    ]
    if len(parts) > max_ranges:
        return ", ".join(parts[:max_ranges]) + f", … (+{len(parts) - max_ranges} more)"
    return ", ".join(parts)


def write_uncovered_report(
    path: Path,
    reachable: set[str],
    covered: set[str],
    notes: dict[str, str] | None = None,
    locations: dict[str, "Location"] | None = None,
    context: list[str] | None = None,
    grouped: bool = False,
) -> int:
    """Write coverage/UNCOVERED.md: the reviewed work-list (the coverage-closure design step 5).

    Every entry is either given a hand-crafted or solver-derived vector, or
    documented as unreachable/out-of-scope. Publishing it is the point -- an
    unpublished coverage gap is indistinguishable from one nobody found.

    `locations` maps branch keys to their source spans (from the model's
    `.branches` file) and adds a Location column: a bare id is not reviewable
    by a human, and this report exists to be reviewed. `context` is extra
    markdown inserted before the table -- the caller's per-run summary, which
    belongs in the published file rather than only in a terminal.

    `grouped` collapses the table to one row per (note, source file). Three
    thousand single-id rows is 400 kB of markdown that renders as a wall and
    diffs as noise, and the work is not per-id anyway: "instruction `lswx` has
    no vectors in this tier" is one work item covering a dozen ids. Every id
    still appears, in the run-compressed Branches column, and the counts still
    add up to the total.
    """
    notes = notes or {}
    locations = locations or {}
    missing = sorted(reachable - covered, key=sort_key)
    pct = 100.0 * len(covered) / len(reachable) if reachable else 0.0
    lines = [
        "# Uncovered model branches",
        "",
        "Generated by `generator/coverage/close.py`. Do not edit by hand:",
        "add an entry to the notes table in the generator instead, so the",
        "explanation survives regeneration.",
        "",
        f"- branches reachable in this build: **{len(reachable)}**",
        f"- covered by the kept suite: **{len(covered)}** ({pct:.2f}%)",
        f"- still uncovered: **{len(missing)}**",
        "",
    ]
    if context:
        lines += context + [""]
    lines += [
        "Each entry below must end up in one of three states: a hand-crafted",
        "vector, a solver-derived vector (the fuzzing-and-symbolic plan in TODO.md), or a documented reason",
        "it is unreachable or out of scope.",
        "",
    ]
    if grouped:
        groups: dict[tuple[str, str], list[str]] = {}
        for branch in missing:
            loc = locations.get(branch)
            key = (notes.get(branch, "UNREVIEWED"), loc.file if loc else "")
            groups.setdefault(key, []).append(branch)
        lines += ["| Count | Status | Source | Branches |", "|---:|---|---|---|"]
        for (note, file), branches in sorted(
            groups.items(), key=lambda kv: (-len(kv[1]), kv[0])
        ):
            where = f"`{file.split('/')[-1]}`" if file else "_(generated)_"
            lines.append(
                f"| {len(branches)} | {note} | {where} | {compress_ids(branches)} |"
            )
    elif locations:
        lines += ["| Branch | Location | Status |", "|---|---|---|"]
        for branch in missing:
            loc = locations.get(branch)
            where = f"`{loc.file}:{loc.l1}`" if loc else "_(unknown)_"
            lines.append(f"| `{branch}` | {where} | {notes.get(branch, 'UNREVIEWED')} |")
    else:
        lines += ["| Branch | Status |", "|---|---|"]
        for branch in missing:
            lines.append(f"| `{branch}` | {notes.get(branch, 'UNREVIEWED')} |")
    if not missing:
        lines.append("| _(none)_ | closure complete |")
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return len(missing)
