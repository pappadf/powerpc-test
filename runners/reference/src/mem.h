/* mem.h — sparse 32-bit physical memory.
 *
 * Vectors address flat physical memory (translation is off for core tiers,
 * the translation-off rule for core vectors in spec/RUNNING.md) and touch only a handful of pages inside the 64 KiB test window
 * (DECISIONS.md §5), so memory is stored as a hash table of 4 KiB pages.
 * Absent pages read as zero; writing anywhere materialises a page.
 */
#ifndef PPCTEST_MEM_H
#define PPCTEST_MEM_H

#include <stddef.h>
#include <stdint.h>

#define PPC_PAGE_SHIFT   12
#define PPC_PAGE_SIZE    (1u << PPC_PAGE_SHIFT)
#define PPC_PAGE_MASK    (PPC_PAGE_SIZE - 1u)
#define PPC_MEM_BUCKETS  64

typedef struct ppc_page {
    struct ppc_page *next;
    uint32_t         base; /* page-aligned */
    unsigned char    b[PPC_PAGE_SIZE];
} ppc_page;

typedef struct {
    ppc_page *bucket[PPC_MEM_BUCKETS];
    size_t    npages;
} ppc_mem;

void ppc_mem_init(ppc_mem *m);
void ppc_mem_clear(ppc_mem *m);            /* free all pages, keep usable */
void ppc_mem_copy(ppc_mem *dst, const ppc_mem *src); /* dst is cleared first */

unsigned char ppc_mem_read8(const ppc_mem *m, uint32_t addr);
void          ppc_mem_write8(ppc_mem *m, uint32_t addr, unsigned char v);
void          ppc_mem_read(const ppc_mem *m, uint32_t addr, unsigned char *out, size_t n);
void          ppc_mem_write(ppc_mem *m, uint32_t addr, const unsigned char *in, size_t n);

/* Page lookup without materialising.  Returns NULL if absent. */
const ppc_page *ppc_mem_find_page(const ppc_mem *m, uint32_t page_base);

/* Sorted, de-duplicated list of page bases present in `a` or `b` (either may
 * be NULL).  Caller frees *out.  Returns the count. */
size_t ppc_mem_page_union(const ppc_mem *a, const ppc_mem *b, uint32_t **out);

#endif /* PPCTEST_MEM_H */
