/* state.h — the complete PowerPC 601 architected state, as the vector format
 * names it.
 *
 * The canonical vocabulary is DECISIONS.md §3.  Every architected element has
 * exactly one flat name (§3.2), one width, and one index into `ppc_state.e[]`.
 * Elements are ordered exactly as §3.2 lists them, and that order is load
 * bearing in two places:
 *
 *   - the harness wire protocol emits `S <elem> <hex>` in this order
 *     (DECISIONS.md §4.2), and
 *   - "the first differing element" in a failure report means the first in
 *     this order (registers before memory).
 *
 * Sub-register state is held unpacked, one array slot per named field, per
 * decision D2 (named-field granularity).  Emulators that keep CR/XER/FPSCR as
 * whole words use the pack/unpack helpers at the bottom of this file, which
 * implement the §3.3/§3.4 bit tables.
 */
#ifndef PPCTEST_STATE_H
#define PPCTEST_STATE_H

#include <stddef.h>
#include <stdint.h>

#include "mem.h"

enum ppc_elem_id {
    /* GPR0..GPR31 ---------------------------------------------------- */
    PPC_E_GPR0 = 0,
    /* FPR0..FPR31 ---------------------------------------------------- */
    PPC_E_FPR0 = PPC_E_GPR0 + 32,
    /* CR0..CR7 (4-bit fields; bit 3=LT, 2=GT, 1=EQ, 0=SO) ------------- */
    PPC_E_CR0 = PPC_E_FPR0 + 32,
    /* XER named fields (DECISIONS.md §3.4) ---------------------------- */
    PPC_E_XER_SO = PPC_E_CR0 + 8,
    PPC_E_XER_OV,
    PPC_E_XER_CA,
    PPC_E_XER_CMPB,
    PPC_E_XER_BC,
    /* FPSCR named fields, in DECISIONS.md §3.3 table order ------------ */
    PPC_E_FPSCR_FX,
    PPC_E_FPSCR_FEX,
    PPC_E_FPSCR_VX,
    PPC_E_FPSCR_OX,
    PPC_E_FPSCR_UX,
    PPC_E_FPSCR_ZX,
    PPC_E_FPSCR_XX,
    PPC_E_FPSCR_VXSNAN,
    PPC_E_FPSCR_VXISI,
    PPC_E_FPSCR_VXIDI,
    PPC_E_FPSCR_VXZDZ,
    PPC_E_FPSCR_VXIMZ,
    PPC_E_FPSCR_VXVC,
    PPC_E_FPSCR_FR,
    PPC_E_FPSCR_FI,
    PPC_E_FPSCR_FPRF,
    PPC_E_FPSCR_VXCVI,
    PPC_E_FPSCR_VE,
    PPC_E_FPSCR_OE,
    PPC_E_FPSCR_UE,
    PPC_E_FPSCR_ZE,
    PPC_E_FPSCR_XE,
    PPC_E_FPSCR_RN,
    /* Scalars --------------------------------------------------------- */
    PPC_E_CIA,
    PPC_E_NIA,
    PPC_E_LR,
    PPC_E_CTR,
    PPC_E_MSR,
    PPC_E_SRR0,
    PPC_E_SRR1,
    PPC_E_DAR,
    PPC_E_DSISR,
    PPC_E_SPRG0,
    PPC_E_SPRG1,
    PPC_E_SPRG2,
    PPC_E_SPRG3,
    PPC_E_DEC,
    PPC_E_RTCU,
    PPC_E_RTCL,
    PPC_E_SDR1,
    PPC_E_EAR,
    /* SR0..SR15 ------------------------------------------------------- */
    PPC_E_SR0,
    /* BATU0..3, BATL0..3 ---------------------------------------------- */
    PPC_E_BATU0 = PPC_E_SR0 + 16,
    PPC_E_BATL0 = PPC_E_BATU0 + 4,
    /* 601-specific ---------------------------------------------------- */
    PPC_E_MQ = PPC_E_BATL0 + 4,
    PPC_E_HID0,
    PPC_E_HID1,
    PPC_E_IABR,
    PPC_E_DABR,
    PPC_E_PIR,
    /* Hidden state: the lwarx/stwcx. reservation.  Valid flag only — the
     * 601 does not model a reserved address (DECISIONS.md §1). */
    PPC_E_RESERVATION,

    PPC_NELEM
};

#define PPC_E_GPR(i)   (PPC_E_GPR0 + (int)(i))
#define PPC_E_FPR(i)   (PPC_E_FPR0 + (int)(i))
#define PPC_E_CR(i)    (PPC_E_CR0 + (int)(i))
#define PPC_E_SPRG(i)  (PPC_E_SPRG0 + (int)(i))
#define PPC_E_SR(i)    (PPC_E_SR0 + (int)(i))
#define PPC_E_BATU(i)  (PPC_E_BATU0 + (int)(i))
#define PPC_E_BATL(i)  (PPC_E_BATL0 + (int)(i))

/* First and last FPSCR field id, for iteration. */
#define PPC_E_FPSCR_FIRST PPC_E_FPSCR_FX
#define PPC_E_FPSCR_LAST  PPC_E_FPSCR_RN
#define PPC_E_XER_FIRST   PPC_E_XER_SO
#define PPC_E_XER_LAST    PPC_E_XER_BC

/* Randomization class, per RUNNING.md §2 / the randomization envelope in spec/RUNNING.md. */
typedef enum {
    PPC_CLASS_RANDOM = 0, /* freely randomizable when not listed in `initial` */
    PPC_CLASS_HELD   = 1  /* excluded: held at vector value or safe default   */
} ppc_elem_class;

typedef struct {
    const char    *name;  /* flat name, DECISIONS.md §3.2 */
    unsigned char  bits;  /* width in bits                */
    unsigned char  pos;   /* LSB position inside the containing packed
                           * register (CR/XER/FPSCR); 0 for whole registers */
    unsigned char  cls;   /* ppc_elem_class */
} ppc_elem_info;

extern const ppc_elem_info ppc_elems[PPC_NELEM];

/* Look up an element by flat name.  Returns the id, or -1. */
int ppc_elem_by_name(const char *name);

/* Mask of the low `bits` bits. */
uint64_t ppc_elem_mask(unsigned bits);

typedef struct {
    uint64_t e[PPC_NELEM];
    ppc_mem  mem;
} ppc_state;

void ppc_state_init(ppc_state *s);   /* all zero, empty memory */
void ppc_state_free(ppc_state *s);
void ppc_state_copy(ppc_state *dst, const ppc_state *src); /* dst initialised */

/* Set/get with width masking.  Out-of-range ids are ignored / read as 0. */
void     ppc_state_set(ppc_state *s, int id, uint64_t v);
uint64_t ppc_state_get(const ppc_state *s, int id);

/* --- packed-register views (DECISIONS.md §3.3, §3.4) -------------------- *
 *
 * Emulators normally hold CR, XER and FPSCR as 32-bit words.  These helpers
 * are the normative translation between that representation and the format's
 * named fields.  Bits with no named field (XER 28..16 and 7, FPSCR 10, 9, 2)
 * are reserved on the 601, are never listed by a vector, and are dropped by
 * pack/unpack: unpack ignores them, pack emits them as zero.
 */
uint32_t ppc_cr_pack(const ppc_state *s);
void     ppc_cr_unpack(ppc_state *s, uint32_t cr);
uint32_t ppc_xer_pack(const ppc_state *s);
void     ppc_xer_unpack(ppc_state *s, uint32_t xer);
uint32_t ppc_fpscr_pack(const ppc_state *s);
void     ppc_fpscr_unpack(ppc_state *s, uint32_t fpscr);

/* MSR bit positions (DECISIONS.md §3.4).  MSR is always carried as a whole
 * word by the format; these exist for diagnostics.  Note IT/DT are the
 * manual's IR/DR. */
#define PPC_MSR_EE  15
#define PPC_MSR_PR  14
#define PPC_MSR_FP  13
#define PPC_MSR_ME  12
#define PPC_MSR_FE0 11
#define PPC_MSR_SE  10
#define PPC_MSR_FE1 8
#define PPC_MSR_EP  6
#define PPC_MSR_IT  5
#define PPC_MSR_DT  4
#define PPC_MSR_IMPLEMENTED 0x0000FD70u

#endif /* PPCTEST_STATE_H */
