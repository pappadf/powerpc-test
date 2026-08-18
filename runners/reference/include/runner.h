/* runner.h — THE SEAM.
 * =====================================================================
 * This is the only header an emulator author needs.  Everything below is
 * either the state your emulator loads and stores, or the one function you
 * implement.
 *
 * The contract, in full:
 *
 *   Given `in`, execute EXACTLY ONE instruction — the instruction whose four
 *   opcode bytes are already present in `in->mem` at big-endian address
 *   `in->e[PPC_E_CIA]` — and leave the resulting complete architected state
 *   in `out`.
 *
 * Details that matter, and why:
 *
 *   1. `out` has already been initialised by the caller with a byte-for-byte
 *      copy of `in`.  Anything your emulator does not write stays as it was,
 *      which is exactly what the vector format's "untouched" output category
 *      requires (the three output categories in spec/RUNNING.md category 2).  If your emulator has its own state
 *      representation, load it from `in`, step it, and store back into `out`.
 *
 *   2. The runner has ALREADY placed the four opcode bytes at `cia`, big
 *      endian, per decision D1 (DECISIONS.md §2).  Vectors do not carry the
 *      opcode in `initial.mem`; the runner puts it there.  So a step
 *      implementation that fetches from memory needs no special case, and one
 *      that prefers to inject the opcode directly can read it back out of
 *      `in->mem`.
 *
 *   3. Executing the instruction at `cia` means: after the step, `cia` holds
 *      the address of the instruction that just executed (unchanged) and
 *      `nia` holds the next instruction address (or the exception vector).
 *      This mirrors the Sail model, whose step() begins `CIA = NIA`.  The
 *      runner keeps `nia == cia` on input for exactly this reason.
 *
 *   4. Exceptions are outcomes, not errors (the exceptions-are-outcomes rule in spec/FORMAT.md).  If the instruction
 *      traps, deliver the exception: set `nia` to the vector address, write
 *      `srr0`/`srr1`/`dar`/`dsisr` and transform `msr`, and return 0.  Only
 *      return non-zero if your emulator could not run the step at all.
 *
 *   5. Sub-register state (CR, XER, FPSCR) is stored unpacked, one array slot
 *      per named field, because the format's granularity is per-field
 *      (decision D2).  If your emulator keeps whole words, use
 *      ppc_cr_pack()/ppc_cr_unpack(), ppc_xer_pack()/unpack(),
 *      ppc_fpscr_pack()/unpack() from state.h — they implement the normative
 *      bit tables in DECISIONS.md §3.3/§3.4.
 *
 * See README.md "Adapting the runner to your emulator" for the step-by-step
 * version of this, and src/step_custom.c for the file you edit.
 * =====================================================================
 */
#ifndef PPCTEST_RUNNER_H
#define PPCTEST_RUNNER_H

#include <stddef.h>

#include "../src/state.h"
#include "../src/vector.h"

typedef struct ppc_backend ppc_backend;

/* step() return values. */
#define PPC_STEP_OK           0
#define PPC_STEP_ERROR      (-1)
/* The IUT cannot run this vector at all — for example it does not model MQ
 * and the vector specifies `mq`.  RUNNING.md §5 requires this be reported as
 * `unsupported`, never as a pass.  Put the reason in `err`. */
#define PPC_STEP_UNSUPPORTED (-2)

struct ppc_backend {
    /* Human-readable name, matched by the --backend flag. */
    const char *name;
    /* One-line description for --help. */
    const char *help;

    /* Optional.  Called once before the first step.  Return 0 on success, or
     * -1 with a message in `err` (for example: "harness binary not found").
     * The runner reports that message and exits without running anything. */
    int (*open)(ppc_backend *self, char *err, size_t errlen);

    /* Required.  Execute one instruction; see the contract above.
     * `vec` is the vector being replayed.  A real emulator ignores it; the
     * built-in dry-run backend uses it to replay the vector's own `final`
     * state, which is how the comparison engine is tested without an
     * emulator.  Return PPC_STEP_OK, PPC_STEP_ERROR, or
     * PPC_STEP_UNSUPPORTED, with a message in `err` for the latter two. */
    int (*step)(ppc_backend *self, const ppc_vector *vec,
                const ppc_state *in, ppc_state *out, char *err, size_t errlen);

    /* Optional.  Called once at the end. */
    void (*close)(ppc_backend *self);

    /* Backend-private data. */
    void *priv;
};

/* The built-in backends. */
extern ppc_backend ppc_backend_dryrun; /* --dry-run: replays `final`        */
extern ppc_backend ppc_backend_sail;   /* drives powerpc-sail's harness     */
extern ppc_backend ppc_backend_custom; /* your emulator: src/step_custom.c  */

/* Configuration for the sail backend, set from the command line before
 * open() is called (see --harness).  Passing NULL releases the stored path. */
void ppc_backend_sail_set_path(const char *path);

/* Footprint lines (FW/FMR/FMW/FF/EXC) reported by the harness for the most
 * recent step, formatted for --verbose.  Empty string if unavailable. */
const char *ppc_backend_sail_last_footprint(void);

#endif /* PPCTEST_RUNNER_H */
