"""Boundary-value libraries for the powerpc-test generator (the boundary-value rationale).

Branch coverage of the model is blind to data corners: a carry-out computed by
bit arithmetic never branches, so a suite can reach 100% branch coverage
without a single vector exercising carry across bit 31.  These libraries are
the directed layer that closes that gap — hand-chosen corners, each with a
recorded rationale naming the bug class it catches, meant to be cross-producted
into the encoding-derived candidates of layer 1.

Modules
-------
``integers``   integer corners, carry/overflow pairs, shift amounts, MQ corners
``addresses``  window-relative address corners (never absolute — the test-memory-window rules in spec/FORMAT.md)
``fp``         Berkeley TestFloat operand generation + directed FP hard cases
``bins``       functional coverage bins with a fill-tracking registry

Everything here is pure Python 3 with no third-party dependencies (D5).
"""

__all__ = ["integers", "addresses", "fp", "bins", "testfloat_tables"]
