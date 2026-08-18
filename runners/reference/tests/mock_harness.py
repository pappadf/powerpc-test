#!/usr/bin/env python3
"""mock_harness.py — a stand-in for powerpc-sail/build/ppc_p601_harness.

It speaks the wire protocol of DECISIONS.md §4 without emulating anything, so
that src/step_sail.c can be tested before (and independently of) the real
harness existing.  It also asserts the runner's side of the contract:

  * every element of DECISIONS.md §3.2 must arrive via SET, in order,
  * the four opcode bytes must already be in memory at cia when OPCODE
    arrives (decision D1: the runner places them itself),
  * nia must equal cia on input (the model's step() does CIA = NIA).

PPC_MOCK_MODE picks what the fake step does:
  identity  leave the state exactly as it arrived (the default)
  advance   set nia = cia + 4
  poke      advance, and also scribble one byte at 0x00100800
"""

import os
import sys


def main():
    mode = os.environ.get("PPC_MOCK_MODE", "identity")
    elems = []          # flat names, in the order the runner SET them
    values = {}
    mem = {}
    pre_mem = {}

    def die(msg):
        sys.stderr.write("mock_harness: %s\n" % msg)
        sys.exit(1)

    for line in sys.stdin:
        line = line.rstrip("\n")
        if not line:
            continue
        parts = line.split(" ")
        cmd = parts[0]

        if cmd == "RESET":
            elems = []
            values = {}
            mem = {}
        elif cmd == "SET":
            if len(parts) != 3:
                die("malformed SET: %r" % line)
            name, hexval = parts[1], parts[2]
            if not hexval.startswith("0x"):
                die("SET %s value lacks 0x prefix: %s" % (name, hexval))
            if name in values:
                die("element %s set twice" % name)
            elems.append(name)
            values[name] = int(hexval, 16)
        elif cmd == "MEM":
            if len(parts) != 3:
                die("malformed MEM: %r" % line)
            addr = int(parts[1], 16)
            data = bytes.fromhex(parts[2])
            for i, b in enumerate(data):
                mem[(addr + i) & 0xFFFFFFFF] = b
        elif cmd == "OPCODE":
            op = int(parts[1], 16)
            cia = values.get("cia")
            if cia is None:
                die("OPCODE before cia was set")
            want = [(op >> 24) & 0xFF, (op >> 16) & 0xFF,
                    (op >> 8) & 0xFF, op & 0xFF]
            got = [mem.get((cia + i) & 0xFFFFFFFF, 0) for i in range(4)]
            if got != want:
                die("runner did not place the opcode at cia (D1): "
                    "at 0x%08X expected %s, found %s" % (cia, want, got))
        elif cmd == "STEP":
            if len(elems) != 149:
                die("expected all 149 elements, got %d" % len(elems))
            if values.get("nia") != values.get("cia"):
                die("nia (0x%08X) must equal cia (0x%08X) on input"
                    % (values.get("nia", 0), values.get("cia", 0)))
            pre_mem = dict(mem)

            if mode in ("advance", "poke"):
                values["nia"] = (values["cia"] + 4) & 0xFFFFFFFF
            if mode == "poke":
                mem[0x00100800] = 0x5A

            width = {}
            for name in elems:
                if name.startswith("fpr"):
                    width[name] = 16
                elif name.startswith("cr") or name in ("xer.so", "xer.ov",
                                                       "xer.ca",
                                                       "reservation"):
                    width[name] = 1
                elif name in ("xer.cmpb", "xer.bc") or \
                        name.startswith("fpscr."):
                    width[name] = 2
                else:
                    width[name] = 8
            for name in elems:
                sys.stdout.write("S %s 0x%0*X\n"
                                 % (name, width[name], values[name]))
            for addr in sorted(set(mem) | set(pre_mem)):
                if mem.get(addr, 0) != pre_mem.get(addr, 0):
                    sys.stdout.write("M 0x%08X %02X\n"
                                     % (addr, mem.get(addr, 0)))
            sys.stdout.write("EXC none\n")
            sys.stdout.write("DONE\n")
            sys.stdout.flush()
        elif cmd == "QUIT":
            return 0
        else:
            die("unknown command %r" % line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
