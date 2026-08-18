#include "util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void oom(void)
{
    fputs("ppc-runner: out of memory\n", stderr);
    exit(4);
}

void *xmalloc(size_t n)
{
    void *p;
    if (n == 0) {
        n = 1;
    }
    p = malloc(n);
    if (p == NULL) {
        oom();
    }
    return p;
}

void *xcalloc(size_t count, size_t size)
{
    void *p;
    if (count == 0 || size == 0) {
        count = 1;
        size = 1;
    }
    p = calloc(count, size);
    if (p == NULL) {
        oom();
    }
    return p;
}

void *xrealloc(void *p, size_t n)
{
    void *q;
    if (n == 0) {
        n = 1;
    }
    q = realloc(p, n);
    if (q == NULL) {
        oom();
    }
    return q;
}

char *xstrdup(const char *s)
{
    size_t n = strlen(s);
    char *p = xmalloc(n + 1);
    memcpy(p, s, n + 1);
    return p;
}

char *xstrndup(const char *s, size_t n)
{
    char *p = xmalloc(n + 1);
    memcpy(p, s, n);
    p[n] = '\0';
    return p;
}

size_t hex_digits_for_bits(unsigned bits)
{
    if (bits == 0) {
        return 1;
    }
    return (size_t)((bits + 3u) / 4u);
}

void hex_format(char *buf, size_t bufsz, uint64_t v, unsigned bits)
{
    static const char digits[] = "0123456789ABCDEF";
    size_t nd = hex_digits_for_bits(bits);
    size_t i;

    if (bufsz < nd + 3) {
        /* Caller error; degrade safely rather than overrun. */
        if (bufsz > 0) {
            buf[0] = '\0';
        }
        return;
    }
    buf[0] = '0';
    buf[1] = 'x';
    for (i = 0; i < nd; i++) {
        unsigned shift = (unsigned)((nd - 1 - i) * 4);
        buf[2 + i] = digits[(v >> shift) & 0xFu];
    }
    buf[2 + nd] = '\0';
}

static int hex_digit(char c)
{
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10;
    }
    return -1;
}

int hex_parse_uint(const char *s, unsigned bits, uint64_t *out)
{
    uint64_t v = 0;
    size_t ndigits = 0;
    const char *p;

    if (s == NULL || bits == 0 || bits > 64) {
        return -1;
    }
    if (s[0] != '0' || (s[1] != 'x' && s[1] != 'X')) {
        return -1;
    }
    for (p = s + 2; *p != '\0'; p++) {
        int d;
        if (*p == '_') {
            continue;
        }
        d = hex_digit(*p);
        if (d < 0) {
            return -1;
        }
        ndigits++;
        if (ndigits > 16) {
            return -1;
        }
        v = (v << 4) | (uint64_t)d;
    }
    if (ndigits == 0) {
        return -1;
    }
    if (bits < 64 && (v >> bits) != 0) {
        return -1; /* value does not fit the element's width */
    }
    *out = v;
    return 0;
}

int hex_parse_bytes(const char *s, unsigned char **out, size_t *outlen)
{
    size_t n = 0;
    size_t i;
    unsigned char *buf;

    if (s == NULL) {
        return -1;
    }
    for (i = 0; s[i] != '\0'; i++) {
        if (s[i] == '_') {
            continue;
        }
        if (hex_digit(s[i]) < 0) {
            return -1;
        }
        n++;
    }
    if ((n & 1u) != 0) {
        return -1;
    }
    if (n == 0) {
        *out = NULL;
        *outlen = 0;
        return 0;
    }
    buf = xmalloc(n / 2);
    {
        size_t o = 0;
        int hi = -1;
        for (i = 0; s[i] != '\0'; i++) {
            int d;
            if (s[i] == '_') {
                continue;
            }
            d = hex_digit(s[i]);
            if (hi < 0) {
                hi = d;
            } else {
                buf[o++] = (unsigned char)((hi << 4) | d);
                hi = -1;
            }
        }
    }
    *out = buf;
    *outlen = n / 2;
    return 0;
}

char *hex_format_bytes(const unsigned char *b, size_t n)
{
    static const char digits[] = "0123456789ABCDEF";
    char *s = xmalloc(n * 2 + 1);
    size_t i;
    for (i = 0; i < n; i++) {
        s[i * 2] = digits[(b[i] >> 4) & 0xFu];
        s[i * 2 + 1] = digits[b[i] & 0xFu];
    }
    s[n * 2] = '\0';
    return s;
}
