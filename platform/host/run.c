/* The offline front end (tools/simulate.py builds and runs this with one pedal.h backend):
 *
 *   sim --describe
 *   sim <events> <in.raw> <out.raw> <shot dir> <seconds> <image> [backend args...]
 * in.raw and out.raw: int32, one channel per input / output jack, interleaved. Events, one per line, times in ms:
 *   <ms> control <index> <value> | <ms> shot <name> | <ms> <a line for pedal_command> */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pedal.h"

static void shot(struct pedal *p, const struct pedal_desc *d, const char *dir, const char *name)
{
    char path[1024];
    uint32_t *px = malloc(sizeof *px * d->screen_w * d->screen_h), lights[PEDAL_MAX_JACKS];
    FILE *f;
    snprintf(path, sizeof path, "%s/%s.ppm", dir, name);
    pedal_screen(p, px, lights);
    if ((f = fopen(path, "wb"))) {
        fprintf(f, "P6 %u %u 255\n", d->screen_w, d->screen_h);
        for (unsigned i = 0; i < d->screen_w * d->screen_h; i++) { fputc(px[i] >> 16, f); fputc((px[i] >> 8) & 255, f); fputc(px[i] & 255, f); }
        fclose(f);
    } else fprintf(stderr, "can't write %s\n", path);
    free(px);
}

static void describe(const struct pedal_desc *d)
{
    static const char *const kinds[] = { "button", "encoder", "knob" };
    printf("name %s\nrate %u\nblock %u\nscreen %u %u\ninputs", d->name, d->sample_rate, d->block_frames, d->screen_w, d->screen_h);
    for (unsigned i = 0; i < d->n_inputs; i++) printf(" %s", d->inputs[i]);
    printf("\noutputs");
    for (unsigned i = 0; i < d->n_outputs; i++) printf(" %s", d->outputs[i]);
    printf("\n");
    for (unsigned i = 0; i < d->n_controls; i++) {
        const struct pedal_control *c = &d->controls[i];
        printf("control %s %s %d %d %d\n", c->name, kinds[c->kind], c->min, c->max, c->initial);
    }
}

int main(int argc, char **argv)
{
    const struct pedal_desc *d = pedal_describe();
    if (argc == 2 && !strcmp(argv[1], "--describe")) { describe(d); return 0; }
    if (argc < 7) { fprintf(stderr, "usage: sim --describe | sim <events> <in.raw> <out.raw> <shot dir> <seconds> <image> [backend args]\n"); return 2; }
    FILE *ev = fopen(argv[1], "r"), *fin = fopen(argv[2], "rb"), *fout = fopen(argv[3], "wb");
    if (!ev || !fin || !fout) { fprintf(stderr, "can't open the events, in or out file\n"); return 2; }
    struct pedal *p = pedal_create(argv[6], argc - 7, argv + 7);
    if (!p) return 2;
    unsigned n = d->block_frames, ni = d->n_inputs, no = d->n_outputs;
    int32_t *in = malloc(sizeof *in * n * ni), *out = malloc(sizeof *out * n * no);
    uint64_t total = (uint64_t)(atof(argv[5]) * d->sample_rate / n + 0.5), blocks;
    char line[256], name[200];
    long next_ms = -1;
    int failed = 0;

    for (blocks = 0; blocks < total; blocks++) {
        uint32_t now_ms = (uint32_t)(blocks * n * 1000u / d->sample_rate);
        for (;;) {
            if (next_ms < 0) {
                int at = 0;
                if (!fgets(line, sizeof line, ev)) { next_ms = 0x7FFFFFFF; break; }
                if (sscanf(line, "%ld %n", &next_ms, &at) != 1) { next_ms = -1; continue; }
                memmove(line, line + at, strlen(line + at) + 1);
                line[strcspn(line, "\n")] = 0;
            }
            if (next_ms > (long)now_ms) break;
            unsigned c; int v;
            if (sscanf(line, "control %u %d", &c, &v) == 2 && c < d->n_controls) pedal_set(p, c, v);
            else if (sscanf(line, "shot %199s", name) == 1) shot(p, d, argv[4], name);
            else if (pedal_command(p, line)) fprintf(stderr, "unknown event '%s'\n", line);
            next_ms = -1;
        }
        size_t got = fread(in, sizeof *in * ni, n, fin);
        if (got < n) memset(in + got * ni, 0, (n - got) * ni * sizeof *in);
        if ((failed = pedal_run(p, in, out, n))) break;
        fwrite(out, sizeof *out * no, n, fout);
    }
    if (!failed) {
        struct pedal_counters k;
        shot(p, d, argv[4], "end");
        pedal_counters(p, &k);
        if (k.cycles_budget)
            fprintf(stderr, "%llu blocks, %llu late, worst %u cycles of %u a block\n", (unsigned long long)k.blocks,
                    (unsigned long long)k.late_blocks, k.cycles_max, k.cycles_budget);
    }
    pedal_destroy(p);
    free(in); free(out);
    fclose(fout);
    return failed ? 3 : 0;
}
