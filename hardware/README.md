# hardware/

Bare-metal runner for real PowerPC 601 hardware (NuBus/PCI Power Mac or 601
eval board) — the only path from "conformance to the model" to "conformance to
silicon". Results flow backward into `powerpc-sail` as the hardware validation
its README requests.

**Status: deliberately last — milestone M5 (see /TODO.md). The concept below
is settled; all implementation is open.**

Design sketch:

- A bare-metal **supervisor-mode** harness on the target (vectors need free
  rein over MSR, SPRs, FPSCR), booted from floppy/network/whatever the machine
  allows, receiving vector batches **over serial** and streaming results back
  to a host tool.
- Hardware randomization envelope: a documented subset of `spec/RUNNING.md`'s
  envelope (privileged side effects, un-pinnable state; skip
  `"timing": true` vectors).
- Memory discipline (the test-memory-window rules in spec/FORMAT.md): harness code/stack/buffers live *outside*
  the test memory window; exception handlers installed in the low-RAM vector
  page; each vector's instruction bytes placed at `CIA` inside the window;
  only `MSR[EP]=0` exception vectors run; TLB invalidated before every
  `mmu/`-family vector.
- Boundedly-undefined outcomes observed on silicon are *data*, not failures —
  collected and reported to refine the model's choices.
