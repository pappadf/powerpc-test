#!/usr/bin/env python3
"""Replay vector files through the model and check them (CI items 1 and 2).

This is a **development and CI aid, not the reference runner.** The reference
runner is `runners/reference/` in portable C, and it is the executable
definition of the spec (the reference-runner contract in runners/reference/README.md). This exists because it is independent of
that runner: generated here, checked there, and checked again here means a
format misunderstanding has to occur twice, in two languages, to escape.

What it implements is spec/RUNNING.md's replay procedure:

1. every element not listed in `initial` is set to a randomized value from the
   envelope, or to the mandated default for an excluded element,
2. the opcode is placed at `cia` by the runner, not by the vector,
3. one instruction executes,
4. listed `final` values must match; `undefined` values must not be checked;
   everything else must still hold the value it was given -- which is what
   turns randomization into a free write-set check.

Usage:
    python3 generator/replay.py vectors/smoke/*.json.gz --replays 8 --seed 1
"""

from __future__ import annotations

import argparse
import binascii
import glob
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generator.core import emit  # noqa: E402
from generator.core.harness import Harness  # noqa: E402
from generator.core.state import (  # noqa: E402
    ELEMENTS, MEM_ELEMENT_RE, State, derive_fpscr_summary, is_randomizable,
    parse_value, width_of,
)

_GROUPS = {"gpr", "fpr", "cr", "sprg", "sr", "batu", "batl"}
_DOTTED = {"xer", "fpscr"}


def flatten(state_json: dict) -> tuple[dict[str, int], list[tuple[int, bytes]]]:
    """Nested vector JSON -> flat element values plus memory ranges."""
    regs: dict[str, int] = {}
    mem: list[tuple[int, bytes]] = []
    for key, value in state_json.items():
        if key == "mem":
            for entry in value:
                mem.append((parse_value(entry["addr"]), bytes.fromhex(entry["bytes"])))
        elif key in _GROUPS:
            for idx, v in value.items():
                regs[f"{key}{int(idx)}"] = parse_value(v)
        elif key in _DOTTED:
            for fld, v in value.items():
                regs[f"{key}.{fld}"] = parse_value(v)
        elif key in ("reservation",):
            regs[key] = 1 if (value is True or value == {"valid": True}
                              or (isinstance(value, dict) and value.get("valid"))) else 0
        else:
            regs[key] = parse_value(value)
    return regs, mem


def build_replay_state(vec: dict, rng: random.Random) -> State:
    """The runner's step 2: listed values, randomized envelope, mandated defaults."""
    listed, mem = flatten(vec["initial"])
    s = State()
    for name in ELEMENTS:
        if name in listed:
            continue
        # Excluded elements take their mandated default of zero
        # (spec/RUNNING.md §3.3); everything else is fair game.
        s.regs[name] = rng.getrandbits(width_of(name)) if is_randomizable(name) else 0
    s.regs.update(listed)
    # Recompute the derived FPSCR summaries *after* the listed values are
    # applied, so they agree with whatever the randomizer chose for the bits
    # they summarize (spec/RUNNING.md).
    derive_fpscr_summary(s.regs)
    for addr, data in mem:
        s.write_bytes(addr, data)
    return s


def check(vec: dict, before: State, result) -> str | None:
    """Compare per the three output categories. Returns the first mismatch."""
    expected, exp_mem = flatten(vec["final"])
    undefined = set(vec.get("undefined") or [])

    # (a) listed in final -> must equal.
    for name in sorted(expected):
        if name in undefined:
            continue
        got = result.final.regs.get(name, 0)
        if got != expected[name]:
            return (f"{name}: expected 0x{expected[name]:X}, got 0x{got:X}")
    for addr, data in exp_mem:
        got = result.final.read_bytes(addr, len(data))
        if got != data:
            return (f"mem:0x{addr:08X}+{len(data)}: expected {data.hex().upper()}, "
                    f"got {got.hex().upper()}")

    # (c) neither listed nor undefined -> must be unchanged. This is where a
    # randomized replay earns its keep: an emulator that writes a register it
    # should not have fails here almost surely.
    for name in sorted(ELEMENTS):
        if name in expected or name in undefined or name == "cia":
            continue
        got = result.final.regs.get(name, 0)
        if got != before.regs.get(name, 0):
            return (f"{name}: must be unchanged, was 0x{before.regs.get(name, 0):X}, "
                    f"now 0x{got:X}")
    return None


def replay_file(path: Path, harness: Harness, replays: int, seed: int, verbose=False):
    doc = emit.read_file(path)
    if not doc.get("provenance", {}).get("normative", True):
        return 0, 0, 0, len(doc["vectors"])  # model-choice: informative only
    passed = failed = 0
    for vi, vec in enumerate(doc["vectors"]):
        opcode = parse_value(vec["opcode"])
        for r in range(replays):
            # crc32, not hash(): Python salts str.__hash__ per process, so a
            # tuple hash gives a different stream on every run and the seed
            # stops meaning anything. spec/RUNNING.md §3 requires a randomizing
            # runner to reproduce an identical run from its logged seed, and a
            # failure nobody can reproduce is barely a failure report at all.
            key = f"{seed}:{path.name}:{vi}:{r}".encode()
            rng = random.Random(binascii.crc32(key))
            before = build_replay_state(vec, rng)
            result = harness.step(before, opcode)
            why = check(vec, before, result)
            if why:
                failed += 1
                print(f"FAIL {path.name} [{vec['name']}] replay {r}: {why}")
                break
        else:
            passed += 1
            if verbose:
                print(f"ok   {path.name} [{vec['name']}]")
    return passed, failed, 0, 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("paths", nargs="+")
    p.add_argument("--replays", type=int, default=4)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--harness", type=Path, default=None)
    p.add_argument("--verbose", "-v", action="store_true")
    args = p.parse_args(argv)

    files = []
    for pat in args.paths:
        hits = [Path(x) for x in glob.glob(pat)] or ([Path(pat)] if Path(pat).exists() else [])
        files.extend(f for f in hits if f.suffix in (".gz", ".json"))
    if not files:
        # Reporting success on zero vectors would be a lie (CI item 1).
        print("no vector files matched", file=sys.stderr)
        return 2

    print(f"replaying {len(files)} file(s), {args.replays} randomized replays each, "
          f"seed={args.seed}")
    total_p = total_f = total_skip = 0
    kwargs = {"binary": args.harness} if args.harness else {}
    with Harness(**kwargs) as h:
        for f in sorted(files):
            pa, fa, _, sk = replay_file(f, h, args.replays, args.seed, args.verbose)
            total_p += pa
            total_f += fa
            total_skip += sk
    print(f"\n{total_p} passed, {total_f} failed"
          + (f", {total_skip} informative (model-choice)" if total_skip else ""))
    return 1 if total_f else 0


if __name__ == "__main__":
    raise SystemExit(main())
