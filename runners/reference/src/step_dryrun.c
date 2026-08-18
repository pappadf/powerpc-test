/* step_dryrun.c — the "no emulator" backend.
 *
 * It applies the vector's own `final` state to the post-state.  That proves
 * nothing about any emulator; what it proves is that the loader, the
 * randomization envelope and the comparison engine agree with the file — so
 * the runner is testable standalone, and a newly generated vector set can be
 * checked for self-consistency before anyone wires up a step().
 *
 * A vector that fails under --dry-run is a broken vector, not a broken
 * emulator.
 */
#include <stddef.h>

#include "../include/runner.h"

static int dryrun_step(ppc_backend *self, const ppc_vector *v,
                       const ppc_state *in, ppc_state *out,
                       char *err, size_t errlen)
{
    int    id;
    size_t i;

    (void)self;
    (void)in;
    (void)err;
    (void)errlen;

    for (id = 0; id < PPC_NELEM; id++) {
        if (v->fin_present[id]) {
            ppc_state_set(out, id, v->fin_value[id]);
        }
    }
    for (i = 0; i < v->fin_mem.n; i++) {
        ppc_mem_write(&out->mem, v->fin_mem.r[i].addr, v->fin_mem.r[i].bytes,
                      v->fin_mem.r[i].len);
    }
    /* Elements listed in `undefined` are deliberately left alone: the
     * comparison engine must not look at them either way. */
    return 0;
}

ppc_backend ppc_backend_dryrun = {
    "dry-run",
    "apply the vector's own `final` state (tests the runner, not an emulator)",
    NULL,
    dryrun_step,
    NULL,
    NULL
};
