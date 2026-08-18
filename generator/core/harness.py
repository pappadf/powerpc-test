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

DEFAULT_HARNESS = (
    Path(__file__).resolve().parents[2] / "powerpc-sail" / "build" / "ppc_p601_harness"
)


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
