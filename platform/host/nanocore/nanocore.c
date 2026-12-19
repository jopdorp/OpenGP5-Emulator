/* The LIVTRA NanoCore as a QEMU machine (nanocore/, hw/riscv/nanocore.c in the QEMU tree). Controls in the
 * machine's order. 44.1 kHz, 64-frame blocks as the stock firmware runs them. The CPU counts one instruction per
 * 2 ns (icount shift 1), near the 480 MHz core clock. */
#include "pedal.h"
#include "qemu_pedal.h"

static const struct pedal_control controls[] = {
    { "master", PEDAL_ENCODER }, { "master", PEDAL_BUTTON },
    { "selector", PEDAL_ENCODER }, { "selector", PEDAL_BUTTON },
    { "power", PEDAL_BUTTON },
    { "battery", PEDAL_KNOB, 0, 4095, 3400 },     /* GPAI channel 4, raw */
};

static const struct pedal_desc desc = {
    .name = "nanocore", .sample_rate = 48000, .block_frames = 64,
    .n_inputs = 1, .n_outputs = 3, .inputs = { "in" }, .outputs = { "jack", "phones_l", "phones_r" },
    .screen_w = 320, .screen_h = 240,
    .n_controls = sizeof controls / sizeof *controls, .controls = controls,
};

const struct pedal_desc *pedal_describe(void) { return &desc; }

static uint32_t rgb(const uint8_t *p)
{
    return p[0] | p[1] << 8 | p[2] << 16;
}

static const char *const args[] = { "-M", "nanocore", "-icount", "shift=1,sleep=off", 0 };

const struct qemu_pedal qemu_pedal = {
    .binary = "~/.cache/nanocore-qemu/build/qemu-system-riscv32", .args = args,
    .cycles_budget = 666667, .bytes_per_pixel = 4, .rgb = rgb,
};
