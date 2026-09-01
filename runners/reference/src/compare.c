#include "compare.h"
#include "util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const unsigned char zero_page[PPC_PAGE_SIZE] = { 0 };

static void report_byte(ppc_diff *d, uint32_t addr, unsigned char exp,
                        unsigned char obs, const char *category)
{
    d->ok = 0;
    snprintf(d->elem, sizeof(d->elem), "mem:0x%08lX+1", (unsigned long)addr);
    snprintf(d->expected, sizeof(d->expected), "0x%02X", exp);
    snprintf(d->observed, sizeof(d->observed), "0x%02X", obs);
    d->category = category;
}

static int range_overlaps_page(const ppc_ranges *rs, uint32_t page)
{
    size_t i;
    for (i = 0; i < rs->n; i++) {
        uint64_t j;
        for (j = 0; j < rs->r[i].len; j += PPC_PAGE_SIZE) {
            if ((uint32_t)((rs->r[i].addr + j) & ~PPC_PAGE_MASK) == page) {
                return 1;
            }
        }
        if (rs->r[i].len > 0 &&
            (uint32_t)((rs->r[i].addr + rs->r[i].len - 1) & ~PPC_PAGE_MASK)
                == page) {
            return 1;
        }
    }
    return 0;
}

static int cmp_u32(const void *a, const void *b)
{
    uint32_t x = *(const uint32_t *)a;
    uint32_t y = *(const uint32_t *)b;
    if (x < y) {
        return -1;
    }
    return (x > y) ? 1 : 0;
}

/* All pages that must be examined: every page either state has, plus every
 * page a `final.mem` entry names (it may specify bytes in a page neither
 * state materialised). */
static size_t pages_to_check(const ppc_vector *v, const ppc_state *pre,
                             const ppc_state *post, uint32_t **out)
{
    uint32_t *v1;
    size_t    n = ppc_mem_page_union(&pre->mem, &post->mem, &v1);
    size_t    extra = 0;
    size_t    i, w;

    for (i = 0; i < v->fin_mem.n; i++) {
        extra += (size_t)((v->fin_mem.r[i].len / PPC_PAGE_SIZE) + 2);
    }
    if (extra > 0) {
        v1 = xrealloc(v1, (n + extra) * sizeof(*v1));
        for (i = 0; i < v->fin_mem.n; i++) {
            uint64_t j;
            for (j = 0; j < v->fin_mem.r[i].len; j += PPC_PAGE_SIZE) {
                v1[n++] = (uint32_t)((v->fin_mem.r[i].addr + j) & ~PPC_PAGE_MASK);
            }
            if (v->fin_mem.r[i].len > 0) {
                v1[n++] = (uint32_t)((v->fin_mem.r[i].addr
                                      + v->fin_mem.r[i].len - 1)
                                     & ~PPC_PAGE_MASK);
            }
        }
        qsort(v1, n, sizeof(*v1), cmp_u32);
        w = 0;
        for (i = 0; i < n; i++) {
            if (w == 0 || v1[w - 1] != v1[i]) {
                v1[w++] = v1[i];
            }
        }
        n = w;
    }
    *out = v1;
    return n;
}

/* Second pass, run only after a failure: how many elements differ in total?
 * A single wrong condition bit and a wholesale divergence deserve different
 * reactions from whoever reads the report (RUNNING.md §10). */
static unsigned long count_differences(const ppc_vector *v,
                                       const ppc_state *pre,
                                       const ppc_state *post)
{
    unsigned long n = 0;
    int           id;
    uint32_t     *pages = NULL;
    size_t        npages, pi;

    for (id = 0; id < PPC_NELEM; id++) {
        uint64_t expect;
        if (v->undef[id] || !ppc_elem_active(id)) {
            continue;
        }
        expect = v->fin_present[id] ? v->fin_value[id] : pre->e[id];
        if (post->e[id] != expect) {
            n++;
        }
    }
    npages = pages_to_check(v, pre, post, &pages);
    for (pi = 0; pi < npages; pi++) {
        uint32_t             base = pages[pi];
        const ppc_page      *pp = ppc_mem_find_page(&pre->mem, base);
        const ppc_page      *qp = ppc_mem_find_page(&post->mem, base);
        const unsigned char *a = pp ? pp->b : zero_page;
        const unsigned char *b = qp ? qp->b : zero_page;
        unsigned             off;

        for (off = 0; off < PPC_PAGE_SIZE; off++) {
            uint32_t      addr = base + off;
            size_t        which;
            unsigned char expect;
            if (ppc_ranges_contain(&v->undef_mem, addr, NULL)) {
                continue;
            }
            if (ppc_ranges_contain(&v->fin_mem, addr, &which)) {
                expect = v->fin_mem.r[which].bytes[addr
                                                   - v->fin_mem.r[which].addr];
            } else {
                expect = a[off];
            }
            if (b[off] != expect) {
                n++;
            }
        }
    }
    free(pages);
    return n;
}

int ppc_compare(const ppc_vector *v, const ppc_state *pre,
                const ppc_state *post, ppc_diff *d)
{
    int       id;
    uint32_t *pages = NULL;
    size_t    npages, pi;

    d->ok = 1;
    d->elem[0] = '\0';
    d->expected[0] = '\0';
    d->observed[0] = '\0';
    d->category = "";
    d->ndiff = 0;

    /* Registers, in DECISIONS.md §3.2 order. */
    for (id = 0; id < PPC_NELEM; id++) {
        uint64_t    expect;
        const char *cat;
        if (v->undef[id] || !ppc_elem_active(id)) {
            continue; /* (b) undefined, or not this core's state at all */
        }
        if (v->fin_present[id]) {
            expect = v->fin_value[id];
            cat = "specified";
        } else {
            expect = pre->e[id];
            cat = "unchanged";
        }
        if (post->e[id] != expect) {
            d->ok = 0;
            snprintf(d->elem, sizeof(d->elem), "%s", ppc_elems[id].name);
            hex_format(d->expected, sizeof(d->expected), expect,
                       ppc_elems[id].bits);
            hex_format(d->observed, sizeof(d->observed), post->e[id],
                       ppc_elems[id].bits);
            d->category = cat;
            d->ndiff = count_differences(v, pre, post);
            return 0;
        }
    }

    /* Memory, by ascending address. */
    npages = pages_to_check(v, pre, post, &pages);
    for (pi = 0; pi < npages; pi++) {
        uint32_t             base = pages[pi];
        const ppc_page      *pp = ppc_mem_find_page(&pre->mem, base);
        const ppc_page      *qp = ppc_mem_find_page(&post->mem, base);
        const unsigned char *a = pp ? pp->b : zero_page;
        const unsigned char *b = qp ? qp->b : zero_page;
        unsigned             off;

        if (!range_overlaps_page(&v->fin_mem, base) &&
            !range_overlaps_page(&v->undef_mem, base)) {
            /* Nothing specified or undefined here: every byte must be
             * unchanged.  memcmp first — this is the common case. */
            if (memcmp(a, b, PPC_PAGE_SIZE) == 0) {
                continue;
            }
            for (off = 0; off < PPC_PAGE_SIZE; off++) {
                if (a[off] != b[off]) {
                    report_byte(d, base + off, a[off], b[off], "unchanged");
                    d->ndiff = count_differences(v, pre, post);
                    free(pages);
                    return 0;
                }
            }
            continue;
        }

        for (off = 0; off < PPC_PAGE_SIZE; off++) {
            uint32_t      addr = base + off;
            size_t        which;
            unsigned char expect;
            const char   *cat;

            if (ppc_ranges_contain(&v->undef_mem, addr, NULL)) {
                continue; /* category (b) */
            }
            if (ppc_ranges_contain(&v->fin_mem, addr, &which)) {
                expect = v->fin_mem.r[which].bytes[addr
                                                   - v->fin_mem.r[which].addr];
                cat = "specified";
            } else {
                expect = a[off];
                cat = "unchanged";
            }
            if (b[off] != expect) {
                report_byte(d, addr, expect, b[off], cat);
                d->ndiff = count_differences(v, pre, post);
                free(pages);
                return 0;
            }
        }
    }
    free(pages);
    return 1;
}
