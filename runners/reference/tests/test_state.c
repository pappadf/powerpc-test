/* test_state.c — the element table, hex round-trips, and the named-field bit
 * packing for every CR, XER and FPSCR field (DECISIONS.md §3.3, §3.4). */
#include <stdlib.h>
#include <string.h>

#include "../src/rng.h"
#include "../src/state.h"
#include "../src/util.h"
#include "tap.h"

/* Per-core element counts. The table is the union of all five cores; what
 * each core actually has is the set ppc_elem_active() admits. These numbers
 * are the same ones generator/core/state.py and spec/validate.py derive, and
 * a mismatch between the three is exactly the drift this checks for. */
static void test_core_membership(void)
{
    static const struct { ppc_core core; const char *name; int n; } expect[] = {
        { PPC_CORE_P601,  "p601",  149 },
        { PPC_CORE_P603,  "p603",  164 },
        { PPC_CORE_P604,  "p604",  163 },
        { PPC_CORE_P604E, "p604e", 167 },
        { PPC_CORE_P750,  "p750",  170 },
    };
    ppc_core saved = ppc_active_core();
    size_t k;
    int i;

    for (k = 0; k < sizeof expect / sizeof expect[0]; k++) {
        int n = 0;
        ppc_set_active_core(expect[k].core);
        for (i = 0; i < PPC_NELEM; i++) {
            if (ppc_elem_active(i)) {
                n++;
            }
        }
        if (n != expect[k].n) {
            tap_failed++;
            printf("  not ok: %s has %d active elements, expected %d\n",
                   expect[k].name, n, expect[k].n);
        }
        tap_checks++;
        CHECK(ppc_core_by_name(expect[k].name) == expect[k].core);
        CHECK_STR(ppc_core_name(expect[k].core), expect[k].name);
    }

    /* The discriminating registers, each present on exactly the cores that
     * have it -- these are what a wrong mask would get wrong quietly. */
    ppc_set_active_core(PPC_CORE_P601);
    CHECK(ppc_elem_active(PPC_E_MQ));          /* POWER holdover, 601 only  */
    CHECK(!ppc_elem_active(PPC_E_TBU));        /* the 601 has no time base  */
    CHECK(!ppc_elem_active(PPC_E_IBATU(0)));   /* its BAT array is unified  */
    ppc_set_active_core(PPC_CORE_P603);
    CHECK(!ppc_elem_active(PPC_E_MQ));
    CHECK(ppc_elem_active(PPC_E_DMISS));       /* software table search     */
    CHECK(!ppc_elem_active(PPC_E_DABR));       /* the 603 has no DABR       */
    ppc_set_active_core(PPC_CORE_P604);
    CHECK(ppc_elem_active(PPC_E_SDA));
    CHECK(!ppc_elem_active(PPC_E_HID1));       /* the 604 has no HID1       */
    ppc_set_active_core(PPC_CORE_P750);
    CHECK(ppc_elem_active(PPC_E_L2CR));
    CHECK(!ppc_elem_active(PPC_E_SDA));        /* the 750 has no SDA        */
    CHECK(!ppc_elem_active(PPC_E_PIR));        /* nor a PIR                 */

    /* An unknown name is rejected rather than defaulted. */
    CHECK(ppc_core_by_name("p999") == (ppc_core)0);
    CHECK(ppc_core_by_name(NULL) == (ppc_core)0);

    ppc_set_active_core(saved);
}

static void test_table(void)
{
    int i, j;

    /* The union: the 601's 149 plus the post-601 cores' own state. */
    CHECK(PPC_NELEM == 149 + 41);

    /* Names are unique and look up to themselves. */
    for (i = 0; i < PPC_NELEM; i++) {
        CHECK(ppc_elems[i].name != NULL && ppc_elems[i].name[0] != '\0');
        CHECK(ppc_elem_by_name(ppc_elems[i].name) == i);
        CHECK(ppc_elems[i].bits >= 1 && ppc_elems[i].bits <= 64);
    }
    for (i = 0; i < PPC_NELEM; i++) {
        for (j = i + 1; j < PPC_NELEM; j++) {
            if (strcmp(ppc_elems[i].name, ppc_elems[j].name) == 0) {
                tap_failed++;
                printf("  not ok: duplicate element name %s\n",
                       ppc_elems[i].name);
            }
            tap_checks++;
        }
    }

    /* Spot-check the DECISIONS.md §3.2 ordering and naming. */
    CHECK_STR(ppc_elems[PPC_E_GPR(0)].name, "gpr0");
    CHECK_STR(ppc_elems[PPC_E_GPR(31)].name, "gpr31");
    CHECK_STR(ppc_elems[PPC_E_FPR(0)].name, "fpr0");
    CHECK_STR(ppc_elems[PPC_E_CR(7)].name, "cr7");
    CHECK_STR(ppc_elems[PPC_E_XER_CMPB].name, "xer.cmpb");
    CHECK_STR(ppc_elems[PPC_E_FPSCR_FPRF].name, "fpscr.fprf");
    CHECK_STR(ppc_elems[PPC_E_SR(15)].name, "sr15");
    CHECK_STR(ppc_elems[PPC_E_BATL(3)].name, "batl3");
    CHECK_STR(ppc_elems[PPC_E_RESERVATION].name, "reservation");
    CHECK(PPC_E_RESERVATION == PPC_NELEM - 1);
    CHECK(ppc_elem_by_name("fpscr.fpcc") == -1); /* fprf[3:0], not a field */
    CHECK(ppc_elem_by_name("gpr32") == -1);
    CHECK(ppc_elem_by_name("") == -1);
    CHECK(ppc_elem_by_name(NULL) == -1);

    /* Widths. */
    CHECK(ppc_elems[PPC_E_FPR(0)].bits == 64);
    CHECK(ppc_elems[PPC_E_GPR(0)].bits == 32);
    CHECK(ppc_elems[PPC_E_CR(0)].bits == 4);
    CHECK(ppc_elems[PPC_E_XER_SO].bits == 1);
    CHECK(ppc_elems[PPC_E_XER_CMPB].bits == 8);
    CHECK(ppc_elems[PPC_E_XER_BC].bits == 7);
    CHECK(ppc_elems[PPC_E_FPSCR_FPRF].bits == 5);
    CHECK(ppc_elems[PPC_E_FPSCR_RN].bits == 2);
    CHECK(ppc_elems[PPC_E_RESERVATION].bits == 1);

    /* Randomization classes (RUNNING.md §2). */
    CHECK(ppc_elems[PPC_E_GPR(9)].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_FPR(9)].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_CR(3)].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_LR].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_CTR].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_MQ].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_SPRG(2)].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_SRR0].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_DAR].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_DSISR].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_XER_CA].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_FPSCR_RN].cls == PPC_CLASS_RANDOM);
    CHECK(ppc_elems[PPC_E_MSR].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_CIA].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_NIA].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_SDR1].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_EAR].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_SR(0)].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_BATU(0)].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_HID0].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_IABR].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_DABR].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_DEC].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_RTCU].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_PIR].cls == PPC_CLASS_HELD);
    CHECK(ppc_elems[PPC_E_RESERVATION].cls == PPC_CLASS_HELD);
}

static void test_hex(void)
{
    char     buf[32];
    uint64_t v;

    hex_format(buf, sizeof(buf), 0xCu, 32);
    CHECK_STR(buf, "0x0000000C");
    hex_format(buf, sizeof(buf), 0x4u, 4);
    CHECK_STR(buf, "0x4");
    hex_format(buf, sizeof(buf), 1u, 1);
    CHECK_STR(buf, "0x1");
    hex_format(buf, sizeof(buf), 0x1Fu, 5);
    CHECK_STR(buf, "0x1F");
    hex_format(buf, sizeof(buf), 0x7Fu, 7);
    CHECK_STR(buf, "0x7F");
    hex_format(buf, sizeof(buf), 0x0123456789ABCDEFULL, 64);
    CHECK_STR(buf, "0x0123456789ABCDEF");

    CHECK(hex_parse_uint("0x0000000C", 32, &v) == 0 && v == 12);
    CHECK(hex_parse_uint("0xc", 32, &v) == 0 && v == 12);
    CHECK(hex_parse_uint("0x0000_000C", 32, &v) == 0 && v == 12); /* tolerated */
    CHECK(hex_parse_uint("0xFFFFFFFFFFFFFFFF", 64, &v) == 0
          && v == ~(uint64_t)0);
    CHECK(hex_parse_uint("0x100000000", 32, &v) == -1); /* too wide */
    CHECK(hex_parse_uint("0x", 32, &v) == -1);
    CHECK(hex_parse_uint("12", 32, &v) == -1);          /* prefix required */
    CHECK(hex_parse_uint("0xZ", 32, &v) == -1);
    CHECK(hex_parse_uint("0x12345678901234567", 64, &v) == -1);
    CHECK(hex_parse_uint(NULL, 32, &v) == -1);

    /* Round-trip every element width. */
    {
        int      i;
        ppc_rng  r;
        ppc_rng_seed(&r, 99);
        for (i = 0; i < PPC_NELEM; i++) {
            uint64_t x = ppc_rng_next(&r) & ppc_elem_mask(ppc_elems[i].bits);
            uint64_t y = 0;
            hex_format(buf, sizeof(buf), x, ppc_elems[i].bits);
            CHECK(hex_parse_uint(buf, ppc_elems[i].bits, &y) == 0 && y == x);
        }
    }
}

static void test_hex_bytes(void)
{
    unsigned char *b = NULL;
    size_t         n = 0;
    char          *s;

    CHECK(hex_parse_bytes("DEADBEEF", &b, &n) == 0 && n == 4);
    CHECK(b != NULL && b[0] == 0xDE && b[1] == 0xAD && b[2] == 0xBE
          && b[3] == 0xEF);
    s = hex_format_bytes(b, n);
    CHECK_STR(s, "DEADBEEF");
    free(s);
    free(b);
    b = NULL;

    CHECK(hex_parse_bytes("deadbeef", &b, &n) == 0 && n == 4 && b[0] == 0xDE);
    free(b);
    b = NULL;
    CHECK(hex_parse_bytes("", &b, &n) == 0 && n == 0 && b == NULL);
    CHECK(hex_parse_bytes("ABC", &b, &n) == -1);   /* odd length */
    CHECK(hex_parse_bytes("0xAB", &b, &n) == -1);  /* no prefix allowed */
    CHECK(hex_parse_bytes("GG", &b, &n) == -1);
}

/* Every named field, one at a time: setting it to all-ones must produce
 * exactly the bits DECISIONS.md gives it, and unpacking that word must
 * recover exactly that field. */
static void test_field_packing(void)
{
    struct {
        int      first, last;
        uint32_t (*pack)(const ppc_state *);
        void     (*unpack)(ppc_state *, uint32_t);
        const char *what;
    } groups[] = {
        { PPC_E_CR0, PPC_E_CR0 + 7, ppc_cr_pack, ppc_cr_unpack, "cr" },
        { PPC_E_XER_FIRST, PPC_E_XER_LAST, ppc_xer_pack, ppc_xer_unpack, "xer" },
        { PPC_E_FPSCR_FIRST, PPC_E_FPSCR_LAST, ppc_fpscr_pack,
          ppc_fpscr_unpack, "fpscr" }
    };
    size_t g;

    for (g = 0; g < sizeof(groups) / sizeof(groups[0]); g++) {
        uint32_t all = 0;
        int      id;

        for (id = groups[g].first; id <= groups[g].last; id++) {
            ppc_state s;
            uint32_t  w, expect;
            int       other;

            ppc_state_init(&s);
            ppc_state_set(&s, id, ~(uint64_t)0);
            w = groups[g].pack(&s);
            expect = (uint32_t)(ppc_elem_mask(ppc_elems[id].bits)
                                << ppc_elems[id].pos);
            if (w != expect) {
                tap_failed++;
                printf("  not ok: %s pack: 0x%08lX != 0x%08lX\n",
                       ppc_elems[id].name, (unsigned long)w,
                       (unsigned long)expect);
            }
            tap_checks++;
            all |= expect;

            /* Unpacking that word must set only this field. */
            ppc_state_init(&s);
            groups[g].unpack(&s, expect);
            CHECK(ppc_state_get(&s, id)
                  == ppc_elem_mask(ppc_elems[id].bits));
            for (other = groups[g].first; other <= groups[g].last; other++) {
                if (other != id) {
                    CHECK(ppc_state_get(&s, other) == 0);
                }
            }
            ppc_state_free(&s);
        }

        /* Round-trip: pack(unpack(w)) == w & (union of field masks), and
         * reserved bits are dropped in both directions. */
        {
            ppc_state s;
            ppc_rng   r;
            int       i;
            ppc_rng_seed(&r, 4242 + (uint64_t)g);
            for (i = 0; i < 256; i++) {
                uint32_t w = (uint32_t)ppc_rng_next(&r);
                ppc_state_init(&s);
                groups[g].unpack(&s, w);
                CHECK(groups[g].pack(&s) == (w & all));
                ppc_state_free(&s);
            }
        }
    }

    /* The exact bit positions the tables give. */
    {
        ppc_state s;
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_CR(0), 0xF);
        CHECK(ppc_cr_pack(&s) == 0xF0000000u);
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_CR(7), 0xF);
        CHECK(ppc_cr_pack(&s) == 0x0000000Fu);
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_XER_SO, 1);
        CHECK(ppc_xer_pack(&s) == 0x80000000u);
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_XER_CA, 1);
        CHECK(ppc_xer_pack(&s) == 0x20000000u);
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_XER_CMPB, 0xFF);
        CHECK(ppc_xer_pack(&s) == 0x0000FF00u);
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_XER_BC, 0x7F);
        CHECK(ppc_xer_pack(&s) == 0x0000007Fu);
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_FPSCR_FX, 1);
        CHECK(ppc_fpscr_pack(&s) == 0x80000000u);
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_FPSCR_FPRF, 0x1F);
        CHECK(ppc_fpscr_pack(&s) == 0x0001F000u); /* sail bits 16..12 */
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_FPSCR_VXCVI, 1);
        CHECK(ppc_fpscr_pack(&s) == 0x00000100u); /* sail bit 8 */
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_FPSCR_RN, 3);
        CHECK(ppc_fpscr_pack(&s) == 0x00000003u);
        /* VXSOFT (10), VXSQRT (9) and NI (2) are fields now -- they exist
         * on the post-601 cores (FORMAT.md 3.3) and round-trip; whether a
         * given core lists them is ppc_elem_active's business.  Sail bit 11
         * (manual bit 20) is reserved on every core, has no field, and is
         * dropped. */
        ppc_state_init(&s);
        ppc_fpscr_unpack(&s, 0xFFFFFFFFu);
        CHECK((ppc_fpscr_pack(&s) & 0x00000604u) == 0x00000604u);
        CHECK((ppc_fpscr_pack(&s) & 0x00000800u) == 0);
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_FPSCR_VXSOFT, 1);
        CHECK(ppc_fpscr_pack(&s) == 0x00000400u); /* sail bit 10 */
        ppc_state_init(&s);
        ppc_state_set(&s, PPC_E_FPSCR_NI, 1);
        CHECK(ppc_fpscr_pack(&s) == 0x00000004u); /* sail bit 2 */
        ppc_state_free(&s);
    }
}

static void test_state_ops(void)
{
    ppc_state a, b;

    ppc_state_init(&a);
    ppc_state_set(&a, PPC_E_GPR(3), 0x123456789ABCDEF0ULL); /* masked to 32 */
    CHECK(ppc_state_get(&a, PPC_E_GPR(3)) == 0x9ABCDEF0u);
    ppc_state_set(&a, PPC_E_FPR(3), 0x123456789ABCDEF0ULL);
    CHECK(ppc_state_get(&a, PPC_E_FPR(3)) == 0x123456789ABCDEF0ULL);
    ppc_state_set(&a, PPC_E_CR(2), 0xFF);
    CHECK(ppc_state_get(&a, PPC_E_CR(2)) == 0xF);
    ppc_state_set(&a, -1, 5);          /* out of range: ignored */
    ppc_state_set(&a, PPC_NELEM, 5);
    CHECK(ppc_state_get(&a, -1) == 0);
    CHECK(ppc_state_get(&a, PPC_NELEM) == 0);

    ppc_mem_write8(&a.mem, 0x00100000u, 0xAB);
    ppc_state_init(&b);
    ppc_state_copy(&b, &a);
    CHECK(ppc_state_get(&b, PPC_E_FPR(3)) == 0x123456789ABCDEF0ULL);
    CHECK(ppc_mem_read8(&b.mem, 0x00100000u) == 0xAB);
    ppc_mem_write8(&b.mem, 0x00100000u, 0xCD);
    CHECK(ppc_mem_read8(&a.mem, 0x00100000u) == 0xAB); /* deep copy */
    ppc_state_free(&a);
    ppc_state_free(&b);
}

static void test_mem(void)
{
    ppc_mem        m;
    unsigned char  buf[8];
    uint32_t      *pages;
    size_t         n;

    ppc_mem_init(&m);
    CHECK(ppc_mem_read8(&m, 0x12345678u) == 0); /* absent reads as zero */
    ppc_mem_write(&m, 0x00100FFEu, (const unsigned char *)"\x01\x02\x03\x04", 4);
    CHECK(m.npages == 2); /* the write crosses a page boundary */
    ppc_mem_read(&m, 0x00100FFEu, buf, 4);
    CHECK(buf[0] == 1 && buf[1] == 2 && buf[2] == 3 && buf[3] == 4);
    CHECK(ppc_mem_find_page(&m, 0x00100000u) != NULL);
    CHECK(ppc_mem_find_page(&m, 0x00102000u) == NULL);

    /* Wrap at the top of the address space. */
    ppc_mem_write(&m, 0xFFFFFFFEu, (const unsigned char *)"\xAA\xBB\xCC\xDD", 4);
    CHECK(ppc_mem_read8(&m, 0xFFFFFFFFu) == 0xBB);
    CHECK(ppc_mem_read8(&m, 0x00000000u) == 0xCC);

    n = ppc_mem_page_union(&m, NULL, &pages);
    CHECK(n == m.npages);
    {
        size_t i;
        for (i = 1; i < n; i++) {
            CHECK(pages[i - 1] < pages[i]); /* sorted, de-duplicated */
        }
    }
    free(pages);
    ppc_mem_clear(&m);
    CHECK(m.npages == 0);
}

int main(void)
{
    test_table();
    test_core_membership();
    test_hex();
    test_hex_bytes();
    test_field_packing();
    test_state_ops();
    test_mem();
    TAP_DONE();
}
