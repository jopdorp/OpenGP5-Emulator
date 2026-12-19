/* A pedal on the emulator platform: what a backend implements, and all the shared front ends (platform/host/run.c
 * offline, live.c + live_ui.c with JACK and a window) use. tools/simulate.py links one backend with one front end.
 *
 * A backend is the whole machine: the firmware's own code runs, and the backend's models of the codec, I2S/DMA,
 * display and controls take and give the samples, the pixels and the control changes below. It can run in this
 * process (the GP-5/GP-50 host simulator, a Unicorn CPU) or drive an emulator process (QEMU) through a shim.
 *
 * Audio is int32, full scale = 1 << 31, interleaved by frame: one channel per jack, in the order the
 * description lists them. Every call for one pedal comes from one thread at a time, and any call may block.
 * The backend starts every control at its `initial`; the front ends only display it. Control names are lowercase.
 * After pedal_run returns -1 the only allowed call is pedal_destroy. */
#ifndef PEDAL_H
#define PEDAL_H

#include <stdint.h>

#define PEDAL_MAX_JACKS 8                       /* inputs, outputs and lights each */
#define PEDAL_MAX_BLOCK 1024                    /* frames */
#define PEDAL_MAX_CONTROLS 32

enum pedal_control_kind {
    PEDAL_BUTTON,                               /* footswitches and buttons: value 1 down, 0 up */
    PEDAL_ENCODER,                              /* value: detents turned since the last call, negative back */
    PEDAL_KNOB,                                 /* value: absolute position, min..max */
};

struct pedal_control {
    const char *name;                           /* script and window name; an encoder and its push share one */
    enum pedal_control_kind kind;
    int min, max, initial;                      /* min, max: knobs only */
};

struct pedal_desc {
    const char *name;                           /* also the JACK client name */
    unsigned sample_rate, block_frames;         /* the firmware's audio block; pedal_run takes multiples of it */
    unsigned n_inputs, n_outputs, n_lights;
    const char *inputs[PEDAL_MAX_JACKS];        /* one per physical jack channel: "in", "line_l", "phones_r" */
    const char *outputs[PEDAL_MAX_JACKS];
    const char *lights[PEDAL_MAX_JACKS];        /* LEDs */
    unsigned screen_w, screen_h;
    unsigned n_controls;
    const struct pedal_control *controls;
    int realtime;                               /* 1: calls never block and fit a real-time callback, so live runs the
                                                   pedal in the JACK callback, without the worker's extra period */
};

struct pedal_counters {
    uint64_t blocks, late_blocks;               /* late: a block that took more than cycles_budget */
    uint32_t cycles_max, cycles_budget;         /* CPU cycles (or instructions): the worst block since create, and the
                                                   most a block may take; budget 0: not counted */
};

struct pedal;

const struct pedal_desc *pedal_describe(void);

/* image: the firmware (an image file, or what the backend's build made of it); args: backend options from
 * tools/simulate.py. NULL on failure, with the reason on stderr. */
struct pedal *pedal_create(const char *image, int argc, char **argv);

/* frames: a multiple of block_frames; in: n_inputs channels, out: n_outputs channels. 0, or -1 if the machine
 * stopped (crash, fault: the reason on stderr). */
int pedal_run(struct pedal *p, const int32_t *in, int32_t *out, unsigned frames);

/* the screen as it shows now, 0xRRGGBB per pixel, row by row; and each light as 0xRRGGBB */
void pedal_screen(struct pedal *p, uint32_t *pixels, uint32_t *lights);

void pedal_set(struct pedal *p, unsigned control, int value);

/* a firmware-level script line the backend understands ("set 3 900", "preset_load 1"); -1 if not */
int pedal_command(struct pedal *p, const char *line);

void pedal_counters(struct pedal *p, struct pedal_counters *c);

/* saves what the pedal keeps across power-off (where pedal_create's args said) and frees everything */
void pedal_destroy(struct pedal *p);

#endif
