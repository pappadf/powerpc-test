"""Client for the powerpc-sail single-step harness (wire protocol v1).

The harness is a C driver linked against the Sail-generated model; it reads a
line-oriented command stream and writes a line-oriented response stream. The
protocol is specified in docs/DECISIONS.md §4 and, as implemented, in
generator/HARNESS.md.

One process serves many steps -- that is the whole point (the batch-mode contract in generator/HARNESS.md):
process-per-vector is far too slow for coverage closure over millions of
candidate executions.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .state import State, format_value, mem_element, parse_value

#: The core the harness is built for by default. Vectors are only meaningful
#: against the core they were generated from, so anything that carries a core
#: through should pass it to harness_path() rather than take this.
DEFAULT_CORE = "p601"

_BUILD_DIR = Path(__file__).resolve().parents[2] / "powerpc-sail" / "build"


def harness_path(core: str = DEFAULT_CORE) -> Path:
    """Where the submodule leaves one core's single-step harness."""
    return _BUILD_DIR / f"ppc_{core}_harness"


DEFAULT_HARNESS = harness_path()

#: How to tell which core a harness was built for, by asking IT rather than
#: trusting its file name.
#:
#: The protocol has no "which core are you" command (generator/HARNESS.md
#: section 2), but it does not need one: `SET <elem>` fails with ERR for an
#: element the build does not have, and the implementation-specific tail of
#: the vocabulary differs between every pair of cores. So seven probes
#: fingerprint all five uniquely.
#:
#: This matters because the alternative -- believing a --harness path -- is
#: how you generate 601-shaped vectors from a 750 and label them p601: the
#: table would decode `lscbx`, the vocabulary would omit `tbu`, and nothing
#: would fail. Silently wrong, in a project whose product is a reference.
#:
#: (has, has-not) for each core. Every element named here is 32 bits and
#: settable, so a probe costs one RESET and one SET.
_CORE_FINGERPRINT: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "p601":  (("mq", "dabr", "hid1"), ("tbu", "dmiss", "sda", "l2cr")),
    "p603":  (("tbu", "dmiss", "hid1"), ("mq", "dabr", "sda", "l2cr")),
    "p604":  (("tbu", "dabr", "sda"), ("mq", "dmiss", "hid1", "l2cr")),
    "p604e": (("tbu", "dabr", "sda", "hid1"), ("mq", "dmiss", "l2cr")),
    "p750":  (("tbu", "dabr", "hid1", "l2cr"), ("mq", "dmiss", "sda")),
}

_PROBE_ELEMENTS = sorted({e for has, hasnt in _CORE_FINGERPRINT.values()
                          for e in has + hasnt})


def probe_core(binary: Path | str) -> str | None:
    """Which core this harness was built for, or None if nothing matches.

    None means the harness is not one this generator knows -- a newer core,
    or a build whose vocabulary has moved. The caller should refuse rather
    than guess, for the reason in _CORE_FINGERPRINT.
    """
    binary = Path(binary)
    cmds = "".join(f"RESET\nSET {e} 0x00000000\n" for e in _PROBE_ELEMENTS)
    proc = subprocess.run(
        [str(binary)], input=cmds + "QUIT\n",
        capture_output=True, text=True, timeout=60,
    )
    # One ERR line per rejected SET, naming the element it rejected.
    rejected = {
        part for line in proc.stdout.splitlines() if line.startswith("ERR")
        for part in line.split() if part in set(_PROBE_ELEMENTS)
    }
    present = set(_PROBE_ELEMENTS) - rejected
    for core, (has, hasnt) in _CORE_FINGERPRINT.items():
        if set(has) <= present and not (set(hasnt) & present):
            return core
    return None


@dataclass
class Access:
    """One memory access observed during a step."""

    kind: str  # "read" | "write" | "fetch"
    addr: int
    width: int

    def element(self) -> str:
        return mem_element(self.addr, self.width)


@dataclass
class StepResult:
    final: State
    writes: set[str] = field(default_factory=set)
    accesses: list[Access] = field(default_factory=list)
    exception: int | None = None
    halt: int | None = None
    errors: list[str] = field(default_factory=list)

    #: Accesses that are not the instruction's own data traffic.
    _NOT_DATA = ("fetch", "walk-read", "walk-write")

    def data_accesses(self) -> list[Access]:
        """The instruction's own data accesses.

        Excludes the instruction fetch (decision D1: the opcode is placed at
        CIA and the real fetch runs, so the fetch is genuine but is not part of
        a core vector's footprint) and page-table-walk traffic, which belongs
        to the MMU rather than the instruction.
        """
        return [a for a in self.accesses if a.kind not in self._NOT_DATA]

    def walk_accesses(self) -> list[Access]:
        """Page-table-walk traffic. Empty with translation off."""
        return [a for a in self.accesses
                if a.kind in ("walk-read", "walk-write")]

    def mem_writes(self) -> list[Access]:
        return [a for a in self.accesses if a.kind == "write"]


class HarnessError(RuntimeError):
    pass


class FootprintOverflow(HarnessError):
    """The harness could not record the step's full memory footprint.

    Raised for `ERR memory-tracking-overflow`, which in practice means the
    instruction accessed an address far outside the test memory window --
    a candidate the generator would discard anyway (the test-memory-window rules in spec/FORMAT.md). It is a
    separate class because the step's *state* is still valid: only the
    footprint is truncated, so a caller may treat it as a rejection rather
    than a failure. Never treat it as a clean step: an unreported access is
    exactly the kind of silence that produces a wrong read-set.
    """


class Harness:
    """A live single-step harness process.

    Use as a context manager; the process persists across steps so that a
    coverage-closure run pays process startup once.
    """

    def __init__(self, binary: Path | str = DEFAULT_HARNESS, extra_args: list[str] | None = None):
        self.binary = Path(binary)
        if not self.binary.exists():
            raise HarnessError(
                f"harness binary not found: {self.binary}\n"
                "Build it with:  make -C powerpc-sail harness  "
                "(needs Sail on PATH: export PATH=/opt/sail/bin:$PATH)"
            )
        self._proc = subprocess.Popen(
            [str(self.binary), *(extra_args or [])],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.steps = 0

    def __enter__(self) -> "Harness":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        if self._proc.poll() is None:
            try:
                self._send("QUIT")
                self._proc.stdin.close()
                self._proc.wait(timeout=10)
            except Exception:
                self._proc.kill()

    # --- protocol ----------------------------------------------------------

    def _send(self, line: str) -> None:
        if self._proc.poll() is not None:
            raise HarnessError(f"harness exited (status {self._proc.returncode})")
        self._proc.stdin.write(line + "\n")
        self._proc.stdin.flush()

    def _read_response(self) -> StepResult:
        result = StepResult(final=State())
        while True:
            line = self._proc.stdout.readline()
            if not line:
                stderr = self._proc.stderr.read()
                raise HarnessError(f"harness closed output unexpectedly. stderr:\n{stderr}")
            line = line.strip()
            if not line:
                continue
            tag, _, rest = line.partition(" ")
            if tag == "DONE":
                return result
            elif tag == "S":
                name, _, value = rest.partition(" ")
                result.final.regs[name] = parse_value(value)
            elif tag == "M":
                addr_s, _, data = rest.partition(" ")
                result.final.write_bytes(parse_value(addr_s), bytes.fromhex(data))
            elif tag == "FW":
                result.writes.add(rest.strip())
            elif tag in ("FMR", "FMW", "FF", "FTR", "FTW"):
                addr_s, _, width_s = rest.partition(" ")
                # FTR/FTW are page-table-walk traffic, reported separately from
                # the instruction's own accesses (harness M0.9). They are the
                # MMU's reads and R/C-bit writes, not the instruction's, so a
                # core vector's footprint must not absorb them -- and the mmu/
                # family needs to see them as distinct.
                kind = {"FMR": "read", "FMW": "write", "FF": "fetch",
                        "FTR": "walk-read", "FTW": "walk-write"}[tag]
                result.accesses.append(Access(kind, parse_value(addr_s), int(width_s)))
            elif tag == "EXC":
                result.exception = None if rest.strip() == "none" else parse_value(rest)
            elif tag == "HALT":
                result.halt = parse_value(rest)
            elif tag == "ERR":
                result.errors.append(rest)
            else:
                raise HarnessError(f"unrecognized harness response line: {line!r}")

    # --- public API --------------------------------------------------------

    def step(self, initial: State, opcode: int, cia: int | None = None) -> StepResult:
        """Run one instruction from a fully-specified initial state.

        Always resets first, so a step depends on nothing but its arguments --
        which is what makes generation reproducible and probing sound.
        """
        self._send("RESET")
        for name, value in sorted(initial.regs.items()):
            # Never send `SET nia`. The harness's `SET cia` also sets NIA
            # (HARNESS.md §7.1 -- forced, because step() begins with
            # CIA = NIA), and `OPCODE` places the instruction at NIA. Since
            # element names are sent in sorted order, a later `SET nia` would
            # silently move execution somewhere else entirely -- to address 0
            # for any caller that zero-fills unlisted state. NIA is an output,
            # not an input.
            if name == "nia":
                continue
            self._send(f"SET {name} {format_value(name, value)}")
        for addr, data in _coalesce(initial.mem):
            self._send(f"MEM 0x{addr:08X} {data.hex().upper()}")
        if cia is not None:
            self._send(f"SET cia 0x{cia:08X}")
        # Decision D1: the opcode goes into memory at CIA and the unmodified
        # step() fetches it, so the fetch, the cur_instr latch, and decode are
        # all the model's real ones.
        self._send(f"OPCODE 0x{opcode:08X}")
        self._send("STEP")
        self.steps += 1
        result = self._read_response()

        # `M` lines report only bytes that *changed*, so a store writing the
        # value already present leaves no trace and `final` would read back as
        # zero. Backfill every written range from the initial memory so that
        # `final` is the true post-step content -- otherwise a vector records
        # an expected byte of 00 for a store that actually wrote 0xA0, and
        # fails every runner that does not happen to start from zeros.
        for acc in result.mem_writes():
            for off in range(acc.width):
                addr = acc.addr + off
                if addr not in result.final.mem:
                    result.final.mem[addr] = initial.mem.get(addr, 0)
        if result.errors:
            joined = "; ".join(result.errors)
            if any("memory-tracking-overflow" in e for e in result.errors):
                raise FootprintOverflow(joined)
            raise HarnessError("harness reported errors: " + joined)
        return result


    # --- fast path: a fixed base state, perturbed per step ------------------
    #
    # NOT YET USED BY THE GENERATOR, deliberately. Re-sending a filled 64 KiB
    # window on every step costs ~13x the rest of the work (measured: 121
    # steps/sec with the fill, 1548 without), and harness state persists across
    # STEP, so sending it once is the obvious win. The catch is restoring what
    # each step disturbs: a paired A/B test over 144 (opcode, perturbation)
    # combinations found zero mismatches, but a full `analyze` run still drifts
    # -- after several hundred probes a store reports its bytes as the base
    # content, meaning a restore did not take effect. Until that is understood,
    # probing stays on the slower path that resets every step, because a
    # generator that is fast and subtly wrong is worth less than one that is
    # slow and right. See TODO.md for what to investigate.

    def set_base(self, initial: State) -> None:
        """Install `initial` as the base state for later `step_from_base`.

        The expensive part of a step is not the model, it is the command
        stream: a filled 64 KiB test window is a 131,072-character `MEM` line,
        and re-sending it every step costs ~13x the whole rest of the work
        (measured: 121 steps/sec with the fill, 1548 without). Harness state
        persists across `STEP` unless `RESET` is issued, so the window only has
        to be sent once.
        """
        self._send("RESET")
        for name, value in sorted(initial.regs.items()):
            if name == "nia":
                continue
            self._send(f"SET {name} {format_value(name, value)}")
        for addr, data in _coalesce(initial.mem):
            self._send(f"MEM 0x{addr:08X} {data.hex().upper()}")
        self._base = initial
        # Cumulative since set_base, not per-step. Replacing them per step made
        # restoration order-dependent: a location dirtied by step N and not
        # touched by step N+1 stopped being tracked and kept its stale value
        # for the rest of the run. Accumulating costs a few extra SET lines --
        # the sets stay tiny -- and removes the whole class of ordering bug.
        self._soiled_regs: set[str] = set()
        self._soiled_mem: dict[int, int] = {}

    def ensure_base(self, initial: State) -> None:
        """Install `initial` as the base only if it is not already installed.

        Lets each entry point be self-sufficient -- `derive_write_set` and
        `self_fuzz` are called directly by tests as well as through
        `analyze` -- without paying to reinstall the window when the caller
        already did it.
        """
        if getattr(self, "_base", None) is not initial:
            self.set_base(initial)

    def step_from_base(self, overrides: dict[str, int], opcode: int) -> StepResult:
        """Step the base state with `overrides` applied, without resending it.

        Equivalent to `step(base | overrides, opcode)`, and asserted to be so
        by `test_integration`. Correctness rests on restoring exactly what the
        previous call disturbed -- the overrides it applied, plus whatever the
        instruction itself wrote -- which the harness reports, so the restore
        is a handful of lines rather than another 128 KB.
        """
        if getattr(self, "_base", None) is None:
            raise HarnessError("step_from_base() before set_base()")
        base = self._base

        # Put back everything the previous step disturbed.
        for name in sorted(self._soiled_regs):
            self._send(f"SET {name} {format_value(name, base.regs.get(name, 0))}")
        for addr, width in sorted(self._soiled_mem.items()):
            data = base.read_bytes(addr, width)
            self._send(f"MEM 0x{addr:08X} {data.hex().upper()}")

        for name, value in sorted(overrides.items()):
            if name == "nia":
                continue
            self._send(f"SET {name} {format_value(name, value)}")

        # `SET cia` also sets NIA, and the instruction moves NIA, so cia must
        # be re-asserted every step even when nothing overrode it.
        self._send(f"SET cia 0x{base.regs.get('cia', 0):08X}")
        self._send(f"OPCODE 0x{opcode:08X}")
        self._send("STEP")
        self.steps += 1
        result = self._read_response()

        # Same backfill as `step()`: `M` lines report only bytes that changed,
        # so a store writing the value already present leaves `final` reading
        # back as zero. Without this the delta path disagrees with the reset
        # path on exactly those bytes.
        for acc in result.mem_writes():
            for off in range(acc.width):
                addr = acc.addr + off
                if addr not in result.final.mem:
                    result.final.mem[addr] = base.mem.get(addr, 0)

        self._soiled_regs |= set(overrides) | set(result.writes) | {"cia"}
        for acc in result.mem_writes():
            self._soiled_mem[acc.addr] = max(self._soiled_mem.get(acc.addr, 0),
                                             acc.width)

        if result.errors:
            joined = "; ".join(result.errors)
            if any("memory-tracking-overflow" in e for e in result.errors):
                raise FootprintOverflow(joined)
            raise HarnessError("harness reported errors: " + joined)
        return result


def _coalesce(mem: dict[int, int]) -> list[tuple[int, bytes]]:
    """Group a byte map into contiguous (address, bytes) runs."""
    if not mem:
        return []
    runs: list[tuple[int, bytes]] = []
    addrs = sorted(mem)
    start = prev = addrs[0]
    buf = bytearray([mem[start]])
    for a in addrs[1:]:
        if a == prev + 1:
            buf.append(mem[a])
        else:
            runs.append((start, bytes(buf)))
            start, buf = a, bytearray([mem[a]])
        prev = a
    runs.append((start, bytes(buf)))
    return runs
