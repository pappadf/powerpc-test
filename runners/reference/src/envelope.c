#include "envelope.h"
#include "rng.h"

#include <string.h>

/* Do the byte range [addr, addr+len) and the page based at `page_base`
 * intersect?  Ranges may wrap the 32-bit address space; work in offsets. */
static int range_hits_page(uint32_t addr, uint64_t len, uint32_t page_base)
{
    uint64_t i;
    if (len == 0) {
        return 0;
    }
    /* Ranges in vectors are small (bounded by MAX_MEM_ENTRY); a direct scan
     * of page boundaries is simplest and fast enough. */
    for (i = 0; i < len; i += PPC_PAGE_SIZE) {
        if ((uint32_t)((addr + i) & ~PPC_PAGE_MASK) == page_base) {
            return 1;
        }
    }
    return ((uint32_t)((addr + len - 1) & ~PPC_PAGE_MASK)) == page_base;
}

static int ranges_hit_page(const ppc_ranges *rs, uint32_t page_base)
{
    size_t i;
    for (i = 0; i < rs->n; i++) {
        if (range_hits_page(rs->r[i].addr, rs->r[i].len, page_base)) {
            return 1;
        }
    }
    return 0;
}

int ppc_envelope_page_touched(const ppc_vector *v, uint32_t page_base)
{
    size_t i;

    page_base &= ~PPC_PAGE_MASK;
    if (range_hits_page((uint32_t)v->init_value[PPC_E_CIA], 4, page_base)) {
        return 1;
    }
    if (ranges_hit_page(&v->init_mem, page_base) ||
        ranges_hit_page(&v->fin_mem, page_base) ||
        ranges_hit_page(&v->undef_mem, page_base)) {
        return 1;
    }
    for (i = 0; i < v->nacc; i++) {
        if (range_hits_page(v->acc[i].addr, v->acc[i].width, page_base)) {
            return 1;
        }
    }
    return 0;
}

int ppc_envelope_byte_pinned(const ppc_vector *v, uint32_t addr)
{
    uint32_t cia = (uint32_t)v->init_value[PPC_E_CIA];
    if ((uint32_t)(addr - cia) < 4u) {
        return 1; /* the opcode the runner placed (decision D1) */
    }
    return ppc_ranges_contain(&v->init_mem, addr, NULL);
}

static int in_window(const ppc_env_cfg *cfg, uint32_t addr)
{
    if (addr < cfg->window.base) {
        return 0;
    }
    return (uint64_t)(addr - cfg->window.base) < (uint64_t)cfg->window.size;
}

void ppc_envelope_build(ppc_state *st, const ppc_vector *v,
                        const ppc_env_cfg *cfg, uint64_t seed)
{
    ppc_rng  rng;
    int      id;
    size_t   i;
    uint32_t cia;
    unsigned char op[4];

    ppc_rng_seed(&rng, seed);

    /* 1-2. randomize the unpinned, freely-randomizable elements.  The loop
     * always consumes exactly one RNG draw per PPC_CLASS_RANDOM element, so
     * the stream position does not depend on which elements a vector pins:
     * two vectors with the same seed randomize the same way. */
    for (id = 0; id < PPC_NELEM; id++) {
        uint64_t r = 0;
        if (ppc_elems[id].cls != PPC_CLASS_RANDOM || !ppc_elem_active(id)) {
            continue;
        }
        if (cfg->randomize) {
            r = ppc_rng_next(&rng);
        }
        if (!v->init_present[id] && cfg->randomize) {
            ppc_state_set(st, id, r);
        }
    }

    /* 3. apply the vector's listed initial state. */
    for (id = 0; id < PPC_NELEM; id++) {
        if (v->init_present[id] && ppc_elem_active(id)) {
            ppc_state_set(st, id, v->init_value[id]);
        }
    }

    /* 4. nia defaults to cia: the instruction that executes is the one at
     * cia, and the Sail model selects it via the pre-step NIA. */
    if (!v->init_present[PPC_E_NIA]) {
        ppc_state_set(st, PPC_E_NIA, ppc_state_get(st, PPC_E_CIA));
    }

    /* 4b. recompute the DERIVED FPSCR summaries (RUNNING.md 3.2.1).
     *
     * VX and FEX are not stored state: MPC601UM Table 2-1 calls each "the
     * logical OR" of other FPSCR bits, says mtfsf/mtfsfi/mtfsb0/mtfsb1 cannot
     * set or clear them, and that neither is sticky.  Randomizing them
     * independently builds a state no 601 can be in -- VX = 0 with VXSNAN = 1
     * -- and then fails any implementation that derives them, on the
     * randomizer's choice rather than on its own behaviour.  So derive them
     * here, after everything else is in place. */
    {
        int vx = ppc_state_get(st, PPC_E_FPSCR_VXSNAN)
              || ppc_state_get(st, PPC_E_FPSCR_VXISI)
              || ppc_state_get(st, PPC_E_FPSCR_VXIDI)
              || ppc_state_get(st, PPC_E_FPSCR_VXZDZ)
              || ppc_state_get(st, PPC_E_FPSCR_VXIMZ)
              || ppc_state_get(st, PPC_E_FPSCR_VXVC)
              || ppc_state_get(st, PPC_E_FPSCR_VXCVI)
              /* On the post-601 cores VXSOFT and VXSQRT are implemented
               * sticky bits that VX summarizes like the rest (RUNNING.md
               * 3.2.1); on the 601 they are inactive elements the
               * randomizer never touched, so reading them adds nothing. */
              || (ppc_elem_active(PPC_E_FPSCR_VXSOFT)
                  && ppc_state_get(st, PPC_E_FPSCR_VXSOFT))
              || (ppc_elem_active(PPC_E_FPSCR_VXSQRT)
                  && ppc_state_get(st, PPC_E_FPSCR_VXSQRT));
        int fex = (vx && ppc_state_get(st, PPC_E_FPSCR_VE))
               || (ppc_state_get(st, PPC_E_FPSCR_OX) && ppc_state_get(st, PPC_E_FPSCR_OE))
               || (ppc_state_get(st, PPC_E_FPSCR_UX) && ppc_state_get(st, PPC_E_FPSCR_UE))
               || (ppc_state_get(st, PPC_E_FPSCR_ZX) && ppc_state_get(st, PPC_E_FPSCR_ZE))
               || (ppc_state_get(st, PPC_E_FPSCR_XX) && ppc_state_get(st, PPC_E_FPSCR_XE));
        ppc_state_set(st, PPC_E_FPSCR_VX, (uint64_t)(vx != 0));
        ppc_state_set(st, PPC_E_FPSCR_FEX, (uint64_t)(fex != 0));
    }

    /* 5. initial memory. */
    for (i = 0; i < v->init_mem.n; i++) {
        ppc_mem_write(&st->mem, v->init_mem.r[i].addr, v->init_mem.r[i].bytes,
                      v->init_mem.r[i].len);
    }

    /* 6. randomize window memory, per RUNNING.md §3.4 (core: byte-granular,
     * excluding initial.mem bytes and the opcode) or §3.5 (mmu:
     * page-granular, excluding every touched page). */
    if (cfg->randomize && cfg->mem_fill > 0 && cfg->window.size > 0) {
        uint64_t off;
        for (off = 0; off < (uint64_t)cfg->window.size; off += PPC_PAGE_SIZE) {
            uint32_t page = (uint32_t)((cfg->window.base + off)
                                       & ~PPC_PAGE_MASK);
            uint32_t lo = (page < cfg->window.base) ? cfg->window.base : page;
            uint32_t hi = page + PPC_PAGE_SIZE; /* exclusive, may wrap */
            uint32_t a;

            if (cfg->family == PPC_FAMILY_MMU &&
                ppc_envelope_page_touched(v, page)) {
                continue;
            }
            if (cfg->mem_fill == PPC_MEM_FILL_ALL) {
                for (a = lo; a != hi; a++) {
                    uint64_t r = ppc_rng_next(&rng);
                    if (!in_window(cfg, a) ||
                        ppc_envelope_byte_pinned(v, a)) {
                        continue;
                    }
                    ppc_mem_write8(&st->mem, a, (unsigned char)(r & 0xFFu));
                }
            } else {
                unsigned k;
                for (k = 0; k < cfg->mem_fill; k++) {
                    uint64_t r = ppc_rng_next(&rng);
                    uint32_t at = page + (uint32_t)((r >> 8) & PPC_PAGE_MASK);
                    if (!in_window(cfg, at) ||
                        ppc_envelope_byte_pinned(v, at)) {
                        continue;
                    }
                    ppc_mem_write8(&st->mem, at, (unsigned char)(r & 0xFFu));
                }
            }
        }
    }

    /* 7. decision D1: the runner places the opcode at cia itself.  Done last
     * so nothing above can overwrite it. */
    cia = (uint32_t)ppc_state_get(st, PPC_E_CIA);
    op[0] = (unsigned char)(v->opcode >> 24);
    op[1] = (unsigned char)(v->opcode >> 16);
    op[2] = (unsigned char)(v->opcode >> 8);
    op[3] = (unsigned char)(v->opcode);
    ppc_mem_write(&st->mem, cia, op, 4);
}
