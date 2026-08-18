/* compare.h — the three output categories (the three output categories in spec/RUNNING.md, RUNNING.md §1).
 *
 * For every element of architected state, after the step, exactly one of:
 *
 *   (a) listed in `final`     -> MUST equal the listed value;
 *   (b) listed in `undefined` -> MUST NOT be checked at all;
 *   (c) neither               -> MUST equal its pre-execution value, which is
 *                                whatever the runner randomized it to.
 *
 * Exceptions are ordinary state (the exceptions-are-outcomes rule in spec/FORMAT.md): the loader folds the
 * `exception` object into the `final` set, so nia/srr0/srr1/dar/dsisr/msr are
 * compared here like anything else.
 *
 * "The first differing element" is defined as: the first register element in
 * DECISIONS.md §3.2 order that differs, or — if all registers agree — the
 * lowest-addressed differing memory byte.
 */
#ifndef PPCTEST_COMPARE_H
#define PPCTEST_COMPARE_H

#include "state.h"
#include "vector.h"

typedef struct {
    int  ok;             /* 1 if everything matched                     */
    char elem[40];       /* flat name of the first differing element     */
    char expected[24];   /* hex, at the element's width                  */
    char observed[24];
    /* Which category the mismatch was found under, for the message:
     * "specified" (a) or "unchanged" (c). */
    const char *category;
    /* Total differing elements (registers plus memory bytes).  RUNNING.md
     * §10 asks for this so a user can tell one wrong flag from wholesale
     * divergence.  Computed only when the comparison fails. */
    unsigned long ndiff;
} ppc_diff;

/* Compare `post` against the vector's expectations, given the pre-execution
 * state `pre`.  Returns 1 on match, 0 on mismatch (with `d` filled in). */
int ppc_compare(const ppc_vector *v, const ppc_state *pre,
                const ppc_state *post, ppc_diff *d);

#endif /* PPCTEST_COMPARE_H */
