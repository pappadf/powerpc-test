/* envelope.h — building the pre-execution state, including randomization.
 *
 * The randomization envelope is normative (RUNNING.md §2, the randomization envelope in spec/RUNNING.md).  A
 * conforming runner MAY set any architected state *not* listed in `initial`
 * to any value within the envelope, freshly per replay.  Sparse vectors are
 * universally quantified claims (the sparseness contract in spec/FORMAT.md): randomizing is what turns a
 * vector into a test of the emulator's read-set and write-set, not just its
 * arithmetic.
 *
 * Freely randomizable (PPC_CLASS_RANDOM in the element table): unlisted GPRs,
 * FPRs, CR fields, LR, CTR, MQ, SPRG0-3, SRR0/SRR1, DAR, DSISR, unlisted XER
 * fields, unlisted FPSCR fields, and unlisted memory outside any page the
 * vector touches.
 *
 * Excluded (PPC_CLASS_HELD): MSR, CIA, NIA, SDR1, SRs, BATs, HID0/HID1,
 * IABR, DABR, DEC/RTCU/RTCL, PIR, EAR, and the reservation.  These are held
 * at the vector's value, or at zero — the safe default: translation off, no
 * valid BAT, big-endian (HID0[LM]=0), no reservation.
 */
#ifndef PPCTEST_ENVELOPE_H
#define PPCTEST_ENVELOPE_H

#include <stdint.h>

#include "state.h"
#include "vector.h"

/* mem_fill == PPC_MEM_FILL_ALL randomizes every eligible window byte, which
 * is the full envelope of RUNNING.md §3.4.  A smaller number scatters that
 * many random bytes per 4 KiB window page instead: still conforming
 * (randomizing is MAY, and a subset of a permitted set is permitted), and far
 * cheaper to ship to an out-of-process emulator.  Every unwritten byte is
 * still subject to the untouched rule, so stray writes are caught either
 * way; what a scatter weakens slightly is the detection of stray *reads*. */
#define PPC_MEM_FILL_ALL 0xFFFFFFFFu

typedef struct {
    ppc_window window;      /* from provenance, or the DECISIONS.md §5 default */
    ppc_family family;      /* which envelope applies (RUNNING.md §3)          */
    int        randomize;   /* 0 disables register and memory randomization    */
    unsigned   mem_fill;    /* see above; 0 disables memory randomization      */
} ppc_env_cfg;

/* Build the complete pre-execution state for one replay:
 *   1. zero everything,
 *   2. randomize every PPC_CLASS_RANDOM element the vector does not pin,
 *   3. apply `initial`,
 *   4. default `nia` to `cia` when the vector does not pin it,
 *   5. apply `initial.mem`,
 *   6. scatter random bytes into untouched window pages,
 *   7. place the four opcode bytes big-endian at `cia` (decision D1).
 *
 * `st` must already be ppc_state_init()ed and empty.  `seed` fully determines
 * the randomization.
 */
void ppc_envelope_build(ppc_state *st, const ppc_vector *v,
                        const ppc_env_cfg *cfg, uint64_t seed);

/* True if the vector touches the 4 KiB page based at `page_base`: any byte of
 * `initial.mem`, `final.mem`, an `undefined` memory range, an `accesses`
 * entry, or the four opcode bytes at `cia`.  This is the `mmu/`-family
 * exclusion granularity (RUNNING.md §3.5). */
int ppc_envelope_page_touched(const ppc_vector *v, uint32_t page_base);

/* True if `addr` is a byte the core-family envelope may not randomize: a byte
 * covered by an `initial.mem` entry, or one of the four opcode bytes at `cia`
 * (RUNNING.md §3.4).  Everything else inside the window is fair game — in
 * particular `final.mem` bytes are randomizable, since the instruction is
 * about to overwrite them. */
int ppc_envelope_byte_pinned(const ppc_vector *v, uint32_t addr);

#endif /* PPCTEST_ENVELOPE_H */
