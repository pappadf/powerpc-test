/* test_vector.c — loading and validating vector documents against
 * spec/FORMAT.md 1.0. */
#include <stdlib.h>
#include <string.h>

#include "../src/vector.h"
#include "tap.h"

/* A minimal but valid file header, and the boilerplate every valid vector
 * needs under format 1.0 (FORMAT.md §4: `name`, `undefined`, `exception` and
 * `flags` are all required keys; `initial` must carry `cia` and `msr`;
 * `final` must carry `nia`). */
#define HDR "\"format\":\"1.0\"," \
            "\"provenance\":{\"mem_window\":{\"base\":\"0x00100000\"," \
            "\"size\":\"0x00010000\"}}"
#define HEAD "\"name\":\"t\",\"opcode\":\"0x7CA32215\","
#define TAIL "\"undefined\":[],\"exception\":null,\"flags\":{\"timing\":false}"
#define INIT "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x00001000\"},"
#define FIN  "\"final\":{\"nia\":\"0x00100004\"},"
/* A complete, valid, minimal vector. */
#define MINVEC "{" HEAD INIT FIN TAIL "}"

static ppc_vecfile *load(const char *doc)
{
    char         err[512];
    ppc_vecfile *f = ppc_vecfile_parse(doc, strlen(doc), "test.json", err,
                                       sizeof(err));
    if (f == NULL) {
        printf("  unexpected load failure: %s\n", err);
    }
    return f;
}

static void accept(const char *doc)
{
    ppc_vecfile *f = load(doc);
    tap_checks++;
    if (f == NULL) {
        tap_failed++;
    }
    ppc_vecfile_free(f);
}

static void reject(const char *doc, const char *wanted)
{
    char         err[512];
    ppc_vecfile *f = ppc_vecfile_parse(doc, strlen(doc), "test.json", err,
                                       sizeof(err));
    tap_checks++;
    if (f != NULL) {
        tap_failed++;
        printf("  not ok: accepted bad document: %s\n", doc);
        ppc_vecfile_free(f);
        return;
    }
    if (wanted != NULL && strstr(err, wanted) == NULL) {
        tap_failed++;
        printf("  not ok: expected message about \"%s\", got: %s\n", wanted,
               err);
    }
}

static void test_good(void)
{
    static const char *doc =
        "{" HDR ",\"vectors\":[{"
        "\"name\":\"add. 0001\","
        "\"opcode\":\"0x7CA32215\","
        "\"asm\":\"add. r5,r3,r4\","
        "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x00001000\","
        "  \"gpr\":{\"3\":\"0x00000005\",\"4\":\"0x00000007\"},"
        "  \"fpr\":{\"31\":\"0x0123456789ABCDEF\"},"
        "  \"xer\":{\"so\":\"0x1\",\"cmpb\":\"0x5A\",\"bc\":\"0x7F\"},"
        "  \"fpscr\":{\"rn\":\"0x2\",\"fprf\":\"0x11\"},"
        "  \"cr\":{\"0\":\"0x4\",\"7\":\"0xF\"},"
        "  \"sprg\":{\"3\":\"0x00000003\"},\"sr\":{\"15\":\"0x0000000F\"},"
        "  \"batu\":{\"0\":\"0x00000001\"},\"batl\":{\"3\":\"0x00000002\"},"
        "  \"reservation\":{\"valid\":true},"
        "  \"mem\":[{\"addr\":\"0x00100100\",\"bytes\":\"DEADBEEF\"}]},"
        "\"final\":{\"nia\":\"0x00100004\",\"gpr\":{\"5\":\"0x0000000C\"},"
        "  \"mem\":[{\"addr\":\"0x00100200\",\"bytes\":\"AABB\"}]},"
        "\"reads\":[\"cia\",\"gpr3\",\"gpr4\",\"xer.so\","
        "  \"mem:0x00100100+4\"],"
        "\"writes\":[\"nia\",\"gpr5\",\"cr0\",\"mq\"],"
        "\"undefined\":[\"mq\",\"mem:0x00100300+8\"],"
        "\"accesses\":[{\"kind\":\"write\",\"addr\":\"0x00100200\","
        "  \"width\":2}],"
        "\"exception\":null,"
        "\"flags\":{\"timing\":false}}]}";
    ppc_vecfile *f = load(doc);
    const ppc_vector *v;

    CHECK(f != NULL);
    if (f == NULL) {
        return;
    }
    CHECK(f->nv == 1);
    CHECK(f->fmt_major == 1 && f->fmt_minor == 0);
    CHECK(f->prov.window.base == 0x00100000u);
    CHECK(f->prov.window.size == 0x00010000u);
    CHECK(f->prov.have_window == 1);
    CHECK(f->prov.normative == 1);
    CHECK(f->prov.family == PPC_FAMILY_CORE);
    CHECK_STR(f->stem, "test");

    v = &f->v[0];
    CHECK_STR(v->name, "add. 0001");
    CHECK_STR(v->asm_text, "add. r5,r3,r4");
    CHECK(v->opcode == 0x7CA32215u);
    CHECK(v->timing == 0);
    CHECK(v->has_exception == 0);

    CHECK(v->init_present[PPC_E_GPR(3)] && v->init_value[PPC_E_GPR(3)] == 5);
    CHECK(v->init_present[PPC_E_GPR(4)] && v->init_value[PPC_E_GPR(4)] == 7);
    CHECK(!v->init_present[PPC_E_GPR(5)]);
    CHECK(v->init_value[PPC_E_FPR(31)] == 0x0123456789ABCDEFULL);
    CHECK(v->init_value[PPC_E_XER_SO] == 1);
    CHECK(v->init_value[PPC_E_XER_CMPB] == 0x5A);
    CHECK(v->init_value[PPC_E_XER_BC] == 0x7F);
    CHECK(!v->init_present[PPC_E_XER_CA]);
    CHECK(v->init_value[PPC_E_FPSCR_RN] == 2);
    CHECK(v->init_value[PPC_E_FPSCR_FPRF] == 0x11);
    CHECK(v->init_value[PPC_E_CR(0)] == 4);
    CHECK(v->init_value[PPC_E_CR(7)] == 0xF);
    CHECK(v->init_value[PPC_E_SPRG(3)] == 3);
    CHECK(v->init_value[PPC_E_SR(15)] == 0xF);
    CHECK(v->init_value[PPC_E_BATU(0)] == 1);
    CHECK(v->init_value[PPC_E_BATL(3)] == 2);
    CHECK(v->init_value[PPC_E_RESERVATION] == 1);
    CHECK(v->init_mem.n == 1 && v->init_mem.r[0].addr == 0x00100100u
          && v->init_mem.r[0].len == 4
          && v->init_mem.r[0].bytes[0] == 0xDE);

    CHECK(v->fin_present[PPC_E_NIA] && v->fin_value[PPC_E_NIA] == 0x00100004u);
    CHECK(v->fin_mem.n == 1 && v->fin_mem.r[0].len == 2);
    CHECK(v->undef[PPC_E_MQ] == 1);
    CHECK(v->undef[PPC_E_GPR(5)] == 0);
    CHECK(v->undef_mem.n == 1 && v->undef_mem.r[0].addr == 0x00100300u
          && v->undef_mem.r[0].len == 8);
    CHECK(v->nreads == 5);
    CHECK(v->nwrites == 4);
    CHECK(v->nacc == 1 && v->acc[0].kind == PPC_ACC_WRITE
          && v->acc[0].width == 2);
    ppc_vecfile_free(f);
}

static void test_exception(void)
{
    static const char *doc =
        "{" HDR ",\"vectors\":[{\"name\":\"sc\",\"opcode\":\"0x44000002\","
        "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x00001000\"},"
        "\"final\":{\"nia\":\"0x00000C00\",\"srr0\":\"0x00100004\","
        "  \"srr1\":\"0x00021000\",\"msr\":\"0x00001000\"},"
        "\"undefined\":[],\"flags\":{\"timing\":false},"
        "\"exception\":{\"vector\":\"0x00000C00\",\"srr0\":\"0x00100004\","
        "\"srr1\":\"0x00021000\",\"dar\":null,\"dsisr\":null,"
        "\"msr_after\":\"0x00001000\"}}]}";
    ppc_vecfile *f = load(doc);

    CHECK(f != NULL);
    if (f == NULL) {
        return;
    }
    /* The exception object is redundant with `final`; `final` is what gets
     * compared (FORMAT.md §4.6).  The loader only checks that they agree. */
    CHECK(f->v[0].has_exception == 1);
    CHECK(f->v[0].fin_value[PPC_E_SRR0] == 0x00100004u);
    CHECK(f->v[0].fin_value[PPC_E_SRR1] == 0x00021000u);
    CHECK(f->v[0].fin_value[PPC_E_MSR] == 0x00001000u);
    CHECK(f->v[0].fin_value[PPC_E_NIA] == 0x00000C00u);
    CHECK(!f->v[0].fin_present[PPC_E_DAR]); /* null: nothing was written */
    ppc_vecfile_free(f);
}

static void test_packed_forms(void)
{
    /* Packed whole-register spellings are accepted as a reader convenience
     * and specify every field of the register.  Generated files use the
     * named-field form (decision D2). */
    static const char *doc =
        "{" HDR ",\"vectors\":[{" HEAD
        "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x00001000\","
        "\"xer\":\"0xA000005A\",\"cr\":\"0x40000002\"}," FIN TAIL "}]}";
    ppc_vecfile *f = load(doc);

    CHECK(f != NULL);
    if (f == NULL) {
        return;
    }
    CHECK(f->v[0].init_value[PPC_E_XER_SO] == 1);
    CHECK(f->v[0].init_value[PPC_E_XER_OV] == 0);
    CHECK(f->v[0].init_value[PPC_E_XER_CA] == 1);
    CHECK(f->v[0].init_value[PPC_E_XER_BC] == 0x5A);
    CHECK(f->v[0].init_present[PPC_E_XER_CMPB]);
    CHECK(f->v[0].init_value[PPC_E_CR(0)] == 4);
    CHECK(f->v[0].init_value[PPC_E_CR(7)] == 2);
    ppc_vecfile_free(f);
}

static void test_reader_tolerance(void)
{
    /* FORMAT.md §2: readers MUST be more tolerant than writers — lower-case
     * digits and `_` separators are accepted. */
    static const char *doc =
        "{" HDR ",\"vectors\":[{" HEAD
        "\"initial\":{\"cia\":\"0x0010_0000\",\"msr\":\"0x00001000\","
        "\"gpr\":{\"3\":\"0xdeadbeef\"},"
        "\"mem\":[{\"addr\":\"0x00100100\",\"bytes\":\"deadbeef\"}]},"
        FIN TAIL "}]}";
    ppc_vecfile *f = load(doc);
    CHECK(f != NULL);
    if (f == NULL) {
        return;
    }
    CHECK(f->v[0].init_value[PPC_E_CIA] == 0x00100000u);
    CHECK(f->v[0].init_value[PPC_E_GPR(3)] == 0xDEADBEEFu);
    CHECK(f->v[0].init_mem.r[0].bytes[0] == 0xDE);
    ppc_vecfile_free(f);
}

static void test_provenance(void)
{
    static const char *doc =
        "{" "\"format\":\"1.0\",\"provenance\":{\"normative\":false,"
        "\"tier\":\"model-choice\",\"instruction\":\"add.\","
        "\"model\":{\"commit\":\"676ef934\"}},\"vectors\":[]}";
    ppc_vecfile *f = load(doc);
    CHECK(f != NULL);
    if (f == NULL) {
        return;
    }
    CHECK(f->prov.normative == 0);
    CHECK_STR(f->prov.instruction, "add.");
    CHECK_STR(f->prov.model_commit, "676ef934");
    /* No mem_window: the DECISIONS.md §5 default applies. */
    CHECK(f->prov.have_window == 0);
    CHECK(f->prov.window.base == PPC_DEFAULT_WINDOW_BASE);
    CHECK(f->prov.window.size == PPC_DEFAULT_WINDOW_SIZE);
    ppc_vecfile_free(f);

    /* The family follows the tier (RUNNING.md §3). */
    {
        const char *mmu = "{\"format\":\"1.0\",\"provenance\":"
                          "{\"tier\":\"mmu\"},\"vectors\":[]}";
        ppc_vecfile *g = load(mmu);
        CHECK(g != NULL && g->prov.family == PPC_FAMILY_MMU);
        ppc_vecfile_free(g);
    }
}

static void test_versioning(void)
{
    /* FORMAT.md §10: a higher MINOR of the same MAJOR is accepted and its
     * unrecognized keys are ignored; an unimplemented MAJOR is refused with a
     * diagnostic naming the version. */
    accept("{\"format\":\"1.7\",\"provenance\":{\"future\":1},"
           "\"vectors\":[{" HEAD INIT FIN TAIL ",\"lookahead\":3}]}");
    reject("{\"format\":\"2.0\",\"provenance\":{},\"vectors\":[]}",
           "major version 2");
    reject("{\"format\":\"2.0\",\"provenance\":{},\"vectors\":[]}", "\"2.0\"");
    reject("{\"format\":\"one.zero\",\"provenance\":{},\"vectors\":[]}",
           "malformed format version");
    reject("{\"provenance\":{},\"vectors\":[]}", "missing \"format\"");
}

static void test_rejections(void)
{
    reject("[]", "top level must be an object");
    reject("{\"format\":\"1.0\",\"vectors\":[]}", "missing \"provenance\"");
    reject("{" HDR "}", "\"vectors\" must be an array");
    reject("{" HDR ",\"extra\":1,\"vectors\":[]}", "top level: unknown key");
    reject("{\"format\":\"1.0\",\"provenance\":{\"note\":\"x\"},"
           "\"vectors\":[]}", "provenance: unknown key");

    /* Required vector keys (FORMAT.md §4). */
    reject("{" HDR ",\"vectors\":[{}]}", "missing \"name\"");
    reject("{" HDR ",\"vectors\":[{\"name\":\"t\"}]}", "missing \"opcode\"");
    reject("{" HDR ",\"vectors\":[{" HEAD "\"asm\":\"x\"}]}",
           "missing \"initial\"");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT "\"asm\":\"x\"}]}",
           "missing \"final\"");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN
           "\"exception\":null,\"flags\":{\"timing\":false}}]}",
           "missing \"undefined\"");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN
           "\"undefined\":[],\"flags\":{\"timing\":false}}]}",
           "missing \"exception\"");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN
           "\"undefined\":[],\"exception\":null}]}", "missing \"flags\"");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN
           "\"undefined\":[],\"exception\":null,\"flags\":{}}]}",
           "flags.timing is required");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"msr\":\"0x0\"}," FIN TAIL "}]}",
           "initial.cia is required");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\"}," FIN TAIL "}]}",
           "initial.msr is required");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT "\"final\":{}," TAIL "}]}",
           "final.nia is required");

    /* cia/nia asymmetry (FORMAT.md §4.2). */
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"nia\":\"0x00100000\"}," FIN TAIL "}]}",
           "initial.nia is not permitted");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT
           "\"final\":{\"nia\":\"0x00100004\",\"cia\":\"0x00100000\"},"
           TAIL "}]}", "final.cia is not permitted");

    /* Window confinement (FORMAT.md §7.2). */
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100002\",\"msr\":\"0x0\"},"
           FIN TAIL "}]}", "not 4-byte aligned");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00200000\",\"msr\":\"0x0\"},"
           FIN TAIL "}]}", "outside the test memory window");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"mem\":[{\"addr\":\"0x00200000\",\"bytes\":\"AA\"}]},"
           FIN TAIL "}]}", "outside the test memory window");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"mem\":[{\"addr\":\"0x00100002\",\"bytes\":\"AABB\"}]},"
           FIN TAIL "}]}", "opcode bytes at cia");

    /* State vocabulary. */
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"gpr9\":\"0x1\"}," FIN TAIL "}]}", "initial: unknown key");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN TAIL ",\"cycles\":7}]}",
           "vector: unknown key");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"gpr\":{\"32\":\"0x1\"}}," FIN TAIL "}]}", "bad register index");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"gpr\":{\"03\":\"0x1\"}}," FIN TAIL "}]}", "no leading zeros");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"gpr\":{\"3\":\"0x1FFFFFFFF\"}}," FIN TAIL "}]}", "over-wide");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"lr\":\"00001000\"}," FIN TAIL "}]}", "malformed");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"fpscr\":{\"fpcc\":\"0x4\"}}," FIN TAIL "}]}", "fprf[3:0]");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT
           "\"final\":{\"nia\":\"0x00100004\","
           "\"cr\":{\"value\":\"0x0\",\"mask\":\"0x0\"}}," TAIL "}]}",
           "decision D2");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"reservation\":{\"valid\":true,\"addr\":\"0x00100000\"}},"
           FIN TAIL "}]}", "not permitted in format 1.0");

    /* Flat names. */
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN TAIL
           ",\"writes\":[\"gpr32\"]}]}", "unknown element name");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN
           "\"undefined\":[\"mem:0x00100000\"],\"exception\":null,"
           "\"flags\":{\"timing\":false}}]}", "malformed memory element");

    /* Category overlap (FORMAT.md §4.8). */
    reject("{" HDR ",\"vectors\":[{" HEAD INIT
           "\"final\":{\"nia\":\"0x00100004\",\"gpr\":{\"5\":\"0x1\"}},"
           "\"undefined\":[\"gpr5\"],\"exception\":null,"
           "\"flags\":{\"timing\":false}}]}",
           "listed in both final and undefined");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT
           "\"final\":{\"nia\":\"0x00100004\","
           "\"mem\":[{\"addr\":\"0x00100100\",\"bytes\":\"AABB\"}]},"
           "\"undefined\":[\"mem:0x00100100+2\"],\"exception\":null,"
           "\"flags\":{\"timing\":false}}]}", "overlaps final.mem");

    /* mem entries. */
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\",\"mem\":["
           "{\"addr\":\"0x00100100\",\"bytes\":\"AABBCCDD\"},"
           "{\"addr\":\"0x00100102\",\"bytes\":\"EEFF\"}]}," FIN TAIL "}]}",
           "overlaps an earlier entry");
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\",\"mem\":["
           "{\"addr\":\"0x00100100\",\"bytes\":\"ABC\"}]}," FIN TAIL "}]}",
           "malformed hex byte string");

    /* accesses (FORMAT.md §4.5). */
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN TAIL
           ",\"accesses\":[{\"kind\":\"read\",\"addr\":\"0x00100100\","
           "\"width\":3}]}]}", "must be 1, 2, 4 or 8");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN TAIL
           ",\"accesses\":[{\"kind\":\"fetch\",\"addr\":\"0x00100000\","
           "\"width\":4}]}]}", "fetch is never listed");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN TAIL
           ",\"accesses\":[{\"addr\":\"0x00100100\",\"width\":4}]}]}",
           "\"kind\" is required");

    /* exception consistency (FORMAT.md §4.6). */
    reject("{" HDR ",\"vectors\":[{" HEAD INIT FIN
           "\"undefined\":[],\"flags\":{\"timing\":false},"
           "\"exception\":{\"vector\":\"0x00000C00\",\"srr0\":\"0x00100004\","
           "\"srr1\":\"0x0\",\"dar\":null,\"dsisr\":null,"
           "\"msr_after\":\"0x0\"}}]}", "contradicts final.nia");
    reject("{" HDR ",\"vectors\":[{" HEAD INIT
           "\"final\":{\"nia\":\"0x00000C00\"},"
           "\"undefined\":[],\"flags\":{\"timing\":false},"
           "\"exception\":{\"vector\":\"0x00000C00\",\"srr0\":\"0x00100004\","
           "\"srr1\":\"0x0\",\"dar\":null,\"dsisr\":null,"
           "\"msr_after\":\"0x0\"}}]}", "final.srr0 is absent");

    /* flags.timing consistency (FORMAT.md §4.9). */
    reject("{" HDR ",\"vectors\":[{" HEAD
           "\"initial\":{\"cia\":\"0x00100000\",\"msr\":\"0x0\","
           "\"dec\":\"0x00000080\"}," FIN TAIL "}]}",
           "dec is listed but flags.timing is false");

    /* The error carries the file, vector index and name. */
    {
        char         err[512];
        const char  *doc = "{" HDR ",\"vectors\":[" MINVEC ",{"
                           "\"name\":\"bad one\",\"opcode\":\"0x1\","
                           "\"initial\":{}," FIN TAIL "}]}";
        ppc_vecfile *f = ppc_vecfile_parse(doc, strlen(doc), "f.json", err,
                                           sizeof(err));
        CHECK(f == NULL);
        CHECK(strstr(err, "vector 1") != NULL);
        CHECK(strstr(err, "bad one") != NULL);
        CHECK(strstr(err, "f.json") != NULL);
    }
}

int main(void)
{
    test_good();
    test_exception();
    test_packed_forms();
    test_reader_tolerance();
    test_provenance();
    test_versioning();
    test_rejections();
    TAP_DONE();
}
