"""Per-instruction map of architecture-undefined outputs (M3.4).

Feeds the vector format's ``undefined`` list — the three output categories in spec/RUNNING.md's third output
category, the one a runner must neither check nor assume unchanged.

Public API::

    from undefined import undefined_outputs, explain, undefined_bit_masks

    undefined_outputs("divw.", {"ra_value": 0x80000000, "rb_value": 0xFFFFFFFF,
                                "rd": 5, "rc": 1})
    # -> ['mq', 'gpr5', 'cr0']

See ``entries.py`` for the map itself and ``REVIEW.md`` for every judgement a
human still needs to confirm.
"""

from .entries import (                      # noqa: F401
    DEFINED_BY_601,
    ENTRIES,
    Applied,
    MissingContext,
    UndefinedEntry,
    entries_for,
    explain,
    mnemonics,
    summary,
    undefined_bit_masks,
    undefined_outputs,
)
from .elements import (                     # noqa: F401
    FPSCR_FIELDS,
    XER_FIELDS,
    is_element,
    mem_element,
    parse_element,
    validate,
)

__all__ = [
    "undefined_outputs", "explain", "undefined_bit_masks", "entries_for",
    "mnemonics", "summary", "ENTRIES", "DEFINED_BY_601", "UndefinedEntry",
    "Applied", "MissingContext", "is_element", "parse_element", "mem_element",
    "validate", "FPSCR_FIELDS", "XER_FIELDS",
]
