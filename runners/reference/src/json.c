#include "json.h"
#include "util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const char *p;
    const char *end;
    const char *line_start;
    size_t      line;
    int         depth;
    char       *err;
    size_t      errlen;
    int         failed;
} jctx;

static json_value *parse_value(jctx *c);

static void jerror(jctx *c, const char *msg)
{
    if (c->failed) {
        return; /* keep the first, innermost error */
    }
    c->failed = 1;
    if (c->err != NULL && c->errlen > 0) {
        size_t col = (size_t)(c->p - c->line_start) + 1;
        snprintf(c->err, c->errlen, "line %lu column %lu: %s",
                 (unsigned long)c->line, (unsigned long)col, msg);
    }
}

static int at_end(const jctx *c)
{
    return c->p >= c->end;
}

static void skip_ws(jctx *c)
{
    while (!at_end(c)) {
        char ch = *c->p;
        if (ch == '\n') {
            c->p++;
            c->line++;
            c->line_start = c->p;
        } else if (ch == ' ' || ch == '\t' || ch == '\r') {
            c->p++;
        } else {
            break;
        }
    }
}

static json_value *new_value(json_type t)
{
    json_value *v = xcalloc(1, sizeof(*v));
    v->type = t;
    return v;
}

/* --- strings ----------------------------------------------------------- */

typedef struct {
    char  *buf;
    size_t len;
    size_t cap;
} sbuf;

static void sbuf_push(sbuf *s, char ch)
{
    if (s->len + 1 >= s->cap) {
        s->cap = s->cap ? s->cap * 2 : 32;
        s->buf = xrealloc(s->buf, s->cap);
    }
    s->buf[s->len++] = ch;
}

static void sbuf_push_utf8(sbuf *s, unsigned long cp)
{
    if (cp < 0x80UL) {
        sbuf_push(s, (char)cp);
    } else if (cp < 0x800UL) {
        sbuf_push(s, (char)(0xC0UL | (cp >> 6)));
        sbuf_push(s, (char)(0x80UL | (cp & 0x3FUL)));
    } else if (cp < 0x10000UL) {
        sbuf_push(s, (char)(0xE0UL | (cp >> 12)));
        sbuf_push(s, (char)(0x80UL | ((cp >> 6) & 0x3FUL)));
        sbuf_push(s, (char)(0x80UL | (cp & 0x3FUL)));
    } else {
        sbuf_push(s, (char)(0xF0UL | (cp >> 18)));
        sbuf_push(s, (char)(0x80UL | ((cp >> 12) & 0x3FUL)));
        sbuf_push(s, (char)(0x80UL | ((cp >> 6) & 0x3FUL)));
        sbuf_push(s, (char)(0x80UL | (cp & 0x3FUL)));
    }
}

static int parse_hex4(jctx *c, unsigned long *out)
{
    unsigned long v = 0;
    int i;
    for (i = 0; i < 4; i++) {
        int d;
        char ch;
        if (at_end(c)) {
            jerror(c, "unterminated \\u escape");
            return -1;
        }
        ch = *c->p++;
        if (ch >= '0' && ch <= '9') {
            d = ch - '0';
        } else if (ch >= 'a' && ch <= 'f') {
            d = ch - 'a' + 10;
        } else if (ch >= 'A' && ch <= 'F') {
            d = ch - 'A' + 10;
        } else {
            jerror(c, "bad hex digit in \\u escape");
            return -1;
        }
        v = (v << 4) | (unsigned long)d;
    }
    *out = v;
    return 0;
}

/* Parses a string literal; `*c->p` must be the opening quote. */
static int parse_string_raw(jctx *c, char **out, size_t *outlen)
{
    sbuf s;
    s.buf = NULL;
    s.len = 0;
    s.cap = 0;

    if (at_end(c) || *c->p != '"') {
        jerror(c, "expected string");
        return -1;
    }
    c->p++;
    for (;;) {
        unsigned char ch;
        if (at_end(c)) {
            jerror(c, "unterminated string");
            goto fail;
        }
        ch = (unsigned char)*c->p;
        if (ch == '"') {
            c->p++;
            break;
        }
        if (ch == '\\') {
            c->p++;
            if (at_end(c)) {
                jerror(c, "unterminated escape");
                goto fail;
            }
            switch (*c->p++) {
            case '"':  sbuf_push(&s, '"');  break;
            case '\\': sbuf_push(&s, '\\'); break;
            case '/':  sbuf_push(&s, '/');  break;
            case 'b':  sbuf_push(&s, '\b'); break;
            case 'f':  sbuf_push(&s, '\f'); break;
            case 'n':  sbuf_push(&s, '\n'); break;
            case 'r':  sbuf_push(&s, '\r'); break;
            case 't':  sbuf_push(&s, '\t'); break;
            case 'u': {
                unsigned long cp;
                if (parse_hex4(c, &cp) != 0) {
                    goto fail;
                }
                if (cp >= 0xD800UL && cp <= 0xDBFFUL) {
                    unsigned long lo;
                    if (c->end - c->p < 2 || c->p[0] != '\\' || c->p[1] != 'u') {
                        jerror(c, "unpaired high surrogate in \\u escape");
                        goto fail;
                    }
                    c->p += 2;
                    if (parse_hex4(c, &lo) != 0) {
                        goto fail;
                    }
                    if (lo < 0xDC00UL || lo > 0xDFFFUL) {
                        jerror(c, "invalid low surrogate in \\u escape");
                        goto fail;
                    }
                    cp = 0x10000UL + ((cp - 0xD800UL) << 10) + (lo - 0xDC00UL);
                } else if (cp >= 0xDC00UL && cp <= 0xDFFFUL) {
                    jerror(c, "unpaired low surrogate in \\u escape");
                    goto fail;
                }
                sbuf_push_utf8(&s, cp);
                break;
            }
            default:
                c->p--;
                jerror(c, "unknown escape sequence");
                goto fail;
            }
            continue;
        }
        if (ch < 0x20) {
            jerror(c, "unescaped control character in string");
            goto fail;
        }
        sbuf_push(&s, (char)ch);
        c->p++;
    }
    if (s.buf == NULL) {
        s.buf = xmalloc(1);
    }
    s.buf[s.len] = '\0';
    *out = s.buf;
    *outlen = s.len;
    return 0;

fail:
    free(s.buf);
    return -1;
}

/* --- numbers ----------------------------------------------------------- */

static json_value *parse_number(jctx *c)
{
    const char *start = c->p;
    char       *tmp;
    json_value *v;
    size_t      n;

    if (!at_end(c) && *c->p == '-') {
        c->p++;
    }
    if (at_end(c) || *c->p < '0' || *c->p > '9') {
        jerror(c, "malformed number");
        return NULL;
    }
    if (*c->p == '0') {
        c->p++;
    } else {
        while (!at_end(c) && *c->p >= '0' && *c->p <= '9') {
            c->p++;
        }
    }
    if (!at_end(c) && *c->p == '.') {
        c->p++;
        if (at_end(c) || *c->p < '0' || *c->p > '9') {
            jerror(c, "malformed number: digits required after '.'");
            return NULL;
        }
        while (!at_end(c) && *c->p >= '0' && *c->p <= '9') {
            c->p++;
        }
    }
    if (!at_end(c) && (*c->p == 'e' || *c->p == 'E')) {
        c->p++;
        if (!at_end(c) && (*c->p == '+' || *c->p == '-')) {
            c->p++;
        }
        if (at_end(c) || *c->p < '0' || *c->p > '9') {
            jerror(c, "malformed number: digits required in exponent");
            return NULL;
        }
        while (!at_end(c) && *c->p >= '0' && *c->p <= '9') {
            c->p++;
        }
    }
    n = (size_t)(c->p - start);
    tmp = xstrndup(start, n);
    v = new_value(JSON_NUMBER);
    v->u.number = strtod(tmp, NULL);
    free(tmp);
    return v;
}

/* --- literals ---------------------------------------------------------- */

static json_value *parse_literal(jctx *c)
{
    size_t left = (size_t)(c->end - c->p);
    if (left >= 4 && memcmp(c->p, "true", 4) == 0) {
        json_value *v = new_value(JSON_BOOL);
        v->u.boolean = 1;
        c->p += 4;
        return v;
    }
    if (left >= 5 && memcmp(c->p, "false", 5) == 0) {
        json_value *v = new_value(JSON_BOOL);
        v->u.boolean = 0;
        c->p += 5;
        return v;
    }
    if (left >= 4 && memcmp(c->p, "null", 4) == 0) {
        c->p += 4;
        return new_value(JSON_NULL);
    }
    jerror(c, "unexpected token");
    return NULL;
}

/* --- containers -------------------------------------------------------- */

static json_value *parse_array(jctx *c)
{
    json_value *v = new_value(JSON_ARRAY);
    size_t      cap = 0;

    c->p++; /* '[' */
    skip_ws(c);
    if (!at_end(c) && *c->p == ']') {
        c->p++;
        return v;
    }
    for (;;) {
        json_value *item;
        skip_ws(c);
        item = parse_value(c);
        if (item == NULL) {
            json_free(v);
            return NULL;
        }
        if (v->u.arr.n == cap) {
            cap = cap ? cap * 2 : 8;
            v->u.arr.item = xrealloc(v->u.arr.item, cap * sizeof(*v->u.arr.item));
        }
        v->u.arr.item[v->u.arr.n++] = item;
        skip_ws(c);
        if (at_end(c)) {
            jerror(c, "unterminated array");
            json_free(v);
            return NULL;
        }
        if (*c->p == ',') {
            c->p++;
            continue;
        }
        if (*c->p == ']') {
            c->p++;
            return v;
        }
        jerror(c, "expected ',' or ']' in array");
        json_free(v);
        return NULL;
    }
}

static json_value *parse_object(jctx *c)
{
    json_value *v = new_value(JSON_OBJECT);
    size_t      cap = 0;

    c->p++; /* '{' */
    skip_ws(c);
    if (!at_end(c) && *c->p == '}') {
        c->p++;
        return v;
    }
    for (;;) {
        char       *key = NULL;
        size_t      keylen = 0;
        size_t      i;
        json_value *val;

        skip_ws(c);
        if (parse_string_raw(c, &key, &keylen) != 0) {
            json_free(v);
            return NULL;
        }
        for (i = 0; i < v->u.obj.n; i++) {
            if (strcmp(v->u.obj.key[i], key) == 0) {
                jerror(c, "duplicate object key");
                free(key);
                json_free(v);
                return NULL;
            }
        }
        skip_ws(c);
        if (at_end(c) || *c->p != ':') {
            jerror(c, "expected ':' after object key");
            free(key);
            json_free(v);
            return NULL;
        }
        c->p++;
        skip_ws(c);
        val = parse_value(c);
        if (val == NULL) {
            free(key);
            json_free(v);
            return NULL;
        }
        if (v->u.obj.n == cap) {
            cap = cap ? cap * 2 : 8;
            v->u.obj.key = xrealloc(v->u.obj.key, cap * sizeof(*v->u.obj.key));
            v->u.obj.val = xrealloc(v->u.obj.val, cap * sizeof(*v->u.obj.val));
        }
        v->u.obj.key[v->u.obj.n] = key;
        v->u.obj.val[v->u.obj.n] = val;
        v->u.obj.n++;

        skip_ws(c);
        if (at_end(c)) {
            jerror(c, "unterminated object");
            json_free(v);
            return NULL;
        }
        if (*c->p == ',') {
            c->p++;
            continue;
        }
        if (*c->p == '}') {
            c->p++;
            return v;
        }
        jerror(c, "expected ',' or '}' in object");
        json_free(v);
        return NULL;
    }
}

static json_value *parse_value(jctx *c)
{
    json_value *v;

    skip_ws(c);
    if (at_end(c)) {
        jerror(c, "unexpected end of input");
        return NULL;
    }
    if (c->depth >= JSON_MAX_DEPTH) {
        jerror(c, "maximum nesting depth exceeded");
        return NULL;
    }
    switch (*c->p) {
    case '{':
        c->depth++;
        v = parse_object(c);
        c->depth--;
        return v;
    case '[':
        c->depth++;
        v = parse_array(c);
        c->depth--;
        return v;
    case '"': {
        char  *s;
        size_t n;
        if (parse_string_raw(c, &s, &n) != 0) {
            return NULL;
        }
        v = new_value(JSON_STRING);
        v->u.str.ptr = s;
        v->u.str.len = n;
        return v;
    }
    case '-':
    case '0': case '1': case '2': case '3': case '4':
    case '5': case '6': case '7': case '8': case '9':
        return parse_number(c);
    default:
        return parse_literal(c);
    }
}

json_value *json_parse(const char *text, size_t len, char *err, size_t errlen)
{
    jctx        c;
    json_value *v;

    if (err != NULL && errlen > 0) {
        err[0] = '\0';
    }
    if (text == NULL) {
        if (err != NULL && errlen > 0) {
            snprintf(err, errlen, "line 1 column 1: no input");
        }
        return NULL;
    }
    c.p = text;
    c.end = text + len;
    c.line_start = text;
    c.line = 1;
    c.depth = 0;
    c.err = err;
    c.errlen = errlen;
    c.failed = 0;

    /* Tolerate a UTF-8 BOM: some editors add one and it is not worth a
     * mystifying "unexpected token" for. */
    if (len >= 3 && (unsigned char)text[0] == 0xEF &&
        (unsigned char)text[1] == 0xBB && (unsigned char)text[2] == 0xBF) {
        c.p += 3;
    }

    v = parse_value(&c);
    if (v == NULL) {
        if (!c.failed && err != NULL && errlen > 0 && err[0] == '\0') {
            snprintf(err, errlen, "line 1 column 1: parse failed");
        }
        return NULL;
    }
    skip_ws(&c);
    if (!at_end(&c)) {
        jerror(&c, "trailing data after top-level value");
        json_free(v);
        return NULL;
    }
    return v;
}

void json_free(json_value *v)
{
    size_t i;
    if (v == NULL) {
        return;
    }
    switch (v->type) {
    case JSON_STRING:
        free(v->u.str.ptr);
        break;
    case JSON_ARRAY:
        for (i = 0; i < v->u.arr.n; i++) {
            json_free(v->u.arr.item[i]);
        }
        free(v->u.arr.item);
        break;
    case JSON_OBJECT:
        for (i = 0; i < v->u.obj.n; i++) {
            free(v->u.obj.key[i]);
            json_free(v->u.obj.val[i]);
        }
        free(v->u.obj.key);
        free(v->u.obj.val);
        break;
    default:
        break;
    }
    free(v);
}

const json_value *json_obj_get(const json_value *v, const char *key)
{
    size_t i;
    if (v == NULL || v->type != JSON_OBJECT || key == NULL) {
        return NULL;
    }
    for (i = 0; i < v->u.obj.n; i++) {
        if (strcmp(v->u.obj.key[i], key) == 0) {
            return v->u.obj.val[i];
        }
    }
    return NULL;
}

const json_value *json_arr_get(const json_value *v, size_t i)
{
    if (v == NULL || v->type != JSON_ARRAY || i >= v->u.arr.n) {
        return NULL;
    }
    return v->u.arr.item[i];
}

size_t json_arr_len(const json_value *v)
{
    return (v != NULL && v->type == JSON_ARRAY) ? v->u.arr.n : 0;
}

size_t json_obj_len(const json_value *v)
{
    return (v != NULL && v->type == JSON_OBJECT) ? v->u.obj.n : 0;
}

const char *json_obj_key(const json_value *v, size_t i)
{
    if (v == NULL || v->type != JSON_OBJECT || i >= v->u.obj.n) {
        return NULL;
    }
    return v->u.obj.key[i];
}

const json_value *json_obj_val(const json_value *v, size_t i)
{
    if (v == NULL || v->type != JSON_OBJECT || i >= v->u.obj.n) {
        return NULL;
    }
    return v->u.obj.val[i];
}

const char *json_string(const json_value *v)
{
    if (v == NULL || v->type != JSON_STRING) {
        return NULL;
    }
    return v->u.str.ptr;
}

int json_is(const json_value *v, json_type t)
{
    return v != NULL && v->type == t;
}

const char *json_type_name(json_type t)
{
    switch (t) {
    case JSON_NULL:   return "null";
    case JSON_BOOL:   return "boolean";
    case JSON_NUMBER: return "number";
    case JSON_STRING: return "string";
    case JSON_ARRAY:  return "array";
    case JSON_OBJECT: return "object";
    default:          return "?";
    }
}
