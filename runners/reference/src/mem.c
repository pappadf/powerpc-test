#include "mem.h"
#include "util.h"

#include <stdlib.h>
#include <string.h>

static size_t bucket_of(uint32_t page_base)
{
    uint32_t h = page_base >> PPC_PAGE_SHIFT;
    h ^= h >> 13;
    h *= 0x9E3779B1u;
    h ^= h >> 15;
    return (size_t)(h % PPC_MEM_BUCKETS);
}

void ppc_mem_init(ppc_mem *m)
{
    memset(m, 0, sizeof(*m));
}

void ppc_mem_clear(ppc_mem *m)
{
    size_t i;
    for (i = 0; i < PPC_MEM_BUCKETS; i++) {
        ppc_page *p = m->bucket[i];
        while (p != NULL) {
            ppc_page *next = p->next;
            free(p);
            p = next;
        }
        m->bucket[i] = NULL;
    }
    m->npages = 0;
}

const ppc_page *ppc_mem_find_page(const ppc_mem *m, uint32_t page_base)
{
    const ppc_page *p;
    page_base &= ~PPC_PAGE_MASK;
    for (p = m->bucket[bucket_of(page_base)]; p != NULL; p = p->next) {
        if (p->base == page_base) {
            return p;
        }
    }
    return NULL;
}

static ppc_page *page_for_write(ppc_mem *m, uint32_t page_base)
{
    size_t    b;
    ppc_page *p;

    page_base &= ~PPC_PAGE_MASK;
    b = bucket_of(page_base);
    for (p = m->bucket[b]; p != NULL; p = p->next) {
        if (p->base == page_base) {
            return p;
        }
    }
    p = xcalloc(1, sizeof(*p));
    p->base = page_base;
    p->next = m->bucket[b];
    m->bucket[b] = p;
    m->npages++;
    return p;
}

void ppc_mem_copy(ppc_mem *dst, const ppc_mem *src)
{
    size_t i;
    ppc_mem_clear(dst);
    for (i = 0; i < PPC_MEM_BUCKETS; i++) {
        const ppc_page *p;
        for (p = src->bucket[i]; p != NULL; p = p->next) {
            ppc_page *q = page_for_write(dst, p->base);
            memcpy(q->b, p->b, PPC_PAGE_SIZE);
        }
    }
}

unsigned char ppc_mem_read8(const ppc_mem *m, uint32_t addr)
{
    const ppc_page *p = ppc_mem_find_page(m, addr & ~PPC_PAGE_MASK);
    if (p == NULL) {
        return 0;
    }
    return p->b[addr & PPC_PAGE_MASK];
}

void ppc_mem_write8(ppc_mem *m, uint32_t addr, unsigned char v)
{
    ppc_page *p = page_for_write(m, addr & ~PPC_PAGE_MASK);
    p->b[addr & PPC_PAGE_MASK] = v;
}

void ppc_mem_read(const ppc_mem *m, uint32_t addr, unsigned char *out, size_t n)
{
    size_t i;
    for (i = 0; i < n; i++) {
        out[i] = ppc_mem_read8(m, (uint32_t)(addr + i)); /* wraps at 2^32 */
    }
}

void ppc_mem_write(ppc_mem *m, uint32_t addr, const unsigned char *in, size_t n)
{
    size_t i;
    for (i = 0; i < n; i++) {
        ppc_mem_write8(m, (uint32_t)(addr + i), in[i]);
    }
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

size_t ppc_mem_page_union(const ppc_mem *a, const ppc_mem *b, uint32_t **out)
{
    size_t    total = (a ? a->npages : 0) + (b ? b->npages : 0);
    uint32_t *v;
    size_t    n = 0;
    size_t    i, w;
    const ppc_mem *srcs[2];

    if (total == 0) {
        *out = NULL;
        return 0;
    }
    v = xmalloc(total * sizeof(*v));
    srcs[0] = a;
    srcs[1] = b;
    for (i = 0; i < 2; i++) {
        size_t k;
        if (srcs[i] == NULL) {
            continue;
        }
        for (k = 0; k < PPC_MEM_BUCKETS; k++) {
            const ppc_page *p;
            for (p = srcs[i]->bucket[k]; p != NULL; p = p->next) {
                v[n++] = p->base;
            }
        }
    }
    qsort(v, n, sizeof(*v), cmp_u32);
    w = 0;
    for (i = 0; i < n; i++) {
        if (w == 0 || v[w - 1] != v[i]) {
            v[w++] = v[i];
        }
    }
    *out = v;
    return w;
}
