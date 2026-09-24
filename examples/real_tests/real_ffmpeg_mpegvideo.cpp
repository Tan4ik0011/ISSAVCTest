/* mpegvideo.c — FFmpeg MPEG video encoder (simplified standalone compile) */
/* Stripped to make it parseable without FFmpeg internal headers */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
typedef int AVError;
#define AVERROR(e) (-(e))
#define ENOMEM 12
#define EINVAL 22
#define AV_CODEC_FLAG_INTERLACED_ME (1 << 3)
#define FF_DEBUG_NOMC (1 << 1)
#define AV_CODEC_EXPORT_DATA_MVS (1 << 1)
#define FF_THREAD_SLICE (1 << 1)
#define MAX_THREADS 64
#define AV_PIX_FMT_NONE -1
#define CONFIG_MPEGVIDEODEC 0
#define FFALIGN(x, a) (((x) + (a) - 1) & ~((a) - 1))
#define FFMIN(a, b) ((a) < (b) ? (a) : (b))
#define av_cold
#define av_unused
#define av_assert1(cond) do { if (!(cond)) __builtin_trap(); } while(0)
#define av_assume(cond) do { if (!(cond)) __builtin_unreachable(); } while(0)
typedef struct { int i; } AVCodecContext;
typedef struct { int i; } MpegEncContext;
static inline void* av_mallocz(size_t s) { return calloc(1,s); }
static inline void av_freep(void* p) { if(p) { free(*(void**)p); *(void**)p = NULL; } }

// Simplified functions with loops
static void gray16(uint8_t *dst, const uint8_t *src, ptrdiff_t linesize, int h) {
    while(h--)
        for (int i = 0; i < 16; i++)
            dst[h*linesize + i] = 128;
}

static void gray8(uint8_t *dst, const uint8_t *src, ptrdiff_t linesize, int h) {
    while(h--)
        for (int i = 0; i < 8; i++)
            dst[h*linesize + i] = 128;
}

int test_simple_mpeg_block(int16_t* block, int stride, int N) {
    int sum = 0;
    for (int i = 0; i < N; i++)
        for (int j = 0; j < N; j++)
            sum += block[i * stride + j];
    return sum;
}
