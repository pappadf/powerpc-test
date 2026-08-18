"""Minimal, purpose-built parser for the subset of Sail that powerpc-sail's
``encdec`` and ``assembly`` mappings use.

This is deliberately *not* a general Sail parser.  It understands exactly four
shapes, all of which the model uses with complete regularity:

1. ``mapping clause encdec = CTOR(a, b, ...) <-> <bitpattern>``
   where ``<bitpattern>`` is an ``@``-separated sequence of literal bit
   patterns (``0b011111``) and typed field bindings (``rD : ridx``,
   ``simm : bits(16)``).

2. ``mapping clause assembly = CTOR(a, b, ...) <-> <string expr>``
   where ``<string expr>`` is a ``^``-separated sequence of string literals
   and applications of helper mappings (``reg_name(rD)``, ``hex_bits_16(d)``).

3. ``mapping NAME : T <-> string = { pat <-> "str", ... }``
   the helper mappings themselves (``reg_name``, ``rc_dot``, ``fma_mn``, ...).

4. ``function clause execute(CTOR(...)) = <body>``
   read only to detect two semantic properties that are not visible in the
   encoding: which ``rA`` fields carry the architecture's "rA or 0" rule, and
   which instructions are update forms.

Anything that does not match these shapes raises :class:`SailParseError`
rather than being silently skipped.  That is the point: when the submodule
pointer moves and the model grows a clause shape this parser does not know,
regeneration must *fail loudly* instead of quietly dropping an instruction.

Import contract: this package shares its name with the Python standard
library's ``encodings`` package, which cannot be shadowed.  Import it only
as ``generator.encodings`` (repository root on ``sys.path``); run entry
points as ``python3 -m generator.encodings.<module>``.  See README.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from typing import Iterator


class SailParseError(Exception):
    """Raised when Sail source does not match a shape this parser handles."""


# --------------------------------------------------------------------------
# Lexical helpers
# --------------------------------------------------------------------------

_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)


def strip_comments(src: str) -> str:
    """Remove Sail block comments, preserving line numbering.

    Newlines inside a comment are kept so that reported line numbers still
    refer to the original file.  Sail has no line comments.
    """

    def _blank(m: re.Match) -> str:
        return "\n" * m.group(0).count("\n")

    return _BLOCK_COMMENT.sub(_blank, src)


@dataclass(frozen=True)
class Clause:
    """One ``... = <lhs> <-> <rhs>`` clause, with source provenance."""

    lhs: str
    rhs: str
    file: str
    line: int

    @property
    def where(self) -> str:
        return f"{self.file}:{self.line}"


#: Sail keywords that can only start a new top-level definition.  Because the
#: model writes every top-level construct at column 0 and indents every
#: continuation line, "column 0 + one of these" is a reliable clause boundary.
_TOPLEVEL_RE = re.compile(
    r"^(function|mapping|union|val|end|type|enum|register|overload|scattered"
    r"|infix|default|struct|bitfield|let|\$)\b"
)


def _is_boundary(line: str) -> bool:
    return bool(_TOPLEVEL_RE.match(line))


def _clause_bodies(src: str, filename: str, keyword: str) -> Iterator[Clause]:
    """Yield the ``<lhs> <-> <rhs>`` bodies following each ``keyword`` in *src*.

    A clause runs from the ``=`` after the keyword to the first blank line or
    the start of the next top-level definition, whichever comes first.
    """
    lines = src.split("\n")
    i = 0
    pat = re.compile(r"^\s*" + re.escape(keyword) + r"\s*=(.*)$")
    while i < len(lines):
        m = pat.match(lines[i])
        if not m:
            i += 1
            continue
        start_line = i + 1
        chunk = [m.group(1)]
        i += 1
        while i < len(lines) and lines[i].strip() != "" and not _is_boundary(lines[i]):
            chunk.append(lines[i])
            i += 1
        body = " ".join(" ".join(chunk).split())
        if "<->" not in body:
            raise SailParseError(
                f"{filename}:{start_line}: '{keyword}' clause has no '<->': {body!r}"
            )
        lhs, _, rhs = body.partition("<->")
        yield Clause(lhs.strip(), rhs.strip(), filename, start_line)


def count_occurrences(src: str, keyword: str) -> int:
    """Count lines introducing *keyword*, for cross-checking the parse."""
    return len(re.findall(r"^\s*" + re.escape(keyword) + r"\s*=", src, re.M))


# --------------------------------------------------------------------------
# Constructor application:  ``CTOR(arg, arg, ...)``  /  ``CTOR()``  /  ``CTOR``
# --------------------------------------------------------------------------

_CTOR_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?:\((.*)\))?$")


def parse_ctor(text: str, where: str) -> tuple[str, list[str]]:
    """Parse ``CTOR(a, b)`` into ``("CTOR", ["a", "b"])``.

    ``CTOR`` alone and ``CTOR()`` both yield an empty argument list.  Sail
    allows a single un-parenthesised argument (``MFCR : ridx`` is applied as
    ``MFCR(rD)``), which is already covered by the parenthesised form.
    """
    m = _CTOR_RE.match(text.strip())
    if not m:
        raise SailParseError(f"{where}: cannot parse constructor application {text!r}")
    name, args = m.group(1), m.group(2)
    if args is None or args.strip() == "":
        return name, []
    return name, [a.strip() for a in _split_top_level(args, ",")]


def _split_top_level(text: str, sep: str) -> list[str]:
    """Split on *sep* outside parentheses and string literals."""
    out: list[str] = []
    depth = 0
    in_str = False
    cur: list[str] = []
    i = 0
    while i < len(text):
        c = text[i]
        if in_str:
            cur.append(c)
            if c == "\\":
                if i + 1 < len(text):
                    cur.append(text[i + 1])
                    i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            cur.append(c)
        elif c == "(":
            depth += 1
            cur.append(c)
        elif c == ")":
            depth -= 1
            cur.append(c)
        elif c == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


# --------------------------------------------------------------------------
# encdec bit patterns
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class PatternTerm:
    """One ``@``-separated term of an encdec bit pattern.

    Exactly one of *literal* / *name* is set.  ``sail_hi`` / ``sail_lo`` are
    filled in by :func:`place_terms`.
    """

    width: int
    literal: int | None = None
    name: str | None = None
    sail_type: str | None = None
    sail_hi: int = -1
    sail_lo: int = -1


#: Widths of the model's named index types (``model/ppc_regs.sail``).
INDEX_TYPE_WIDTHS = {
    "ridx": 5,    # GPR index
    "fridx": 5,   # FPR index
    "cridx": 3,   # CR field index
    "sridx": 4,   # segment register index
}

_BITS_RE = re.compile(r"^bits\(\s*(\d+)\s*\)$")
_BIN_RE = re.compile(r"^0b([01]+)$")
_BINDING_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+)$")


def parse_bitpattern(text: str, where: str) -> list[PatternTerm]:
    """Parse an ``@``-concatenated encdec pattern into placed terms."""
    terms: list[PatternTerm] = []
    for raw in _split_top_level(text, "@"):
        piece = raw.strip()
        if not piece:
            raise SailParseError(f"{where}: empty term in bit pattern {text!r}")
        m = _BIN_RE.match(piece)
        if m:
            terms.append(PatternTerm(width=len(m.group(1)), literal=int(m.group(1), 2)))
            continue
        m = _BINDING_RE.match(piece)
        if not m:
            raise SailParseError(f"{where}: unhandled bit-pattern term {piece!r}")
        name, typ = m.group(1), m.group(2).strip()
        if typ in INDEX_TYPE_WIDTHS:
            width = INDEX_TYPE_WIDTHS[typ]
        else:
            mb = _BITS_RE.match(typ)
            if not mb:
                raise SailParseError(f"{where}: unknown field type {typ!r} in {piece!r}")
            width = int(mb.group(1))
        terms.append(PatternTerm(width=width, name=name, sail_type=typ))
    return place_terms(terms, where)


def place_terms(terms: list[PatternTerm], where: str, total: int = 32) -> list[PatternTerm]:
    """Assign sail (little-endian, bit 31 = MSB) bit ranges to *terms*.

    The pattern is written most-significant term first, so the first term
    occupies the top bits.  The total width must be exactly *total*.
    """
    width = sum(t.width for t in terms)
    if width != total:
        raise SailParseError(
            f"{where}: bit pattern is {width} bits wide, expected {total}"
        )
    placed: list[PatternTerm] = []
    hi = total - 1
    for t in terms:
        lo = hi - t.width + 1
        placed.append(
            PatternTerm(
                width=t.width,
                literal=t.literal,
                name=t.name,
                sail_type=t.sail_type,
                sail_hi=hi,
                sail_lo=lo,
            )
        )
        hi = lo - 1
    return placed


# --------------------------------------------------------------------------
# assembly string expressions
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class AsmLit:
    text: str


@dataclass(frozen=True)
class AsmApply:
    fn: str
    args: tuple[str, ...]


AsmTerm = AsmLit | AsmApply

_STRLIT_RE = re.compile(r'^"((?:[^"\\]|\\.)*)"$')
_APPLY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)$", re.S)


def parse_asm_expr(text: str, where: str) -> list[AsmTerm]:
    """Parse a ``^``-concatenated assembly string expression."""
    terms: list[AsmTerm] = []
    for raw in _split_top_level(text, "^"):
        piece = raw.strip()
        if not piece:
            raise SailParseError(f"{where}: empty term in assembly expression {text!r}")
        m = _STRLIT_RE.match(piece)
        if m:
            terms.append(AsmLit(m.group(1).replace('\\"', '"').replace("\\\\", "\\")))
            continue
        m = _APPLY_RE.match(piece)
        if not m:
            raise SailParseError(f"{where}: unhandled assembly term {piece!r}")
        args_text = m.group(2).strip()
        args = () if args_text == "" else tuple(
            a.strip() for a in _split_top_level(args_text, ",")
        )
        terms.append(AsmApply(m.group(1), args))
    return terms


# --------------------------------------------------------------------------
# Standalone helper mappings:  mapping NAME : T <-> string = { p <-> "s", ... }
# --------------------------------------------------------------------------

@dataclass
class HelperMapping:
    """A table-shaped ``mapping`` used by the assembly clauses."""

    name: str
    #: key -> forward (value -> string) result.  Keys are canonicalised by
    #: :func:`canon_key`: integers become ``str(int)``, booleans ``"true"`` /
    #: ``"false"``, tuples are joined with ``","``.
    table: dict[str, str] = dc_field(default_factory=dict)
    #: for ``sep_c``-style unit mappings whose result is itself an expression
    expr: list[AsmTerm] | None = None


_MAPPING_HEAD_RE = re.compile(
    r"^mapping\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+?)\s*<->\s*string\s*=\s*\{",
    re.M,
)


def canon_key(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, tuple):
        return ",".join(canon_key(v) for v in value)
    return str(value)


def _parse_helper_pattern(text: str, where: str):
    """Parse the left side of a helper-mapping entry into a canonical key."""
    text = text.strip()
    if text.startswith("(") and text.endswith(")"):
        inner = text[1:-1].strip()
        if inner == "":
            return ()  # unit
        parts = [p.strip() for p in _split_top_level(inner, ",")]
        if len(parts) > 1:
            return tuple(_parse_helper_pattern(p, where) for p in parts)
        return _parse_helper_pattern(inner, where)
    if text == "true":
        return True
    if text == "false":
        return False
    m = _BIN_RE.match(text)
    if m:
        return int(m.group(1), 2)
    raise SailParseError(f"{where}: unhandled helper-mapping pattern {text!r}")


def parse_helper_mappings(src: str, filename: str) -> dict[str, HelperMapping]:
    """Find every table-shaped ``mapping ... <-> string`` in *src*."""
    out: dict[str, HelperMapping] = {}
    for m in _MAPPING_HEAD_RE.finditer(src):
        name = m.group(1)
        line = src.count("\n", 0, m.start()) + 1
        where = f"{filename}:{line}"
        body, _ = _brace_body(src, m.end() - 1, where)
        helper = HelperMapping(name=name)
        for entry in _split_top_level(body, ","):
            entry = entry.strip()
            if not entry:
                continue
            if "<->" not in entry:
                raise SailParseError(f"{where}: helper entry without '<->': {entry!r}")
            lhs, _, rhs = entry.partition("<->")
            key = _parse_helper_pattern(lhs, where)
            rhs = rhs.strip()
            sm = _STRLIT_RE.match(rhs)
            if sm:
                value = sm.group(1)
                if key == ():
                    helper.expr = [AsmLit(value)]
                else:
                    helper.table[canon_key(key)] = value
            else:
                # an expression, e.g. sep_c's opt_spc() ^ "," ^ opt_spc()
                if key != ():
                    raise SailParseError(
                        f"{where}: non-literal result for keyed entry {entry!r}"
                    )
                helper.expr = parse_asm_expr(rhs, where)
        out[name] = helper
    return out


def _brace_body(src: str, open_idx: int, where: str) -> tuple[str, int]:
    """Return the text between the brace at *open_idx* and its match."""
    if src[open_idx] != "{":
        raise SailParseError(f"{where}: expected '{{' at offset {open_idx}")
    depth = 0
    in_str = False
    i = open_idx
    while i < len(src):
        c = src[i]
        if in_str:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[open_idx + 1 : i], i
        i += 1
    raise SailParseError(f"{where}: unterminated brace body")


# --------------------------------------------------------------------------
# execute clauses (read only for semantic annotations)
# --------------------------------------------------------------------------

_EXECUTE_RE = re.compile(r"^\s*function clause execute\s*\(", re.M)


def execute_bodies(src: str, filename: str) -> dict[str, str]:
    """Map constructor name -> flattened text of its ``execute`` clause.

    Clauses with the same constructor (there are none today, but the shape
    permits it) are concatenated.
    """
    out: dict[str, str] = {}
    lines = src.split("\n")
    i = 0
    while i < len(lines):
        if not _EXECUTE_RE.match(lines[i] + "\n"):
            i += 1
            continue
        chunk = [lines[i]]
        i += 1
        # An execute clause body ends where the next top-level definition
        # begins.  Blank lines inside a body are allowed and kept, so that a
        # multi-paragraph body is captured whole: the annotations derived from
        # it (rA-or-zero, update form) must not be fooled by truncation.
        while i < len(lines) and not _is_boundary(lines[i]):
            chunk.append(lines[i])
            i += 1
        text = " ".join(" ".join(chunk).split())
        m = re.match(r"function clause execute\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)", text)
        if not m:
            raise SailParseError(f"{filename}: cannot name execute clause: {text!r}")
        out.setdefault(m.group(1), "")
        out[m.group(1)] += " " + text
    return out


# --------------------------------------------------------------------------
# SPR tables:  function clause read_spr(0b...) / write_spr(0b..., v)
# --------------------------------------------------------------------------

_SPR_CLAUSE_RE = re.compile(
    r"function clause (read_spr|write_spr)\s*\(\s*0b([01]{10})[^)]*\)\s*=\s*(.*)"
)


def parse_spr_clauses(src: str) -> tuple[set[int], set[int]]:
    """Return ``(readable, writable)`` architectural SPR numbers.

    The Sail pattern is the *architectural* number (already un-swizzled), so
    these are directly the numbers a vector generator wants.

    A clause whose body is the bare literal ``false`` (PVR's ``write_spr``) is
    an explicit "unimplemented encoding, no-op" and is *not* counted as
    writable: an ``mtspr`` naming it does nothing, which is model-choice
    territory rather than a normative write.
    """
    readable: set[int] = set()
    writable: set[int] = set()
    for m in _SPR_CLAUSE_RE.finditer(src):
        n = int(m.group(2), 2)
        if m.group(1) == "read_spr":
            readable.add(n)
        elif m.group(3).strip().split()[0:1] != ["false"]:
            writable.add(n)
    return readable, writable


# --------------------------------------------------------------------------
# Public clause iterators
# --------------------------------------------------------------------------

def encdec_clauses(src: str, filename: str) -> list[Clause]:
    return list(_clause_bodies(src, filename, "mapping clause encdec"))


def assembly_clauses(src: str, filename: str) -> list[Clause]:
    return list(_clause_bodies(src, filename, "mapping clause assembly"))
