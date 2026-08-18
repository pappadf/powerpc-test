"""Per-instruction encoding models for the PowerPC 601, derived from
powerpc-sail's own decoder.

.. warning::

   **Import this ONLY as ``generator.encodings``, never as bare ``encodings``.**

   The package name collides with CPython's standard-library ``encodings``
   package, which the interpreter imports during startup — so ``encodings`` is
   already in ``sys.modules`` before any user code runs and *cannot* be
   shadowed.  Putting ``generator/`` on ``sys.path`` and writing
   ``import encodings`` therefore silently gets the standard library, and the
   failure surfaces later as a confusing ``AttributeError``.

   Correct::

       # with the repository root on sys.path (e.g. cwd = repo root)
       from generator import encodings
       from generator.encodings import table

   Wrong, and it will not fail loudly::

       sys.path.insert(0, "generator")
       import encodings          # -> the standard library's codec registry

   The path is fixed by the repository layout in README.md, which is why the name stays.  Every entry
   point here is run as ``python3 -m generator.encodings.<module>`` from the
   repository root, and ``tests/test_import_contract.py`` pins this behaviour
   so it is caught rather than rediscovered.

This package is layer 1 of the vector-generation pipeline (the encoding-model rule).  Its
one governing rule:

    **Never sample uniform-random 32-bit words.**  Every candidate opcode is
    built from a specific instruction's field model.

It owns the *opcode word* and nothing else.  Register contents, memory
contents and FP operands are ``generator/values/``'s territory; the generator
core cross-products the two.  Nothing here executes anything or knows what
machine state an instruction reads or writes.

Quick start
-----------
::

    from generator import encodings

    encodings.instructions()               # every modelled mnemonic
    encodings.fields("lwzu")               # its operand fields, in bit order

    for c in encodings.candidates("add", seed=1, n=100):
        c.opcode                           # int, the 32-bit word
        c.asm                              # 'add. r5,r3,r4' - the model's own
                                           # spelling, byte-identical to its
                                           # -v 0x1 disassembly
        c.tags                             # routing tags, see below

    # deliberate invalid forms, for the model-choice/ tier only
    from generator.encodings import MODEL_CHOICE
    list(encodings.candidates("cmp", seed=1, tiers=(MODEL_CHOICE,)))

Tags that matter to the pipeline
--------------------------------
``tier:normative``      architecturally defined; safe for ``smoke/``/``full/``
``tier:model-choice``   an invalid form — the invalid-form divergence in spec/FORMAT.md says these must never
                        be treated as normative
``timing``              names RTC/DEC (the hidden- and timing-state rules in spec/FORMAT.md)
``ra0``                 an rA-or-0 operand is r0, the literal-zero corner
``decodes:illegal``     this model says the word does not decode at all

Regenerating
------------
The table in ``tables/encodings.json`` is entirely derived::

    python3 -m generator.encodings.extract          # rebuild from the submodule
    python3 -m generator.encodings.extract --check  # CI: is it stale?
    python3 -m generator.encodings.validate         # check against the emulator
    python3 -m generator.encodings.report           # coverage

See ``README.md`` for how the extraction works and what its limits are.
"""

if __package__ in (None, "", "encodings"):  # pragma: no cover - see the warning
    raise ImportError(
        "generator.encodings must be imported through its parent package "
        "(from generator import encodings), with the repository root on "
        "sys.path. Importing it as bare 'encodings' collides with the Python "
        "standard library's encodings package."
    )

from .generate import (
    MODEL_CHOICE,
    NORMATIVE,
    Candidate,
    candidates,
    fields,
    instructions,
)
from .table import (
    EncodingTable,
    Field,
    Instruction,
    load,
    spr_field,
    spr_number,
)

__all__ = [
    "Candidate",
    "EncodingTable",
    "Field",
    "Instruction",
    "MODEL_CHOICE",
    "NORMATIVE",
    "candidates",
    "fields",
    "instructions",
    "load",
    "spr_field",
    "spr_number",
]
