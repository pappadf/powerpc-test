/* test_json.c — parser unit tests, including malformed-input rejection. */
#include <stdlib.h>
#include <string.h>

#include "../src/json.h"
#include "tap.h"

static json_value *ok_parse(const char *s)
{
    char        err[256];
    json_value *v = json_parse(s, strlen(s), err, sizeof(err));
    if (v == NULL) {
        printf("  unexpected parse failure for <%s>: %s\n", s, err);
    }
    return v;
}

/* Asserts the text is rejected, and that the message mentions `wanted`
 * (pass NULL to only require rejection). */
static void reject(const char *s, const char *wanted)
{
    char        err[256];
    json_value *v = json_parse(s, strlen(s), err, sizeof(err));
    tap_checks++;
    if (v != NULL) {
        tap_failed++;
        printf("  not ok: accepted malformed input <%s>\n", s);
        json_free(v);
        return;
    }
    if (strncmp(err, "line ", 5) != 0 || strstr(err, "column ") == NULL) {
        tap_failed++;
        printf("  not ok: error lacks line/column: %s\n", err);
        return;
    }
    if (wanted != NULL && strstr(err, wanted) == NULL) {
        tap_failed++;
        printf("  not ok: <%s>: expected message about \"%s\", got: %s\n",
               s, wanted, err);
    }
}

static void test_scalars(void)
{
    json_value *v;

    v = ok_parse("null");
    CHECK(json_is(v, JSON_NULL));
    json_free(v);

    v = ok_parse("  true ");
    CHECK(json_is(v, JSON_BOOL) && v->u.boolean == 1);
    json_free(v);

    v = ok_parse("false");
    CHECK(json_is(v, JSON_BOOL) && v->u.boolean == 0);
    json_free(v);

    v = ok_parse("-12.5e2");
    CHECK(json_is(v, JSON_NUMBER) && v->u.number == -1250.0);
    json_free(v);

    v = ok_parse("0");
    CHECK(json_is(v, JSON_NUMBER) && v->u.number == 0.0);
    json_free(v);

    v = ok_parse("\"\\u0041\\u00e9\\ud83d\\ude00\\t\\\\\\\"\"");
    CHECK(v != NULL);
    /* A, e-acute (2 bytes), emoji (4 bytes), tab, backslash, quote */
    CHECK(v != NULL && v->u.str.len == 1 + 2 + 4 + 3);
    CHECK_STR(json_string(v), "A\xC3\xA9\xF0\x9F\x98\x80\t\\\"");
    json_free(v);
}

static void test_containers(void)
{
    json_value *v;
    const json_value *e;

    v = ok_parse("[]");
    CHECK(json_is(v, JSON_ARRAY) && json_arr_len(v) == 0);
    json_free(v);

    v = ok_parse("{}");
    CHECK(json_is(v, JSON_OBJECT) && json_obj_len(v) == 0);
    json_free(v);

    v = ok_parse("[1, [2, {\"a\": \"b\"}], null]");
    CHECK(json_arr_len(v) == 3);
    e = json_obj_get(json_arr_get(json_arr_get(v, 1), 1), "a");
    CHECK_STR(json_string(e), "b");
    CHECK(json_arr_get(v, 3) == NULL);
    json_free(v);

    v = ok_parse("{\"a\":1,\"b\":2}");
    CHECK(json_obj_len(v) == 2);
    CHECK_STR(json_obj_key(v, 1), "b");
    CHECK(json_obj_get(v, "c") == NULL);
    /* accessors tolerate wrong types and NULL */
    CHECK(json_obj_get(NULL, "a") == NULL);
    CHECK(json_string(v) == NULL);
    CHECK(json_arr_len(v) == 0);
    json_free(v);
}

static void test_malformed(void)
{
    char *deep;
    int   i;

    reject("", "unexpected end of input");
    reject("   ", "unexpected end of input");
    reject("{", "expected string");
    reject("[", "unexpected end of input");
    reject("[1,]", "unexpected token");
    reject("{\"a\":1,}", "expected string");
    reject("{\"a\" 1}", "expected ':'");
    reject("{a:1}", "expected string");
    reject("{\"a\":1 \"b\":2}", "expected ',' or '}'");
    reject("[1 2]", "expected ',' or ']'");
    reject("{} garbage", "trailing data");
    reject("nul", "unexpected token");
    reject("truex", "trailing data");
    reject("01", "trailing data");
    reject("-", "malformed number");
    reject("1.", "digits required after");
    reject("1e", "digits required in exponent");
    reject("\"unterminated", "unterminated string");
    reject("\"bad \\q escape\"", "unknown escape");
    reject("\"\\u12\"", "bad hex digit");
    reject("\"\\ud83d only high\"", "unpaired high surrogate");
    reject("\"\\udc00\"", "unpaired low surrogate");
    reject("\"\\ud83d\\u0041\"", "invalid low surrogate");
    reject("\"raw\ttab\"", "unescaped control character");
    reject("{\"a\":1,\"a\":2}", "duplicate object key");

    /* Nesting beyond the cap must be rejected, not stack-overflow. */
    deep = malloc(2 * (JSON_MAX_DEPTH + 40) + 1);
    for (i = 0; i < JSON_MAX_DEPTH + 20; i++) {
        deep[i] = '[';
    }
    for (i = 0; i < JSON_MAX_DEPTH + 20; i++) {
        deep[JSON_MAX_DEPTH + 20 + i] = ']';
    }
    deep[2 * (JSON_MAX_DEPTH + 20)] = '\0';
    reject(deep, "nesting depth");
    free(deep);
}

static void test_positions(void)
{
    char        err[256];
    json_value *v = json_parse("{\n  \"a\": 1,\n  \"b\": oops\n}", 25,
                               err, sizeof(err));
    CHECK(v == NULL);
    /* The offending token starts at line 3, column 8. */
    CHECK(strstr(err, "line 3") != NULL);
    CHECK(strstr(err, "column 8") != NULL);
    json_free(v);
}

static void test_bom(void)
{
    const char *s = "\xEF\xBB\xBF{}";
    char        err[256];
    json_value *v = json_parse(s, strlen(s), err, sizeof(err));
    CHECK(json_is(v, JSON_OBJECT));
    json_free(v);
}

int main(void)
{
    test_scalars();
    test_containers();
    test_malformed();
    test_positions();
    test_bom();
    TAP_DONE();
}
