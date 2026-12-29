/* Representative functional check for the s1113 split pattern. */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define MAX_LEN 32000

static void original(float *a, const float *b, int n) {
    for (int i = 0; i < n; i++) {
        a[i] = a[n / 2] + b[i];
    }
}

static void split(float *a, const float *b, int n) {
    const int mid = n / 2;
    float before = a[mid];
    for (int i = 0; i < mid; i++) {
        a[i] = before + b[i];
    }
    a[mid] = before + b[mid];
    float after = a[mid];
    for (int i = mid + 1; i < n; i++) {
        a[i] = after + b[i];
    }
}

static uint32_t next(uint32_t *state) {
    *state = *state * UINT32_C(1664525) + UINT32_C(1013904223);
    return *state;
}

int main(void) {
    static float baseline[MAX_LEN], candidate[MAX_LEN], b[MAX_LEN];
    const int lengths[] = {1, 2, 3, 31, 32, 33, 40, 320, MAX_LEN};
    uint32_t state = 1;
    for (unsigned trial = 0; trial < 64; trial++) {
        for (unsigned k = 0; k < sizeof(lengths) / sizeof(lengths[0]); k++) {
            int n = lengths[k];
            for (int i = 0; i < n; i++) {
                baseline[i] = (float)(int)(next(&state) % 2001) / 8.0f;
                candidate[i] = baseline[i];
                b[i] = (float)(int)(next(&state) % 2001) / 16.0f;
            }
            original(baseline, b, n);
            split(candidate, b, n);
            if (memcmp(baseline, candidate, (size_t)n * sizeof(float)) != 0) {
                fprintf(stderr, "mismatch trial=%u n=%d\n", trial, n);
                return 1;
            }
        }
    }
    puts("s1113 split: 576 exact array comparisons passed");
    return 0;
}
