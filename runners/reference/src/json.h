/* json.h — a small, dependency-free, strict JSON parser.
 *
 * Written for the powerpc-test reference runner because the runner must build
 * with libc and zlib alone (the reference-runner contract in runners/reference/README.md).  It implements RFC 8259 for the
 * subset a vector file can contain, and is deliberately strict: it is fed
 * untrusted files.
 *
 * Properties relied on elsewhere:
 *   - bounded recursion (JSON_MAX_DEPTH); deeply nested input is rejected,
 *     never stack-overflowed,
 *   - duplicate object keys are rejected (they would make "which value wins"
 *     an ambiguity in a document that is supposed to be a specification),
 *   - errors carry line and column,
 *   - json_free() releases everything; there are no shared subtrees.
 */
#ifndef PPCTEST_JSON_H
#define PPCTEST_JSON_H

#include <stddef.h>

#define JSON_MAX_DEPTH 64

typedef enum {
    JSON_NULL,
    JSON_BOOL,
    JSON_NUMBER,
    JSON_STRING,
    JSON_ARRAY,
    JSON_OBJECT
} json_type;

typedef struct json_value json_value;

struct json_value {
    json_type type;
    union {
        int boolean;
        double number;
        struct {
            char  *ptr; /* NUL-terminated; `len` is the decoded byte length */
            size_t len;
        } str;
        struct {
            json_value **item;
            size_t       n;
        } arr;
        struct {
            char       **key;
            json_value **val;
            size_t       n;
        } obj;
    } u;
};

/* Parse `len` bytes of JSON text.  Returns a value tree the caller owns, or
 * NULL with a human-readable "line L column C: ..." message in `err`. */
json_value *json_parse(const char *text, size_t len, char *err, size_t errlen);

void json_free(json_value *v);

/* Accessors.  All tolerate NULL and wrong types by returning NULL / defaults,
 * so callers can chain lookups and validate once at the end. */
const json_value *json_obj_get(const json_value *v, const char *key);
const json_value *json_arr_get(const json_value *v, size_t i);
size_t            json_arr_len(const json_value *v);
size_t            json_obj_len(const json_value *v);
const char       *json_obj_key(const json_value *v, size_t i);
const json_value *json_obj_val(const json_value *v, size_t i);
const char       *json_string(const json_value *v);  /* NULL unless JSON_STRING */
int               json_is(const json_value *v, json_type t);

/* Name of a type, for error messages. */
const char *json_type_name(json_type t);

#endif /* PPCTEST_JSON_H */
