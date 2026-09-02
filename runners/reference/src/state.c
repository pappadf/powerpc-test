#include "state.h"
#include "util.h"

#include <string.h>

/* The canonical element table.  Order == DECISIONS.md §3.2 listing order.
 * Widths and bit positions == DECISIONS.md §3.1, §3.3, §3.4.
 * Class == RUNNING.md §2 / the randomization envelope in spec/RUNNING.md randomization envelope. */
const ppc_elem_info ppc_elems[PPC_NELEM] = {
    { "gpr0", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr1", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr2", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr3", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr4", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr5", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr6", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr7", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr8", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr9", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr10", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr11", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr12", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr13", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr14", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr15", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr16", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr17", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr18", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr19", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr20", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr21", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr22", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr23", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr24", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr25", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr26", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr27", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr28", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr29", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr30", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "gpr31", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr0", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr1", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr2", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr3", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr4", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr5", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr6", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr7", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr8", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr9", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr10", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr11", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr12", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr13", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr14", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr15", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr16", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr17", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr18", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr19", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr20", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr21", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr22", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr23", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr24", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr25", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr26", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr27", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr28", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr29", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr30", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpr31", 64, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "cr0", 4, 28, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "cr1", 4, 24, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "cr2", 4, 20, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "cr3", 4, 16, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "cr4", 4, 12, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "cr5", 4, 8, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "cr6", 4, 4, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "cr7", 4, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "xer.so", 1, 31, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "xer.ov", 1, 30, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "xer.ca", 1, 29, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "xer.cmpb", 8, 8, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "xer.bc", 7, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.fx", 1, 31, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.fex", 1, 30, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.vx", 1, 29, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.ox", 1, 28, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.ux", 1, 27, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.zx", 1, 26, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.xx", 1, 25, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.vxsnan", 1, 24, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.vxisi", 1, 23, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.vxidi", 1, 22, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.vxzdz", 1, 21, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.vximz", 1, 20, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.vxvc", 1, 19, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.fr", 1, 18, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.fi", 1, 17, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.fprf", 5, 12, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    /* VXSOFT, VXSQRT and NI exist on every core but the 601 (MPCFPE32B
     * Table 2-4 against MPC601UM Table 2-1; FORMAT.md 3.3).  NI is HELD:
     * the model carries the bit as state without the non-IEEE mode's
     * semantics, so randomizing it would fail an implementation that
     * honours the mode. */
    { "fpscr.vxsoft", 1, 10, PPC_CLASS_RANDOM, PPC_CORE_PPC32 },
    { "fpscr.vxsqrt", 1, 9, PPC_CLASS_RANDOM, PPC_CORE_PPC32 },
    { "fpscr.vxcvi", 1, 8, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.ve", 1, 7, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.oe", 1, 6, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.ue", 1, 5, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.ze", 1, 4, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.xe", 1, 3, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "fpscr.ni", 1, 2, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "fpscr.rn", 2, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "cia", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "nia", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "lr", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "ctr", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "msr", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "srr0", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "srr1", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "dar", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "dsisr", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "sprg0", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "sprg1", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "sprg2", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "sprg3", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_ALL },
    { "dec", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "rtcu", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "rtcl", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "sdr1", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "ear", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr0", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr1", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr2", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr3", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr4", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr5", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr6", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr7", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr8", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr9", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr10", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr11", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr12", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr13", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr14", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "sr15", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "batu0", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "batu1", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "batu2", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "batu3", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "batl0", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "batl1", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "batl2", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "batl3", 32, 0, PPC_CLASS_HELD, PPC_CORE_P601 },
    { "mq", 32, 0, PPC_CLASS_RANDOM, PPC_CORE_P601 },
    { "hid0", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "hid1", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P601 | PPC_CORE_P603 | PPC_CORE_P604E | PPC_CORE_P750) },
    { "iabr", 32, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
    { "dabr", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P601 | PPC_CORE_P604 | PPC_CORE_P604E | PPC_CORE_P750) },
    { "pir", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P601 | PPC_CORE_P604 | PPC_CORE_P604E) },

    /* --- the post-601 cores' own state -------------------------------- *
     * All PPC_CLASS_HELD: none is an operand of any instruction, so
     * randomizing them would add noise to every vector's read-set
     * without any instruction's result depending on them.  The time
     * base is held for the stronger reason that it is timing state,
     * frozen by the harness, exactly as the 601's RTC is. */
    { "tbu", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "tbl", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "ibatu0", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "ibatu1", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "ibatu2", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "ibatu3", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "ibatl0", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "ibatl1", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "ibatl2", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "ibatl3", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "dbatu0", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "dbatu1", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "dbatu2", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "dbatu3", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "dbatl0", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "dbatl1", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "dbatl2", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "dbatl3", 32, 0, PPC_CLASS_HELD, PPC_CORE_PPC32 },
    { "dmiss", 32, 0, PPC_CLASS_HELD, PPC_CORE_P603 },
    { "imiss", 32, 0, PPC_CLASS_HELD, PPC_CORE_P603 },
    { "dcmp", 32, 0, PPC_CLASS_HELD, PPC_CORE_P603 },
    { "icmp", 32, 0, PPC_CLASS_HELD, PPC_CORE_P603 },
    { "hash1", 32, 0, PPC_CLASS_HELD, PPC_CORE_P603 },
    { "hash2", 32, 0, PPC_CLASS_HELD, PPC_CORE_P603 },
    { "rpa", 32, 0, PPC_CLASS_HELD, PPC_CORE_P603 },
    { "mmcr0", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P604 | PPC_CORE_P604E | PPC_CORE_P750) },
    { "mmcr1", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P604E | PPC_CORE_P750) },
    { "pmc1", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P604 | PPC_CORE_P604E | PPC_CORE_P750) },
    { "pmc2", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P604 | PPC_CORE_P604E | PPC_CORE_P750) },
    { "pmc3", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P604E | PPC_CORE_P750) },
    { "pmc4", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P604E | PPC_CORE_P750) },
    { "sia", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P604 | PPC_CORE_P604E | PPC_CORE_P750) },
    { "sda", 32, 0, PPC_CLASS_HELD, (PPC_CORE_P604 | PPC_CORE_P604E) },
    { "l2cr", 32, 0, PPC_CLASS_HELD, PPC_CORE_P750 },
    { "thrm1", 32, 0, PPC_CLASS_HELD, PPC_CORE_P750 },
    { "thrm2", 32, 0, PPC_CLASS_HELD, PPC_CORE_P750 },
    { "thrm3", 32, 0, PPC_CLASS_HELD, PPC_CORE_P750 },
    { "ictc", 32, 0, PPC_CLASS_HELD, PPC_CORE_P750 },
    { "reservation", 1, 0, PPC_CLASS_HELD, PPC_CORE_ALL },
};

/* Compile-time guard: the element count must match the §3.2 inventory
 * (32 GPR + 32 FPR + 8 CR + 5 XER + 23 FPSCR + 9 scalars + 4 SPRG + 3 timer
 * + 2 MMU scalars + 16 SR + 4 BATU + 4 BATL + 6 601-specific + reservation). */
/* 149 was the 601 alone; the union adds the time base (2), the split BAT
 * arrays (16), the 603's table-search registers (7), the performance
 * monitor (8), the 750's L2/thermal set (5) and the post-601 FPSCR bits
 * VXSOFT/VXSQRT/NI (3). */
typedef char ppc_elem_count_check[(PPC_NELEM == 149 + 41) ? 1 : -1];

/* --- the active core ---------------------------------------------------- */

/* Module-level, set once per vector file.  See the note in state.h for why
 * this is not a parameter on every function. */
static ppc_core active_core = PPC_CORE_DEFAULT;

void ppc_set_active_core(ppc_core core)
{
    active_core = core;
}

ppc_core ppc_active_core(void)
{
    return active_core;
}

int ppc_elem_active(int id)
{
    if (id < 0 || id >= PPC_NELEM) {
        return 0;
    }
    return (ppc_elems[id].cores & (unsigned char)active_core) != 0;
}

ppc_core ppc_core_by_name(const char *name)
{
    if (name == NULL) {
        return (ppc_core)0;
    }
    if (strcmp(name, "p601") == 0)  return PPC_CORE_P601;
    if (strcmp(name, "p603") == 0)  return PPC_CORE_P603;
    if (strcmp(name, "p604") == 0)  return PPC_CORE_P604;
    if (strcmp(name, "p604e") == 0) return PPC_CORE_P604E;
    if (strcmp(name, "p750") == 0)  return PPC_CORE_P750;
    return (ppc_core)0;
}

const char *ppc_core_name(ppc_core core)
{
    switch (core) {
    case PPC_CORE_P601:  return "p601";
    case PPC_CORE_P603:  return "p603";
    case PPC_CORE_P604:  return "p604";
    case PPC_CORE_P604E: return "p604e";
    case PPC_CORE_P750:  return "p750";
    default:             return "?";
    }
}

uint64_t ppc_elem_mask(unsigned bits)
{
    if (bits >= 64) {
        return ~(uint64_t)0;
    }
    return (((uint64_t)1 << bits) - 1);
}

int ppc_elem_by_name(const char *name)
{
    int i;
    if (name == NULL) {
        return -1;
    }
    for (i = 0; i < PPC_NELEM; i++) {
        if (strcmp(ppc_elems[i].name, name) == 0) {
            return i;
        }
    }
    return -1;
}

void ppc_state_init(ppc_state *s)
{
    memset(s->e, 0, sizeof(s->e));
    ppc_mem_init(&s->mem);
}

void ppc_state_free(ppc_state *s)
{
    ppc_mem_clear(&s->mem);
}

void ppc_state_copy(ppc_state *dst, const ppc_state *src)
{
    memcpy(dst->e, src->e, sizeof(dst->e));
    ppc_mem_copy(&dst->mem, &src->mem);
}

void ppc_state_set(ppc_state *s, int id, uint64_t v)
{
    if (id < 0 || id >= PPC_NELEM) {
        return;
    }
    s->e[id] = v & ppc_elem_mask(ppc_elems[id].bits);
}

uint64_t ppc_state_get(const ppc_state *s, int id)
{
    if (id < 0 || id >= PPC_NELEM) {
        return 0;
    }
    return s->e[id];
}

/* --- packed views ------------------------------------------------------ */

static uint32_t pack_range(const ppc_state *s, int first, int last)
{
    uint32_t v = 0;
    int      id;
    for (id = first; id <= last; id++) {
        v |= (uint32_t)((s->e[id] & ppc_elem_mask(ppc_elems[id].bits))
                        << ppc_elems[id].pos);
    }
    return v;
}

static void unpack_range(ppc_state *s, int first, int last, uint32_t v)
{
    int id;
    for (id = first; id <= last; id++) {
        s->e[id] = ((uint64_t)v >> ppc_elems[id].pos)
                   & ppc_elem_mask(ppc_elems[id].bits);
    }
}

uint32_t ppc_cr_pack(const ppc_state *s)
{
    return pack_range(s, PPC_E_CR0, PPC_E_CR0 + 7);
}

void ppc_cr_unpack(ppc_state *s, uint32_t cr)
{
    unpack_range(s, PPC_E_CR0, PPC_E_CR0 + 7, cr);
}

uint32_t ppc_xer_pack(const ppc_state *s)
{
    return pack_range(s, PPC_E_XER_FIRST, PPC_E_XER_LAST);
}

void ppc_xer_unpack(ppc_state *s, uint32_t xer)
{
    unpack_range(s, PPC_E_XER_FIRST, PPC_E_XER_LAST, xer);
}

uint32_t ppc_fpscr_pack(const ppc_state *s)
{
    return pack_range(s, PPC_E_FPSCR_FIRST, PPC_E_FPSCR_LAST);
}

void ppc_fpscr_unpack(ppc_state *s, uint32_t fpscr)
{
    unpack_range(s, PPC_E_FPSCR_FIRST, PPC_E_FPSCR_LAST, fpscr);
}
