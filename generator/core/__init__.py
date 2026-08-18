"""Generator core: the harness client, read-set derivation, and self-check.

These are the pieces that turn a candidate (state, opcode) pair into a vector
whose sparseness claim has been mechanically derived and verified, rather than
reasoned about. See docs/DECISIONS.md §2 D4 and the sparseness contract in spec/FORMAT.md.
"""
