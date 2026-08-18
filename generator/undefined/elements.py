"""The canonical flat element-name vocabulary (docs/DECISIONS.md §3.2).

The undefined-outputs map emits these names and nothing else: they are what the
vector format's ``reads``/``writes``/``undefined`` lists contain, what the
harness's ``SET``/``FW`` lines use, and what the reference runner parses.  A
name this module rejects is a name no runner can act on, so every entry the map
produces is validated against it.

::

    gpr0 … gpr31          fpr0 … fpr31          cr0 … cr7
    xer.so  xer.ov  xer.ca  xer.cmpb  xer.bc
    fpscr.<field>         (field names from DECISIONS §3.3)
    cia  nia  lr  ctr  msr  srr0  srr1  dar  dsisr
    sprg0 … sprg3         dec  rtcu  rtcl       sdr1  ear
    sr0 … sr15            batu0 … batu3         batl0 … batl3
    mq  hid0  hid1  iabr  dabr  pir             reservation
    mem:0xADDR+N          (N = width in bytes, decimal)
"""

import re
from typing import Optional, Tuple

#: FPSCR field names, and their sail bit positions, from DECISIONS §3.3.
#: ``fpcc`` is deliberately absent — it is ``fprf[3:0]`` and must never be
#: listed separately.  Bits 9, 10 and 2 are reserved on the 601 (VXSOFT and
#: VXSQRT unimplemented, manual bit 29 reserved) and have no names at all.
FPSCR_FIELDS = {
    "fx": (31, 31), "fex": (30, 30), "vx": (29, 29), "ox": (28, 28),
    "ux": (27, 27), "zx": (26, 26), "xx": (25, 25), "vxsnan": (24, 24),
    "vxisi": (23, 23), "vxidi": (22, 22), "vxzdz": (21, 21), "vximz": (20, 20),
    "vxvc": (19, 19), "fr": (18, 18), "fi": (17, 17), "fprf": (16, 12),
    "vxcvi": (8, 8), "ve": (7, 7), "oe": (6, 6), "ue": (5, 5), "ze": (4, 4),
    "xe": (3, 3), "rn": (1, 0),
}

#: XER field names and sail bit positions (DECISIONS §3.4).
XER_FIELDS = {
    "so": (31, 31), "ov": (30, 30), "ca": (29, 29),
    "cmpb": (15, 8), "bc": (6, 0),
}

#: Scalar registers named by a bare word.
SCALARS = frozenset((
    "cia", "nia", "lr", "ctr", "msr", "srr0", "srr1", "dar", "dsisr",
    "dec", "rtcu", "rtcl", "sdr1", "ear",
    "mq", "hid0", "hid1", "iabr", "dabr", "pir", "reservation",
))

_INDEXED = (
    ("gpr", 32), ("fpr", 32), ("cr", 8), ("sprg", 4),
    ("sr", 16), ("batu", 4), ("batl", 4),
)

_MEM_RE = re.compile(r"^mem:0x([0-9A-F]{8})\+([1-9][0-9]*)$")
_INDEXED_RE = re.compile(r"^(gpr|fpr|cr|sprg|sr|batu|batl)([0-9]{1,2})$")


def is_element(name: str) -> bool:
    """Is ``name`` a valid flat element name?"""
    return parse_element(name) is not None


def parse_element(name: str) -> Optional[Tuple[str, object]]:
    """``(kind, detail)`` for a valid name, else ``None``.

    ``kind`` is one of ``scalar``, ``indexed``, ``xer``, ``fpscr``, ``mem``.
    """
    if not isinstance(name, str) or not name:
        return None
    if name in SCALARS:
        return ("scalar", name)
    m = _INDEXED_RE.match(name)
    if m:
        prefix, digits = m.group(1), m.group(2)
        if digits != str(int(digits)):          # reject "gpr07"
            return None
        limit = dict(_INDEXED)[prefix]
        idx = int(digits)
        return ("indexed", (prefix, idx)) if idx < limit else None
    if name.startswith("xer."):
        field = name[4:]
        return ("xer", field) if field in XER_FIELDS else None
    if name.startswith("fpscr."):
        field = name[6:]
        return ("fpscr", field) if field in FPSCR_FIELDS else None
    m = _MEM_RE.match(name)
    if m:
        return ("mem", (int(m.group(1), 16), int(m.group(2))))
    return None


def mem_element(addr: int, width: int) -> str:
    """Format a memory element name: ``mem:0xAAAAAAAA+N`` (N decimal)."""
    if not 0 <= addr <= 0xFFFFFFFF:
        raise ValueError("address out of 32-bit range: 0x%X" % addr)
    if width < 1:
        raise ValueError("memory element width must be positive")
    return "mem:0x%08X+%d" % (addr, width)


def validate(name: str) -> str:
    """Return ``name`` if valid, else raise ``ValueError`` — used by the map."""
    if not is_element(name):
        raise ValueError("not a canonical flat element name (DECISIONS §3.2): %r" % name)
    return name


def field_mask(name: str) -> int:
    """Bit mask of a named XER/FPSCR field within its 32-bit register."""
    kind = parse_element(name)
    if kind is None:
        raise ValueError("unknown element %r" % name)
    if kind[0] == "xer":
        hi, lo = XER_FIELDS[str(kind[1])]
    elif kind[0] == "fpscr":
        hi, lo = FPSCR_FIELDS[str(kind[1])]
    else:
        raise ValueError("%r is not a bitfield element" % name)
    return ((1 << (hi - lo + 1)) - 1) << lo
