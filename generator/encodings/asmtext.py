"""Renderer for the model's ``assembly`` mapping.

``model/ppc_assembly.sail`` defines each instruction's textual form as a
concatenation of string literals and applications of small helper mappings
(``reg_name``, ``hex_bits_16``, ``rc_dot``, ...).  :mod:`extract` compiles
those clauses into a JSON-serialisable template; this module evaluates a
template against a set of field values to produce the exact string the
model's own disassembler prints.

Producing the identical string matters: the `asm` field of a generated vector
should be the model's spelling, and matching it against the emulator's
``-v 0x1`` trace is the cross-validation that proves the field layout is
right (see :mod:`validate`).

Template shape (JSON)::

    [ {"lit": "lwz"},
      {"fn": "spc", "args": []},
      {"fn": "reg_name", "args": [{"field": "rD"}]},
      {"fn": "sep_c", "args": []},
      {"fn": "hex_bits_16", "args": [{"field": "d"}]},
      {"lit": "("},
      {"fn": "reg_name", "args": [{"field": "rA"}]},
      {"lit": ")"} ]

Helper tables are carried alongside as ``{name: {key: string}}`` with keys
canonicalised the way :func:`sailparse.canon_key` does.

Import contract: this package shares its name with the Python standard
library's ``encodings`` package, which cannot be shadowed.  Import it only
as ``generator.encodings`` (repository root on ``sys.path``); run entry
points as ``python3 -m generator.encodings.<module>``.  See README.md.
"""

from __future__ import annotations

import re

#: Zero-argument mappings from Sail's ``lib/mapping.sail``, forwards direction.
BUILTIN_UNIT = {
    "spc": " ",
    "opt_spc": "",
    "def_spc": " ",
}

_HEX_BITS_RE = re.compile(r"^hex_bits_(\d+)$")


class AsmRenderError(Exception):
    pass


def render(template: list[dict], helpers: dict[str, dict], values: dict[str, int]) -> str:
    """Render *template* with *values* (field name -> integer field value)."""
    out: list[str] = []
    for term in template:
        if "lit" in term:
            out.append(term["lit"])
            continue
        fn = term["fn"]
        args = [_arg_value(a, values, fn) for a in term.get("args", ())]
        out.append(_apply(fn, args, helpers))
    return "".join(out)


def _arg_value(arg: dict, values: dict[str, int], fn: str):
    if "bool" in arg:
        return bool(arg["bool"])
    name = arg["field"]
    try:
        return values[name]
    except KeyError:
        raise AsmRenderError(
            f"assembly term {fn}(...) needs field {name!r}, which was not supplied"
        ) from None


def _apply(fn: str, args: list, helpers: dict[str, dict]) -> str:
    if fn in BUILTIN_UNIT and not args:
        return BUILTIN_UNIT[fn]
    m = _HEX_BITS_RE.match(fn)
    if m:
        if len(args) != 1:
            raise AsmRenderError(f"{fn} takes one argument, got {len(args)}")
        # Sail's hex_bits forwards is hex_str(unsigned(bv)): "0x" + lowercase
        # hex, no leading zeros.
        return "0x%x" % (int(args[0]) & ((1 << int(m.group(1))) - 1))
    table = helpers.get(fn)
    if table is None:
        raise AsmRenderError(f"no helper mapping named {fn!r}")
    key = ",".join(_canon(a) for a in args) if args else ""
    try:
        return table[key]
    except KeyError:
        raise AsmRenderError(
            f"helper mapping {fn!r} has no entry for key {key!r}"
        ) from None


def _canon(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(int(value))


def mnemonic_of(template: list[dict], helpers: dict[str, dict], fields: dict[str, int]) -> str:
    """The mnemonic part (up to the first space) of a rendered template."""
    return render(template, helpers, fields).split(" ", 1)[0]
