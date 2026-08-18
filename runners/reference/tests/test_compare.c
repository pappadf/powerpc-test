/* test_compare.c — the three output categories, and "first differing
 * element" ordering. */
#include <stdlib.h>
#include <string.h>

#include "../src/compare.h"
#include "../src/envelope.h"
#include "../src/vector.h"
#include "tap.h"

#define HDR "\"format\":\"1.0\"," \
            "\"provenance\":{\"mem_window\":{\"base\":\"0x00100000\"," \
            "\"size\":\"0x00010000\"}}"

/* add. r5,r3,r4 -> gpr5 = 0x0C, cr0 = GT; mq is written but undefined;
 * two bytes of memory are specified and two more are undefined. */
static const char *DOC =
    "{" HDR ",\"vectors\":[{\"name\":\"t\",\"opcode\":\"0x7CA32215\","
    "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x00001000\","
    "  \"gpr\":{\"3\":\"0x00000005\",\"4\":\"0x00000007\"}},"
    "\"final\":{\"nia\":\"0x00100004\",\"gpr\":{\"5\":\"0x0000000C\"},"
    "  \"cr\":{\"0\":\"0x4\"},"
    "  \"mem\":[{\"addr\":\"0x00100200\",\"bytes\":\"AABB\"}]},"
    "\"undefined\":[\"mq\",\"mem:0x00100300+2\"],"
    "\"exception\":null,\"flags\":{\"timing\":false}}]}";

typedef struct {
    ppc_vecfile *f;
    ppc_state    pre;
    ppc_state    post;
} fixture;

/* Builds pre, then post = the state a correct emulator would produce. */
static void fixture_init(fixture *fx)
{
    ppc_env_cfg cfg;
    char        err[512];
    size_t      i;

    fx->f = ppc_vecfile_parse(DOC, strlen(DOC), "t.json", err, sizeof(err));
    if (fx->f == NULL) {
        printf("  fixture load failed: %s\n", err);
        exit(1);
    }
    cfg.window = fx->f->prov.window;
    cfg.family = fx->f->prov.family;
    cfg.randomize = 1;
    cfg.mem_fill = 8;
    ppc_state_init(&fx->pre);
    ppc_envelope_build(&fx->pre, &fx->f->v[0], &cfg, 0x1234u);
    ppc_state_init(&fx->post);
    ppc_state_copy(&fx->post, &fx->pre);
    for (i = 0; i < PPC_NELEM; i++) {
        if (fx->f->v[0].fin_present[i]) {
            ppc_state_set(&fx->post, (int)i, fx->f->v[0].fin_value[i]);
        }
    }
    for (i = 0; i < fx->f->v[0].fin_mem.n; i++) {
        ppc_mem_write(&fx->post.mem, fx->f->v[0].fin_mem.r[i].addr,
                      fx->f->v[0].fin_mem.r[i].bytes,
                      fx->f->v[0].fin_mem.r[i].len);
    }
}

static void fixture_free(fixture *fx)
{
    ppc_state_free(&fx->pre);
    ppc_state_free(&fx->post);
    ppc_vecfile_free(fx->f);
}

static void expect_diff(fixture *fx, const char *elem, const char *category,
                        const char *expected, const char *observed)
{
    ppc_diff d;
    int      ok = ppc_compare(&fx->f->v[0], &fx->pre, &fx->post, &d);
    tap_checks++;
    if (ok) {
        tap_failed++;
        printf("  not ok: expected a difference at %s, got a pass\n", elem);
        return;
    }
    CHECK_STR(d.elem, elem);
    CHECK_STR(d.category, category);
    if (expected != NULL) {
        CHECK_STR(d.expected, expected);
    }
    if (observed != NULL) {
        CHECK_STR(d.observed, observed);
    }
}

static void test_pass(void)
{
    fixture  fx;
    ppc_diff d;

    fixture_init(&fx);
    CHECK(ppc_compare(&fx.f->v[0], &fx.pre, &fx.post, &d) == 1);
    CHECK(d.ok == 1);

    /* Category (b): an element listed as `undefined` may hold anything. */
    ppc_state_set(&fx.post, PPC_E_MQ, 0xDEADBEEFu);
    CHECK(ppc_compare(&fx.f->v[0], &fx.pre, &fx.post, &d) == 1);
    ppc_mem_write(&fx.post.mem, 0x00100300u,
                  (const unsigned char *)"\xFF\xEE", 2);
    CHECK(ppc_compare(&fx.f->v[0], &fx.pre, &fx.post, &d) == 1);
    /* ...but the byte just past the undefined range is still checked. */
    ppc_mem_write8(&fx.post.mem, 0x00100302u,
                   (unsigned char)(ppc_mem_read8(&fx.pre.mem, 0x00100302u)
                                   ^ 0xFFu));
    CHECK(ppc_compare(&fx.f->v[0], &fx.pre, &fx.post, &d) == 0);
    fixture_free(&fx);
}

static void test_specified_mismatch(void)
{
    fixture fx;
    fixture_init(&fx);
    ppc_state_set(&fx.post, PPC_E_GPR(5), 0x0000000Du);
    expect_diff(&fx, "gpr5", "specified", "0x0000000C", "0x0000000D");
    fixture_free(&fx);
}

static void test_unchanged_mismatch(void)
{
    fixture fx;
    fixture_init(&fx);
    /* gpr9 is unlisted: it was randomized, and must come back unchanged. */
    ppc_state_set(&fx.post, PPC_E_GPR(9),
                  ppc_state_get(&fx.pre, PPC_E_GPR(9)) ^ 1u);
    expect_diff(&fx, "gpr9", "unchanged", NULL, NULL);
    fixture_free(&fx);
}

static void test_ordering(void)
{
    fixture fx;
    fixture_init(&fx);
    /* Several differences at once: the report names the first in
     * DECISIONS.md §3.2 order, and registers come before memory. */
    ppc_state_set(&fx.post, PPC_E_LR, ppc_state_get(&fx.pre, PPC_E_LR) ^ 1u);
    ppc_state_set(&fx.post, PPC_E_GPR(9),
                  ppc_state_get(&fx.pre, PPC_E_GPR(9)) ^ 1u);
    ppc_state_set(&fx.post, PPC_E_FPR(2),
                  ppc_state_get(&fx.pre, PPC_E_FPR(2)) ^ 1u);
    ppc_mem_write8(&fx.post.mem, 0x00100400u,
                   (unsigned char)(ppc_mem_read8(&fx.pre.mem, 0x00100400u)
                                   ^ 0xFFu));
    expect_diff(&fx, "gpr9", "unchanged", NULL, NULL);

    ppc_state_set(&fx.post, PPC_E_GPR(9), ppc_state_get(&fx.pre, PPC_E_GPR(9)));
    expect_diff(&fx, "fpr2", "unchanged", NULL, NULL);

    ppc_state_set(&fx.post, PPC_E_FPR(2), ppc_state_get(&fx.pre, PPC_E_FPR(2)));
    expect_diff(&fx, "lr", "unchanged", NULL, NULL);

    ppc_state_set(&fx.post, PPC_E_LR, ppc_state_get(&fx.pre, PPC_E_LR));
    expect_diff(&fx, "mem:0x00100400+1", "unchanged", NULL, NULL);
    fixture_free(&fx);
}

static void test_memory_categories(void)
{
    fixture fx;

    /* Specified memory that the emulator did not write. */
    fixture_init(&fx);
    ppc_mem_write8(&fx.post.mem, 0x00100201u, 0x00);
    expect_diff(&fx, "mem:0x00100201+1", "specified", "0xBB", "0x00");
    fixture_free(&fx);

    /* A stray write into a page the vector never mentions — one the envelope
     * randomized, so the expected value is whatever it was scattered with. */
    fixture_init(&fx);
    ppc_mem_write8(&fx.post.mem, 0x00108000u,
                   (unsigned char)(ppc_mem_read8(&fx.pre.mem, 0x00108000u)
                                   ^ 0xFFu));
    expect_diff(&fx, "mem:0x00108000+1", "unchanged", NULL, NULL);
    fixture_free(&fx);

    /* Lowest address wins when several bytes differ. */
    fixture_init(&fx);
    ppc_mem_write8(&fx.post.mem, 0x00100500u,
                   (unsigned char)(ppc_mem_read8(&fx.pre.mem, 0x00100500u)
                                   ^ 0xFFu));
    ppc_mem_write8(&fx.post.mem, 0x00100450u,
                   (unsigned char)(ppc_mem_read8(&fx.pre.mem, 0x00100450u)
                                   ^ 0xFFu));
    expect_diff(&fx, "mem:0x00100450+1", "unchanged", NULL, NULL);
    fixture_free(&fx);

    /* The report also carries the total number of differing elements
     * (RUNNING.md §10). */
    fixture_init(&fx);
    {
        ppc_diff d;
        ppc_state_set(&fx.post, PPC_E_GPR(5), 0x0000000Du);
        ppc_state_set(&fx.post, PPC_E_LR,
                      ppc_state_get(&fx.pre, PPC_E_LR) ^ 1u);
        ppc_mem_write8(&fx.post.mem, 0x00100450u,
                       (unsigned char)(ppc_mem_read8(&fx.pre.mem, 0x00100450u)
                                       ^ 0xFFu));
        CHECK(ppc_compare(&fx.f->v[0], &fx.pre, &fx.post, &d) == 0);
        CHECK(d.ndiff == 3);
    }
    fixture_free(&fx);
}

static void test_opcode_placement(void)
{
    fixture fx;
    fixture_init(&fx);
    /* Decision D1: the runner writes the opcode at cia itself. */
    CHECK(ppc_mem_read8(&fx.pre.mem, 0x00100000u) == 0x7C);
    CHECK(ppc_mem_read8(&fx.pre.mem, 0x00100001u) == 0xA3);
    CHECK(ppc_mem_read8(&fx.pre.mem, 0x00100002u) == 0x22);
    CHECK(ppc_mem_read8(&fx.pre.mem, 0x00100003u) == 0x15);
    /* An emulator that corrupts the instruction stream is caught. */
    ppc_mem_write8(&fx.post.mem, 0x00100002u, 0x00);
    expect_diff(&fx, "mem:0x00100002+1", "unchanged", "0x22", "0x00");
    /* The opcode bytes are pinned, never randomized (RUNNING.md §3.4). */
    CHECK(ppc_envelope_byte_pinned(&fx.f->v[0], 0x00100000u));
    CHECK(ppc_envelope_byte_pinned(&fx.f->v[0], 0x00100003u));
    CHECK(!ppc_envelope_byte_pinned(&fx.f->v[0], 0x00100004u));
    fixture_free(&fx);
}

int main(void)
{
    test_pass();
    test_specified_mismatch();
    test_unchanged_mismatch();
    test_ordering();
    test_memory_categories();
    test_opcode_placement();
    TAP_DONE();
}
