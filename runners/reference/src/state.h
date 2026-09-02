/* state.h — the architected state of every core the vector format covers,
 * as the format names it.
 *
 * THE VOCABULARY IS PER-CORE.  The model covers five 32-bit PowerPC parts and
 * their state is not the same set: the 601 has MQ, the RTC and one unified BAT
 * array, while the 603, 604, 604e and 750 have the time base, split IBAT/DBAT
 * arrays and their own breakpoint, performance monitor and thermal registers.
 * The table below is their UNION, and each entry records which cores have it
 * (`cores`).  A vector file names its core in provenance.model.core; the
 * runner selects it with ppc_set_active_core() and then everything that walks
 * the table -- randomization, the harness SET stream, comparison -- skips the
 * elements that core does not have.
 *
 * Sending an element a core lacks is not a harmless extra: the harness
 * answers ERR and the step is lost.  Comparing one would invent a difference
 * out of a slot neither side ever writes.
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
    /* Post-601 cores only (MPCFPE32B Table 2-4; FORMAT.md 3.3) */
    PPC_E_FPSCR_VXSOFT,
    PPC_E_FPSCR_VXSQRT,
    PPC_E_FPSCR_VXCVI,
    PPC_E_FPSCR_VE,
    PPC_E_FPSCR_OE,
    PPC_E_FPSCR_UE,
    PPC_E_FPSCR_ZE,
    PPC_E_FPSCR_XE,
    PPC_E_FPSCR_NI,     /* post-601 cores only */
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
    /* BATU0..3, BATL0..3 — the 601's ONE unified BAT array -------------- */
    PPC_E_BATU0 = PPC_E_SR0 + 16,
    PPC_E_BATL0 = PPC_E_BATU0 + 4,
    /* 601-specific ---------------------------------------------------- */
    PPC_E_MQ = PPC_E_BATL0 + 4,
    /* Registers more than one core has, under one name each ------------ */
    PPC_E_HID0,
    PPC_E_HID1,
    PPC_E_IABR,
    PPC_E_DABR,
    PPC_E_PIR,
    /* The time base — 603, 604, 604e, 750 ------------------------------ */
    PPC_E_TBU,
    PPC_E_TBL,
    /* Split BAT arrays — 603, 604, 604e, 750 --------------------------- */
    PPC_E_IBATU0,
    PPC_E_IBATL0 = PPC_E_IBATU0 + 4,
    PPC_E_DBATU0 = PPC_E_IBATL0 + 4,
    PPC_E_DBATL0 = PPC_E_DBATU0 + 4,
    /* Software table search — 603 only --------------------------------- */
    PPC_E_DMISS = PPC_E_DBATL0 + 4,
    PPC_E_IMISS,
    PPC_E_DCMP,
    PPC_E_ICMP,
    PPC_E_HASH1,
    PPC_E_HASH2,
    PPC_E_RPA,
    /* Performance monitor — 604, 604e, 750 ----------------------------- */
    PPC_E_MMCR0,
    PPC_E_MMCR1,
    PPC_E_PMC1,
    PPC_E_PMC2,
    PPC_E_PMC3,
    PPC_E_PMC4,
    PPC_E_SIA,
    PPC_E_SDA,
    /* L2 and thermal — 750 only ---------------------------------------- */
    PPC_E_L2CR,
    PPC_E_THRM1,
    PPC_E_THRM2,
    PPC_E_THRM3,
    PPC_E_ICTC,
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
#define PPC_E_IBATU(i) (PPC_E_IBATU0 + (int)(i))
#define PPC_E_IBATL(i) (PPC_E_IBATL0 + (int)(i))
#define PPC_E_DBATU(i) (PPC_E_DBATU0 + (int)(i))
#define PPC_E_DBATL(i) (PPC_E_DBATL0 + (int)(i))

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

/* Which core a vector file describes.  The bit values are used as a mask in
 * ppc_elem_info.cores, so they must stay powers of two. */
typedef enum {
    PPC_CORE_P601  = 1,
    PPC_CORE_P603  = 2,
    PPC_CORE_P604  = 4,
    PPC_CORE_P604E = 8,
    PPC_CORE_P750  = 16
} ppc_core;

/* Every core, for the elements the architecture gives all of them. */
#define PPC_CORE_ALL   (PPC_CORE_P601 | PPC_CORE_P603 | PPC_CORE_P604 | \
                        PPC_CORE_P604E | PPC_CORE_P750)
/* The four that share the architected 32-bit OEA facilities the 601 predates. */
#define PPC_CORE_PPC32 (PPC_CORE_P603 | PPC_CORE_P604 | PPC_CORE_P604E | \
                        PPC_CORE_P750)

typedef struct {
    const char    *name;  /* flat name, DECISIONS.md §3.2 */
    unsigned char  bits;  /* width in bits                */
    unsigned char  pos;   /* LSB position inside the containing packed
                           * register (CR/XER/FPSCR); 0 for whole registers */
    unsigned char  cls;   /* ppc_elem_class */
    unsigned char  cores; /* mask of ppc_core values that have this element */
} ppc_elem_info;

extern const ppc_elem_info ppc_elems[PPC_NELEM];

/* Look up an element by flat name.  Returns the id, or -1.  The lookup is
 * over the whole union: use ppc_elem_active() to ask whether the ACTIVE core
 * actually has it. */
int ppc_elem_by_name(const char *name);

/* --- the active core ---------------------------------------------------- *
 *
 * Set once per vector file, from provenance.model.core, before any state is
 * built or compared.  A module-level setting rather than a parameter on
 * every function because the runner processes one file at a time and every
 * table walk needs it; threading it through would touch each of them anyway.
 */
void     ppc_set_active_core(ppc_core core);
ppc_core ppc_active_core(void);

/* Does the ACTIVE core have this element?  False for a name that belongs to
 * another core -- `mq` on a 750, `tbu` on a 601. */
int ppc_elem_active(int id);

/* Parse a core name ("p601" ... "p750").  Returns 0 if unrecognised. */
ppc_core ppc_core_by_name(const char *name);

/* The core's name, for diagnostics. */
const char *ppc_core_name(ppc_core core);

/* The default when provenance does not say: every file released before the
 * model covered more than one core is a 601 file (FORMAT.md §8). */
#define PPC_CORE_DEFAULT PPC_CORE_P601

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
