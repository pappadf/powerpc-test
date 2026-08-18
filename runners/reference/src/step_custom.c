/* step_custom.c — THIS IS THE FILE YOU EDIT.
 * =====================================================================
 * Everything else in this runner is format plumbing.  To validate your
 * emulator against powerpc-test vectors you replace the body of
 * custom_step() below with three steps:
 *
 *     1. load your emulator's state from `in`,
 *     2. execute exactly one instruction,
 *     3. store your emulator's state back into `out`.
 *
 * Read include/runner.h first: it states the full contract (the opcode is
 * already in memory at `cia`, `out` starts as a copy of `in`, exceptions are
 * outcomes not errors, CR/XER/FPSCR are unpacked into named fields).
 *
 * Then build and run:
 *
 *     make
 *     ./ppc-runner --backend custom vectors/smoke/
 *
 * The skeleton below is written out in full, with every element of the 601
 * state named, so that adapting it is a matter of deleting the parts your
 * emulator does not model and filling in the rest.
 * =====================================================================
 */
#include <stddef.h>
#include <stdio.h>

#include "../include/runner.h"

/* Set to 1 once you have filled in the body below. */
#define PPC_CUSTOM_BACKEND_IMPLEMENTED 0

static int custom_step(ppc_backend *self, const ppc_vector *vec,
                       const ppc_state *in, ppc_state *out,
                       char *err, size_t errlen)
{
    (void)self;
    (void)vec; /* a real emulator never looks at the vector */

#if !PPC_CUSTOM_BACKEND_IMPLEMENTED
    (void)in;
    (void)out;
    snprintf(err, errlen,
             "the 'custom' backend is a template: implement custom_step() in "
             "src/step_custom.c and set PPC_CUSTOM_BACKEND_IMPLEMENTED to 1 "
             "(see README.md, \"Adapting the runner to your emulator\")");
    /* Reported as `unsupported`, not `pass` — RUNNING.md §5 and §10. */
    return PPC_STEP_UNSUPPORTED;
#else
    int i;

    /* --- 1. load ------------------------------------------------------ */

    for (i = 0; i < 32; i++) {
        myemu_set_gpr(i, (uint32_t)ppc_state_get(in, PPC_E_GPR(i)));
        myemu_set_fpr(i, ppc_state_get(in, PPC_E_FPR(i)));
    }
    /* CR, XER and FPSCR are stored as named fields; pack them if your
     * emulator keeps whole words. */
    myemu_set_cr(ppc_cr_pack(in));
    myemu_set_xer(ppc_xer_pack(in));
    myemu_set_fpscr(ppc_fpscr_pack(in));

    myemu_set_pc(   (uint32_t)ppc_state_get(in, PPC_E_CIA));
    myemu_set_lr(   (uint32_t)ppc_state_get(in, PPC_E_LR));
    myemu_set_ctr(  (uint32_t)ppc_state_get(in, PPC_E_CTR));
    myemu_set_msr(  (uint32_t)ppc_state_get(in, PPC_E_MSR));
    myemu_set_srr0( (uint32_t)ppc_state_get(in, PPC_E_SRR0));
    myemu_set_srr1( (uint32_t)ppc_state_get(in, PPC_E_SRR1));
    myemu_set_dar(  (uint32_t)ppc_state_get(in, PPC_E_DAR));
    myemu_set_dsisr((uint32_t)ppc_state_get(in, PPC_E_DSISR));
    myemu_set_mq(   (uint32_t)ppc_state_get(in, PPC_E_MQ));
    for (i = 0; i < 4; i++) {
        myemu_set_sprg(i, (uint32_t)ppc_state_get(in, PPC_E_SPRG(i)));
    }
    /* Held-constant state; load it anyway, your emulator may read it. */
    for (i = 0; i < 16; i++) {
        myemu_set_sr(i, (uint32_t)ppc_state_get(in, PPC_E_SR(i)));
    }
    for (i = 0; i < 4; i++) {
        myemu_set_batu(i, (uint32_t)ppc_state_get(in, PPC_E_BATU(i)));
        myemu_set_batl(i, (uint32_t)ppc_state_get(in, PPC_E_BATL(i)));
    }
    myemu_set_sdr1((uint32_t)ppc_state_get(in, PPC_E_SDR1));
    myemu_set_ear( (uint32_t)ppc_state_get(in, PPC_E_EAR));
    myemu_set_hid0((uint32_t)ppc_state_get(in, PPC_E_HID0));
    myemu_set_hid1((uint32_t)ppc_state_get(in, PPC_E_HID1));
    myemu_set_iabr((uint32_t)ppc_state_get(in, PPC_E_IABR));
    myemu_set_dabr((uint32_t)ppc_state_get(in, PPC_E_DABR));
    myemu_set_pir( (uint32_t)ppc_state_get(in, PPC_E_PIR));
    myemu_set_dec( (uint32_t)ppc_state_get(in, PPC_E_DEC));
    myemu_set_rtcu((uint32_t)ppc_state_get(in, PPC_E_RTCU));
    myemu_set_rtcl((uint32_t)ppc_state_get(in, PPC_E_RTCL));
    myemu_set_reservation(ppc_state_get(in, PPC_E_RESERVATION) != 0);

    /* Memory: walk the sparse pages of `in` and copy them into your
     * emulator's RAM.  Page bases are 4 KiB aligned; absent pages are zero.
     * The four opcode bytes are already present at `cia`. */
    {
        uint32_t *bases;
        size_t    n = ppc_mem_page_union(&in->mem, NULL, &bases), k;
        for (k = 0; k < n; k++) {
            const ppc_page *p = ppc_mem_find_page(&in->mem, bases[k]);
            myemu_write_phys(p->base, p->b, PPC_PAGE_SIZE);
        }
        free(bases);
    }

    /* --- 2. step ------------------------------------------------------ */

    myemu_step_one_instruction();

    /* --- 3. store ----------------------------------------------------- */

    for (i = 0; i < 32; i++) {
        ppc_state_set(out, PPC_E_GPR(i), myemu_get_gpr(i));
        ppc_state_set(out, PPC_E_FPR(i), myemu_get_fpr(i));
    }
    ppc_cr_unpack(out, myemu_get_cr());
    ppc_xer_unpack(out, myemu_get_xer());
    ppc_fpscr_unpack(out, myemu_get_fpscr());

    /* After the step, `cia` still names the instruction that executed and
     * `nia` names the next one (or the exception vector) — see runner.h. */
    ppc_state_set(out, PPC_E_CIA, ppc_state_get(in, PPC_E_CIA));
    ppc_state_set(out, PPC_E_NIA, myemu_get_pc());
    ppc_state_set(out, PPC_E_LR, myemu_get_lr());
    ppc_state_set(out, PPC_E_CTR, myemu_get_ctr());
    ppc_state_set(out, PPC_E_MSR, myemu_get_msr());
    ppc_state_set(out, PPC_E_SRR0, myemu_get_srr0());
    ppc_state_set(out, PPC_E_SRR1, myemu_get_srr1());
    ppc_state_set(out, PPC_E_DAR, myemu_get_dar());
    ppc_state_set(out, PPC_E_DSISR, myemu_get_dsisr());
    ppc_state_set(out, PPC_E_MQ, myemu_get_mq());
    for (i = 0; i < 4; i++) {
        ppc_state_set(out, PPC_E_SPRG(i), myemu_get_sprg(i));
    }
    ppc_state_set(out, PPC_E_RESERVATION, myemu_get_reservation() ? 1 : 0);

    /* Memory: copy back every page you loaded.  Only bytes that changed
     * matter, but copying all of them is simplest and always correct. */
    {
        uint32_t *bases;
        size_t    n = ppc_mem_page_union(&in->mem, NULL, &bases), k;
        for (k = 0; k < n; k++) {
            unsigned char page[PPC_PAGE_SIZE];
            myemu_read_phys(bases[k], page, PPC_PAGE_SIZE);
            ppc_mem_write(&out->mem, bases[k], page, PPC_PAGE_SIZE);
        }
        free(bases);
    }

    (void)err;
    (void)errlen;
    return PPC_STEP_OK;
#endif
}

ppc_backend ppc_backend_custom = {
    "custom",
    "your emulator (edit src/step_custom.c)",
    NULL,
    custom_step,
    NULL,
    NULL
};
