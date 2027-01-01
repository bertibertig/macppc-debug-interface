/* Recording encoder, used by the client library and by the agent - see
   mdbrec.h. */
#include "mdbrec.h"
#include <Quickdraw.h>
#include <QDOffscreen.h>
#include <Timer.h>
#include <string.h>

#define NOINST __attribute__((no_instrument_function))
#define MAX_LINE 4096           /* bytes of a screen line we read: 1024 x 32 bit, 2048 x 16 bit */

static double gRaw[MAX_LINE / 8];                       /* one line out of video memory */
static unsigned long gLine[MAX_LINE / 8 + 8];           /* one line as 16-bit pixels */

NOINST unsigned long long MdrMicros(void)
{
    UnsignedWide w;
    Microseconds(&w);
    return ((unsigned long long)w.hi << 32) | w.lo;
}

NOINST static void Put32(unsigned char *p, unsigned long v) { *(unsigned long *)p = v; }

NOINST static void Header(unsigned char *p, char type, int key, unsigned long total, unsigned long payload,
                          unsigned long long us, unsigned long a, unsigned long b)
{
    Put32(p, 'MDRF');
    p[4] = type;
    p[5] = key;
    p[6] = p[7] = 0;
    Put32(p + 8, total);
    Put32(p + 12, payload);
    Put32(p + 16, (unsigned long)(us >> 32));
    Put32(p + 20, (unsigned long)us);
    Put32(p + 24, a);
    Put32(p + 28, b);
}

/* `need` contiguous bytes at the head, NULL = no room. The rest of the ring
   before its end is filled with a pad record if `need` does not fit there. */
NOINST static unsigned char *Reserve(MdrShared *r, unsigned long need)
{
    unsigned long at = r->head % r->size, left = r->size - at, used = r->head - r->tail;
    if (need <= left) return used + need <= r->size ? r->ring + at : NULL;
    if (used + left + need > r->size) return NULL;
    Header(r->ring + at, 'P', 0, left, 0, 0, 0, 0);
    r->head += left;
    return r->ring;
}

NOINST int MdrDue(MdrShared *r)
{
    return r->on && !r->full && MdrMicros() >= r->next;
}

NOINST int MdrBegin(MdrShared *r, int width, int height)
{
    int step = r->step, w, h, blocks;
    unsigned long need;
    r->pic = NULL;
    if (step < 1) step = width > 400 ? 2 : 1;
    for (;; step++) {
        w = (width / step) & ~15;
        h = height / step;
        if (w < 16 || h < 1 || step > 8) return 0;
        if ((unsigned long)w * h * 2 <= r->prevSize) break;
    }
    blocks = w / 16;
    need = MDR_HEADER + (unsigned long)h * ((blocks + 31) / 32 * 4 + w * 2) + MDR_HEADER;
    r->pic = Reserve(r, need & ~(unsigned long)(MDR_HEADER - 1));
    if (!r->pic) {
        r->dropped++;
        if (r->mode == MDR_BENCH) r->full = 1;
        r->next = MdrMicros() + r->interval;
        return 0;
    }
    r->picKey = r->prevW != w || r->prevH != h || r->prevStep != step;
    r->prevW = 0; /* until this picture is complete */
    r->picW = w; r->picH = h; r->picStep = step; r->picRow = 0;
    r->picChanged = 0;
    r->picCost = 0;
    r->picStart = MdrMicros();
    r->out = r->pic + MDR_HEADER;
    return 1;
}

/* The line as big-endian xRGB1555, every step-th pixel. */
NOINST static const unsigned long *GetLine(const unsigned char *src, int depth, int w, int step,
                                        const unsigned short *clut)
{
    unsigned short *out = (unsigned short *)gLine;
    int i;
    if (depth == 16) {
        const unsigned short *s = (const unsigned short *)src;
        if (step == 1) return (const unsigned long *)src;
        if (step == 2) {
            for (i = 0; i < w; i += 4, s += 8) {
                out[i] = s[0]; out[i + 1] = s[2]; out[i + 2] = s[4]; out[i + 3] = s[6];
            }
        } else {
            for (i = 0; i < w; i++, s += step) out[i] = *s;
        }
    } else if (depth == 32) {
        const unsigned long *s = (const unsigned long *)src;
        for (i = 0; i < w; i++, s += step) {
            unsigned long v = *s;
            out[i] = ((v >> 9) & 0x7C00) | ((v >> 6) & 0x3E0) | ((v >> 3) & 0x1F);
        }
    } else if (depth == 8) {
        for (i = 0; i < w; i++, src += step) out[i] = clut[*src];
    } else {
        int mask = (1 << depth) - 1;
        for (i = 0; i < w; i++) {
            long bit = (long)i * step * depth;
            out[i] = clut[(src[bit >> 3] >> (8 - depth - (bit & 7))) & mask];
        }
    }
    return gLine;
}

NOINST static void Palette(PixMapHandle pm, unsigned short *clut)
{
    CTabHandle ct = (**pm).pmTable;
    int n = ct ? (**ct).ctSize + 1 : 0;
    memset(clut, 0, 256 * sizeof *clut);
    for (int i = 0; i < n && i < 256; i++) {
        RGBColor c = (**ct).ctTable[i].rgb;
        clut[i] = ((c.red >> 1) & 0x7C00) | ((c.green >> 6) & 0x3E0) | (c.blue >> 11);
    }
}

NOINST int MdrRows(MdrShared *r, const void *pixels, long rowBytes, int depth, unsigned long maxMicros)
{
    static unsigned short clut[256];
    unsigned long long begin = MdrMicros(), now;
    int w = r->picW, step = r->picStep, blocks = w / 16, maskLongs = (blocks + 31) / 32;
    int screen = pixels == NULL;
    long bytes = 0;
    if (!r->pic) return 1;
    if (screen || depth <= 8) {
        PixMapHandle pm = (**GetMainDevice()).gdPMap;
        if (screen) {
            pixels = GetPixBaseAddr(pm);
            rowBytes = (**pm).rowBytes & 0x3FFF;
            depth = (**pm).pixelSize;
        }
        if (depth <= 8) Palette(pm, clut);
    }
    bytes = ((long)w * step * depth + 7) / 8;
    if (bytes > MAX_LINE) { r->pic = NULL; r->next = begin + 1000000; return 1; }
    while (r->picRow < r->picH) {
        const unsigned char *src = (const unsigned char *)pixels + (long)r->picRow * step * rowBytes;
        unsigned short *prev = r->prev + (long)r->picRow * w;
        unsigned long *mask = (unsigned long *)r->out, *out = mask + maskLongs;
        const unsigned long *s;
        unsigned long *p = (unsigned long *)prev;
        if (screen) { /* every read of video memory is a bus transfer: take 8 bytes each */
            const double *v = (const double *)src;
            int n = bytes / 8, i;
            for (i = 0; i < n; i++) gRaw[i] = v[i];
            if (bytes & 7) memcpy(gRaw + n, v + n, bytes & 7);
            src = (const unsigned char *)gRaw;
        }
        s = GetLine(src, depth, w, step, clut);
        for (int i = 0; i < maskLongs; i++) mask[i] = 0;
        for (int b = 0; b < blocks; b++, s += 8, p += 8) {
            if (!r->picKey && s[0] == p[0] && s[1] == p[1] && s[2] == p[2] && s[3] == p[3] &&
                s[4] == p[4] && s[5] == p[5] && s[6] == p[6] && s[7] == p[7]) continue;
            mask[b >> 5] |= 0x80000000UL >> (b & 31);
            out[0] = p[0] = s[0]; out[1] = p[1] = s[1]; out[2] = p[2] = s[2]; out[3] = p[3] = s[3];
            out[4] = p[4] = s[4]; out[5] = p[5] = s[5]; out[6] = p[6] = s[6]; out[7] = p[7] = s[7];
            out += 8;
            r->picChanged++;
        }
        r->out = (unsigned char *)out;
        r->picRow++;
        if (maxMicros && !(r->picRow & 7) && r->picRow < r->picH && MdrMicros() - begin >= maxMicros) {
            r->picCost += (unsigned long)(MdrMicros() - begin);
            return 0;
        }
    }
    now = MdrMicros();
    r->picCost += (unsigned long)(now - begin);
    if (r->picChanged) {
        unsigned long payload = r->out - r->pic - MDR_HEADER;
        unsigned long total = (MDR_HEADER + payload + MDR_HEADER - 1) & ~(unsigned long)(MDR_HEADER - 1);
        Header(r->pic, 'V', r->picKey, total, payload, r->picStart - r->start,
               ((unsigned long)w << 16) | r->picH, ((unsigned long)step << 16) |
               (r->picCost / 10 > 65535 ? 65535 : r->picCost / 10));
        r->head += total;
        r->frames++;
    } else {
        r->same++;
    }
    r->prevW = w; r->prevH = r->picH; r->prevStep = step;
    r->pic = NULL;
    r->cost += r->picCost;
    if (r->picCost > r->worst) r->worst = r->picCost;
    {   /* the rate asked for, unless the time it takes is over the budget */
        unsigned long long rate = r->next + r->interval; /* from the plan, not from now: late ones must not add up */
        unsigned long long rest = now + (unsigned long long)r->picCost * (1000 - r->budget) / r->budget;
        if (rate + r->interval < r->picStart) rate = r->picStart; /* far behind: no catching up */
        r->next = rate > rest ? rate : rest;
    }
    return 1;
}

NOINST static void FromAudio(MdrShared *r, unsigned long at, unsigned char *to, unsigned long n)
{
    unsigned long pos = at % r->audioSize, first = r->audioSize - pos;
    if (first > n) first = n;
    memcpy(to, r->audio + pos, first);
    memcpy(to + first, r->audio, n - first);
}

NOINST void MdrFlushAudio(MdrShared *r)
{
    if (!r->audio || r->pic) return; /* not into the middle of a picture */
    while (r->audioTail != r->audioHead) {
        unsigned long h[4]; /* time low, bytes, rate, channels << 16 | bits */
        unsigned char *out;
        unsigned long total;
        unsigned long long us;
        FromAudio(r, r->audioTail, (unsigned char *)h, sizeof h);
        total = (MDR_HEADER + h[1] + MDR_HEADER - 1) & ~(unsigned long)(MDR_HEADER - 1);
        out = Reserve(r, total);
        if (!out) { /* let go of the sound like of a picture */
            r->audioLost += h[1];
        } else {
            us = MdrMicros() - r->start; /* the low half was taken a moment ago */
            us -= (unsigned long)((unsigned long)us - h[0]);
            Header(out, 'A', 0, total, h[1], us, h[2], h[3]);
            FromAudio(r, r->audioTail + sizeof h, out + MDR_HEADER, h[1]);
            r->head += total;
        }
        r->audioTail += sizeof h + ((h[1] + 15) & ~15UL);
    }
}

NOINST void MdrEnd(MdrShared *r)
{
    unsigned char *out;
    r->pic = NULL;
    MdrFlushAudio(r);
    out = Reserve(r, MDR_HEADER);
    if (!out) return;
    Header(out, 'E', 0, MDR_HEADER, 0, MdrMicros() - r->start, r->frames, r->dropped);
    r->head += MDR_HEADER;
}
