/* test_random.c — the PRNG and the randomization envelope.
 *
 * Two properties matter, and both are normative-adjacent:
 *   1. a seed reproduces a run exactly (RUNNING.md §2: log the seed), and
 *   2. the envelope randomizes exactly the elements RUNNING.md permits.
 */
#include <stdlib.h>
#include <string.h>

#include "../src/envelope.h"
#include "../src/rng.h"
#include "../src/vector.h"
#include "tap.h"

#define HDR "\"format\":\"1.0\"," \
            "\"provenance\":{\"mem_window\":{\"base\":\"0x00100000\"," \
            "\"size\":\"0x00010000\"}}"

static const char *DOC =
    "{" HDR ",\"vectors\":[{\"name\":\"t\",\"opcode\":\"0x7CA32215\","
    "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x00001000\","
    "  \"gpr\":{\"3\":\"0x00000005\"},\"xer\":{\"ca\":\"0x1\"},"
    "  \"fpscr\":{\"rn\":\"0x2\"},\"cr\":{\"0\":\"0x4\"},"
    "  \"mem\":[{\"addr\":\"0x00101000\",\"bytes\":\"DEADBEEF\"}]},"
    "\"final\":{\"nia\":\"0x00100004\"},"
    "\"accesses\":[{\"kind\":\"read\",\"addr\":\"0x00102000\","
    "  \"width\":4}],"
    "\"undefined\":[],\"exception\":null,\"flags\":{\"timing\":false}}]}";

static void test_prng(void)
{
    ppc_rng a, b;
    int     i;
    int     differ = 0;

    ppc_rng_seed(&a, 12345);
    ppc_rng_seed(&b, 12345);
    for (i = 0; i < 1000; i++) {
        CHECK(ppc_rng_next(&a) == ppc_rng_next(&b));
    }
    ppc_rng_seed(&b, 12346);
    for (i = 0; i < 32; i++) {
        if (ppc_rng_next(&a) != ppc_rng_next(&b)) {
            differ++;
        }
    }
    CHECK(differ >= 30); /* neighbouring seeds must not correlate */

    /* Seed 0 must still produce a live stream (xoshiro's all-zero fixed
     * point is the classic bug here). */
    ppc_rng_seed(&a, 0);
    {
        uint64_t acc = 0;
        for (i = 0; i < 16; i++) {
            acc |= ppc_rng_next(&a);
        }
        CHECK(acc != 0);
    }

    /* ppc_rng_below stays in range. */
    ppc_rng_seed(&a, 7);
    for (i = 0; i < 1000; i++) {
        CHECK(ppc_rng_below(&a, 100) < 100);
    }
    CHECK(ppc_rng_below(&a, 0) == 0);
    CHECK(ppc_rng_below(&a, 1) == 0);
}

static ppc_vecfile *load(void)
{
    char         err[512];
    ppc_vecfile *f = ppc_vecfile_parse(DOC, strlen(DOC), "r.json", err,
                                       sizeof(err));
    if (f == NULL) {
        printf("  load failed: %s\n", err);
        exit(1);
    }
    return f;
}

static void build(ppc_state *s, const ppc_vecfile *f, uint64_t seed,
                  int randomize, unsigned fill)
{
    ppc_env_cfg cfg;
    cfg.window = f->prov.window;
    cfg.family = f->prov.family;
    cfg.randomize = randomize;
    cfg.mem_fill = fill;
    ppc_state_init(s);
    ppc_envelope_build(s, &f->v[0], &cfg, seed);
}

static int states_equal(const ppc_state *a, const ppc_state *b)
{
    uint32_t *pages;
    size_t    n, i;
    int       eq = (memcmp(a->e, b->e, sizeof(a->e)) == 0);

    n = ppc_mem_page_union(&a->mem, &b->mem, &pages);
    for (i = 0; i < n && eq; i++) {
        const ppc_page *p = ppc_mem_find_page(&a->mem, pages[i]);
        const ppc_page *q = ppc_mem_find_page(&b->mem, pages[i]);
        static const unsigned char zeros[PPC_PAGE_SIZE] = { 0 };
        if (memcmp(p ? p->b : zeros, q ? q->b : zeros, PPC_PAGE_SIZE) != 0) {
            eq = 0;
        }
    }
    free(pages);
    return eq;
}

static void test_determinism(void)
{
    ppc_vecfile *f = load();
    ppc_state    a, b, c;

    build(&a, f, 0xC0FFEEu, 1, 32);
    build(&b, f, 0xC0FFEEu, 1, 32);
    CHECK(states_equal(&a, &b));

    build(&c, f, 0xC0FFEFu, 1, 32);
    CHECK(!states_equal(&a, &c));

    ppc_state_free(&a);
    ppc_state_free(&b);
    ppc_state_free(&c);
    ppc_vecfile_free(f);
}

static void test_envelope_membership(void)
{
    ppc_vecfile *f = load();
    ppc_state    a, b;
    int          id;
    int          random_seen = 0;

    /* Two different seeds: HELD elements must be identical in both, and the
     * elements the vector pins must hold the pinned value in both. */
    build(&a, f, 1, 1, 32);
    build(&b, f, 999999, 1, 32);

    for (id = 0; id < PPC_NELEM; id++) {
        if (f->v[0].init_present[id]) {
            CHECK(a.e[id] == f->v[0].init_value[id]);
            CHECK(b.e[id] == f->v[0].init_value[id]);
            continue;
        }
        if (ppc_elems[id].cls == PPC_CLASS_HELD) {
            /* Never randomized: zero, or nia's default of cia. */
            if (id == PPC_E_NIA) {
                CHECK(a.e[id] == a.e[PPC_E_CIA]);
                CHECK(b.e[id] == b.e[PPC_E_CIA]);
            } else {
                CHECK(a.e[id] == 0);
                CHECK(b.e[id] == 0);
            }
        } else if (a.e[id] != b.e[id]) {
            random_seen++;
        }
    }
    /* Almost every unpinned randomizable element should differ between two
     * unrelated seeds; 1-bit fields will collide about half the time. */
    CHECK(random_seen > 60);

    /* Pinned sub-fields stay pinned while their siblings vary. */
    CHECK(a.e[PPC_E_XER_CA] == 1 && b.e[PPC_E_XER_CA] == 1);
    CHECK(a.e[PPC_E_FPSCR_RN] == 2 && b.e[PPC_E_FPSCR_RN] == 2);
    CHECK(a.e[PPC_E_CR(0)] == 4 && b.e[PPC_E_CR(0)] == 4);

    ppc_state_free(&a);
    ppc_state_free(&b);
    ppc_vecfile_free(f);
}

static void test_memory_envelope(void)
{
    ppc_vecfile *f = load();
    ppc_state    a, b;
    uint32_t     off;
    int          filled_pages = 0;
    int          differing_bytes = 0;

    build(&a, f, 11, 1, 64);
    build(&b, f, 22, 1, 64);

    /* RUNNING.md §3.4 — the core family excludes exactly two things from
     * memory randomization: bytes covered by initial.mem, and the four
     * opcode bytes at cia.  Everything else in the window is fair game. */
    CHECK(ppc_envelope_byte_pinned(&f->v[0], 0x00100000u));
    CHECK(ppc_envelope_byte_pinned(&f->v[0], 0x00100003u));
    CHECK(!ppc_envelope_byte_pinned(&f->v[0], 0x00100004u));
    CHECK(ppc_envelope_byte_pinned(&f->v[0], 0x00101000u));
    CHECK(ppc_envelope_byte_pinned(&f->v[0], 0x00101003u));
    CHECK(!ppc_envelope_byte_pinned(&f->v[0], 0x00101004u));

    /* Pinned bytes hold exactly what the vector and decision D1 put there,
     * under every seed. */
    CHECK(ppc_mem_read8(&a.mem, 0x00100000u) == 0x7C);
    CHECK(ppc_mem_read8(&b.mem, 0x00100000u) == 0x7C);
    CHECK(ppc_mem_read8(&a.mem, 0x00101000u) == 0xDE);
    CHECK(ppc_mem_read8(&a.mem, 0x00101003u) == 0xEF);
    CHECK(ppc_mem_read8(&b.mem, 0x00101000u) == 0xDE);
    CHECK(ppc_mem_read8(&b.mem, 0x00101003u) == 0xEF);

    /* Unpinned window bytes differ between seeds. */
    for (off = 0; off < 0x10000u; off++) {
        uint32_t at = 0x00100000u + off;
        if (ppc_envelope_byte_pinned(&f->v[0], at)) {
            continue;
        }
        if (ppc_mem_read8(&a.mem, at) != ppc_mem_read8(&b.mem, at)) {
            differing_bytes++;
        }
    }
    CHECK(differing_bytes > 100);

    for (off = 0; off < 0x10000u; off += PPC_PAGE_SIZE) {
        const ppc_page *pa = ppc_mem_find_page(&a.mem, 0x00100000u + off);
        const ppc_page *pb = ppc_mem_find_page(&b.mem, 0x00100000u + off);
        if (pa != NULL && pb != NULL &&
            memcmp(pa->b, pb->b, PPC_PAGE_SIZE) != 0) {
            filled_pages++;
        }
    }
    CHECK(filled_pages >= 10);

    /* Nothing outside the window is ever touched. */
    CHECK(ppc_mem_find_page(&a.mem, 0x00000000u) == NULL);
    CHECK(ppc_mem_find_page(&a.mem, 0x00110000u) == NULL);
    CHECK(ppc_mem_find_page(&a.mem, 0xFFFFF000u) == NULL);

    ppc_state_free(&a);
    ppc_state_free(&b);
    ppc_vecfile_free(f);
}

/* RUNNING.md §3.5: the mmu family excludes whole touched pages, not
 * individual bytes, because a page-table walk may read anywhere in a page
 * the vector cares about. */
static void test_mmu_memory_envelope(void)
{
    ppc_vecfile *f = load();
    ppc_state    a, b;
    ppc_env_cfg  cfg;
    uint32_t     off;
    int          differing = 0;

    CHECK(ppc_envelope_page_touched(&f->v[0], 0x00100000u)); /* cia         */
    CHECK(ppc_envelope_page_touched(&f->v[0], 0x00101000u)); /* initial.mem */
    CHECK(ppc_envelope_page_touched(&f->v[0], 0x00102000u)); /* accesses    */
    CHECK(!ppc_envelope_page_touched(&f->v[0], 0x00103000u));

    cfg.window = f->prov.window;
    cfg.family = PPC_FAMILY_MMU;
    cfg.randomize = 1;
    cfg.mem_fill = 64;
    ppc_state_init(&a);
    ppc_envelope_build(&a, &f->v[0], &cfg, 11);
    ppc_state_init(&b);
    ppc_envelope_build(&b, &f->v[0], &cfg, 22);

    /* Every byte of a touched page is identical under both seeds. */
    for (off = 0; off < PPC_PAGE_SIZE; off++) {
        if (ppc_mem_read8(&a.mem, 0x00101000u + off) !=
            ppc_mem_read8(&b.mem, 0x00101000u + off)) {
            differing++;
        }
        if (ppc_mem_read8(&a.mem, 0x00102000u + off) !=
            ppc_mem_read8(&b.mem, 0x00102000u + off)) {
            differing++;
        }
    }
    CHECK(differing == 0);
    CHECK(ppc_mem_read8(&a.mem, 0x00101004u) == 0x00);

    /* Untouched pages are still randomized. */
    differing = 0;
    for (off = 0; off < PPC_PAGE_SIZE; off++) {
        if (ppc_mem_read8(&a.mem, 0x00105000u + off) !=
            ppc_mem_read8(&b.mem, 0x00105000u + off)) {
            differing++;
        }
    }
    CHECK(differing > 10);

    ppc_state_free(&a);
    ppc_state_free(&b);
    ppc_vecfile_free(f);
}

static void test_no_randomize(void)
{
    ppc_vecfile *f = load();
    ppc_state    a;
    int          id;

    build(&a, f, 5, 0, 32);
    for (id = 0; id < PPC_NELEM; id++) {
        if (!f->v[0].init_present[id] && id != PPC_E_NIA) {
            CHECK(a.e[id] == 0);
        }
    }
    CHECK(ppc_mem_find_page(&a.mem, 0x00105000u) == NULL);
    /* The opcode is still placed: that is not randomization (decision D1). */
    CHECK(ppc_mem_read8(&a.mem, 0x00100000u) == 0x7C);
    ppc_state_free(&a);
    ppc_vecfile_free(f);
}

int main(void)
{
    test_prng();
    test_determinism();
    test_envelope_membership();
    test_memory_envelope();
    test_mmu_memory_envelope();
    test_no_randomize();
    TAP_DONE();
}
