#include "state.h"
#include "util.h"

#include <string.h>

/* The canonical element table.  Order == DECISIONS.md §3.2 listing order.
 * Widths and bit positions == DECISIONS.md §3.1, §3.3, §3.4.
 * Class == RUNNING.md §2 / the randomization envelope in spec/RUNNING.md randomization envelope. */
const ppc_elem_info ppc_elems[PPC_NELEM] = {
    { "gpr0", 32, 0, PPC_CLASS_RANDOM },
    { "gpr1", 32, 0, PPC_CLASS_RANDOM },
    { "gpr2", 32, 0, PPC_CLASS_RANDOM },
    { "gpr3", 32, 0, PPC_CLASS_RANDOM },
    { "gpr4", 32, 0, PPC_CLASS_RANDOM },
    { "gpr5", 32, 0, PPC_CLASS_RANDOM },
    { "gpr6", 32, 0, PPC_CLASS_RANDOM },
    { "gpr7", 32, 0, PPC_CLASS_RANDOM },
    { "gpr8", 32, 0, PPC_CLASS_RANDOM },
    { "gpr9", 32, 0, PPC_CLASS_RANDOM },
    { "gpr10", 32, 0, PPC_CLASS_RANDOM },
    { "gpr11", 32, 0, PPC_CLASS_RANDOM },
    { "gpr12", 32, 0, PPC_CLASS_RANDOM },
    { "gpr13", 32, 0, PPC_CLASS_RANDOM },
    { "gpr14", 32, 0, PPC_CLASS_RANDOM },
    { "gpr15", 32, 0, PPC_CLASS_RANDOM },
    { "gpr16", 32, 0, PPC_CLASS_RANDOM },
    { "gpr17", 32, 0, PPC_CLASS_RANDOM },
    { "gpr18", 32, 0, PPC_CLASS_RANDOM },
    { "gpr19", 32, 0, PPC_CLASS_RANDOM },
    { "gpr20", 32, 0, PPC_CLASS_RANDOM },
    { "gpr21", 32, 0, PPC_CLASS_RANDOM },
    { "gpr22", 32, 0, PPC_CLASS_RANDOM },
    { "gpr23", 32, 0, PPC_CLASS_RANDOM },
    { "gpr24", 32, 0, PPC_CLASS_RANDOM },
    { "gpr25", 32, 0, PPC_CLASS_RANDOM },
    { "gpr26", 32, 0, PPC_CLASS_RANDOM },
    { "gpr27", 32, 0, PPC_CLASS_RANDOM },
    { "gpr28", 32, 0, PPC_CLASS_RANDOM },
    { "gpr29", 32, 0, PPC_CLASS_RANDOM },
    { "gpr30", 32, 0, PPC_CLASS_RANDOM },
    { "gpr31", 32, 0, PPC_CLASS_RANDOM },
    { "fpr0", 64, 0, PPC_CLASS_RANDOM },
    { "fpr1", 64, 0, PPC_CLASS_RANDOM },
    { "fpr2", 64, 0, PPC_CLASS_RANDOM },
    { "fpr3", 64, 0, PPC_CLASS_RANDOM },
    { "fpr4", 64, 0, PPC_CLASS_RANDOM },
    { "fpr5", 64, 0, PPC_CLASS_RANDOM },
    { "fpr6", 64, 0, PPC_CLASS_RANDOM },
    { "fpr7", 64, 0, PPC_CLASS_RANDOM },
    { "fpr8", 64, 0, PPC_CLASS_RANDOM },
    { "fpr9", 64, 0, PPC_CLASS_RANDOM },
    { "fpr10", 64, 0, PPC_CLASS_RANDOM },
    { "fpr11", 64, 0, PPC_CLASS_RANDOM },
    { "fpr12", 64, 0, PPC_CLASS_RANDOM },
    { "fpr13", 64, 0, PPC_CLASS_RANDOM },
    { "fpr14", 64, 0, PPC_CLASS_RANDOM },
    { "fpr15", 64, 0, PPC_CLASS_RANDOM },
    { "fpr16", 64, 0, PPC_CLASS_RANDOM },
    { "fpr17", 64, 0, PPC_CLASS_RANDOM },
    { "fpr18", 64, 0, PPC_CLASS_RANDOM },
    { "fpr19", 64, 0, PPC_CLASS_RANDOM },
    { "fpr20", 64, 0, PPC_CLASS_RANDOM },
    { "fpr21", 64, 0, PPC_CLASS_RANDOM },
    { "fpr22", 64, 0, PPC_CLASS_RANDOM },
    { "fpr23", 64, 0, PPC_CLASS_RANDOM },
    { "fpr24", 64, 0, PPC_CLASS_RANDOM },
    { "fpr25", 64, 0, PPC_CLASS_RANDOM },
    { "fpr26", 64, 0, PPC_CLASS_RANDOM },
    { "fpr27", 64, 0, PPC_CLASS_RANDOM },
    { "fpr28", 64, 0, PPC_CLASS_RANDOM },
    { "fpr29", 64, 0, PPC_CLASS_RANDOM },
    { "fpr30", 64, 0, PPC_CLASS_RANDOM },
    { "fpr31", 64, 0, PPC_CLASS_RANDOM },
    { "cr0", 4, 28, PPC_CLASS_RANDOM },
    { "cr1", 4, 24, PPC_CLASS_RANDOM },
    { "cr2", 4, 20, PPC_CLASS_RANDOM },
    { "cr3", 4, 16, PPC_CLASS_RANDOM },
    { "cr4", 4, 12, PPC_CLASS_RANDOM },
    { "cr5", 4, 8, PPC_CLASS_RANDOM },
    { "cr6", 4, 4, PPC_CLASS_RANDOM },
    { "cr7", 4, 0, PPC_CLASS_RANDOM },
    { "xer.so", 1, 31, PPC_CLASS_RANDOM },
    { "xer.ov", 1, 30, PPC_CLASS_RANDOM },
    { "xer.ca", 1, 29, PPC_CLASS_RANDOM },
    { "xer.cmpb", 8, 8, PPC_CLASS_RANDOM },
    { "xer.bc", 7, 0, PPC_CLASS_RANDOM },
    { "fpscr.fx", 1, 31, PPC_CLASS_RANDOM },
    { "fpscr.fex", 1, 30, PPC_CLASS_RANDOM },
    { "fpscr.vx", 1, 29, PPC_CLASS_RANDOM },
    { "fpscr.ox", 1, 28, PPC_CLASS_RANDOM },
    { "fpscr.ux", 1, 27, PPC_CLASS_RANDOM },
    { "fpscr.zx", 1, 26, PPC_CLASS_RANDOM },
    { "fpscr.xx", 1, 25, PPC_CLASS_RANDOM },
    { "fpscr.vxsnan", 1, 24, PPC_CLASS_RANDOM },
    { "fpscr.vxisi", 1, 23, PPC_CLASS_RANDOM },
    { "fpscr.vxidi", 1, 22, PPC_CLASS_RANDOM },
    { "fpscr.vxzdz", 1, 21, PPC_CLASS_RANDOM },
    { "fpscr.vximz", 1, 20, PPC_CLASS_RANDOM },
    { "fpscr.vxvc", 1, 19, PPC_CLASS_RANDOM },
    { "fpscr.fr", 1, 18, PPC_CLASS_RANDOM },
    { "fpscr.fi", 1, 17, PPC_CLASS_RANDOM },
    { "fpscr.fprf", 5, 12, PPC_CLASS_RANDOM },
    { "fpscr.vxcvi", 1, 8, PPC_CLASS_RANDOM },
    { "fpscr.ve", 1, 7, PPC_CLASS_RANDOM },
    { "fpscr.oe", 1, 6, PPC_CLASS_RANDOM },
    { "fpscr.ue", 1, 5, PPC_CLASS_RANDOM },
    { "fpscr.ze", 1, 4, PPC_CLASS_RANDOM },
    { "fpscr.xe", 1, 3, PPC_CLASS_RANDOM },
    { "fpscr.rn", 2, 0, PPC_CLASS_RANDOM },
    { "cia", 32, 0, PPC_CLASS_HELD },
    { "nia", 32, 0, PPC_CLASS_HELD },
    { "lr", 32, 0, PPC_CLASS_RANDOM },
    { "ctr", 32, 0, PPC_CLASS_RANDOM },
    { "msr", 32, 0, PPC_CLASS_HELD },
    { "srr0", 32, 0, PPC_CLASS_RANDOM },
    { "srr1", 32, 0, PPC_CLASS_RANDOM },
    { "dar", 32, 0, PPC_CLASS_RANDOM },
    { "dsisr", 32, 0, PPC_CLASS_RANDOM },
    { "sprg0", 32, 0, PPC_CLASS_RANDOM },
    { "sprg1", 32, 0, PPC_CLASS_RANDOM },
    { "sprg2", 32, 0, PPC_CLASS_RANDOM },
    { "sprg3", 32, 0, PPC_CLASS_RANDOM },
    { "dec", 32, 0, PPC_CLASS_HELD },
    { "rtcu", 32, 0, PPC_CLASS_HELD },
    { "rtcl", 32, 0, PPC_CLASS_HELD },
    { "sdr1", 32, 0, PPC_CLASS_HELD },
    { "ear", 32, 0, PPC_CLASS_HELD },
    { "sr0", 32, 0, PPC_CLASS_HELD },
    { "sr1", 32, 0, PPC_CLASS_HELD },
    { "sr2", 32, 0, PPC_CLASS_HELD },
    { "sr3", 32, 0, PPC_CLASS_HELD },
    { "sr4", 32, 0, PPC_CLASS_HELD },
    { "sr5", 32, 0, PPC_CLASS_HELD },
    { "sr6", 32, 0, PPC_CLASS_HELD },
    { "sr7", 32, 0, PPC_CLASS_HELD },
    { "sr8", 32, 0, PPC_CLASS_HELD },
    { "sr9", 32, 0, PPC_CLASS_HELD },
    { "sr10", 32, 0, PPC_CLASS_HELD },
    { "sr11", 32, 0, PPC_CLASS_HELD },
    { "sr12", 32, 0, PPC_CLASS_HELD },
    { "sr13", 32, 0, PPC_CLASS_HELD },
    { "sr14", 32, 0, PPC_CLASS_HELD },
    { "sr15", 32, 0, PPC_CLASS_HELD },
    { "batu0", 32, 0, PPC_CLASS_HELD },
    { "batu1", 32, 0, PPC_CLASS_HELD },
    { "batu2", 32, 0, PPC_CLASS_HELD },
    { "batu3", 32, 0, PPC_CLASS_HELD },
    { "batl0", 32, 0, PPC_CLASS_HELD },
    { "batl1", 32, 0, PPC_CLASS_HELD },
    { "batl2", 32, 0, PPC_CLASS_HELD },
    { "batl3", 32, 0, PPC_CLASS_HELD },
    { "mq", 32, 0, PPC_CLASS_RANDOM },
    { "hid0", 32, 0, PPC_CLASS_HELD },
    { "hid1", 32, 0, PPC_CLASS_HELD },
    { "iabr", 32, 0, PPC_CLASS_HELD },
    { "dabr", 32, 0, PPC_CLASS_HELD },
    { "pir", 32, 0, PPC_CLASS_HELD },
    { "reservation", 1, 0, PPC_CLASS_HELD },
};

/* Compile-time guard: the element count must match the §3.2 inventory
 * (32 GPR + 32 FPR + 8 CR + 5 XER + 23 FPSCR + 9 scalars + 4 SPRG + 3 timer
 * + 2 MMU scalars + 16 SR + 4 BATU + 4 BATL + 6 601-specific + reservation). */
typedef char ppc_elem_count_check[(PPC_NELEM == 149) ? 1 : -1];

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
