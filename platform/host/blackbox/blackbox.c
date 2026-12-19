/* The M-VAVE ANN BlackBox as a QEMU machine (blackbox/, hw/pi32v2/blackbox.c in the QEMU tree). Controls in the
 * machine's order. 24 MHz / 544 = 44117.6 Hz, given as 44118 like the stock firmware; a host block is 128 frames.
 * One instruction per 2 ns across both cores (icount shift 1): QEMU runs them in turn on one clock, so each of
 * the stock firmware's two busy cores gets ~250 MIPS, near the chip's 240 MHz; a one-core image gets twice that. */
#include "pedal.h"
#include "qemu_pedal.h"

static const struct pedal_control controls[] = {
    { "master", PEDAL_KNOB, 0, 1023, 1023 },    /* SARADC channel 2 */
    { "battery", PEDAL_KNOB, 0, 1023, 620 },    /* half the pack: 620 = 4.0 V */
    { "home", PEDAL_BUTTON }, { "fx", PEDAL_BUTTON }, { "amp", PEDAL_BUTTON }, { "mod", PEDAL_BUTTON },
    { "left", PEDAL_BUTTON }, { "right", PEDAL_BUTTON }, { "para", PEDAL_BUTTON },
    { "dly", PEDAL_BUTTON }, { "rev", PEDAL_BUTTON }, { "cab", PEDAL_BUTTON },
    { "para", PEDAL_ENCODER },
};

static const struct pedal_desc desc = {
    .name = "blackbox", .sample_rate = 44118, .block_frames = 128,
    .n_inputs = 1, .n_outputs = 2, .inputs = { "in" }, .outputs = { "out_l", "out_r" },
    .screen_w = 240, .screen_h = 240,
    .n_controls = sizeof controls / sizeof *controls, .controls = controls,
};

const struct pedal_desc *pedal_describe(void) { return &desc; }

static uint32_t rgb565(const uint8_t *p)
{
    unsigned v = p[0] | p[1] << 8;
    return ((v >> 11) * 255 / 31) << 16 | ((v >> 5 & 63) * 255 / 63) << 8 | (v & 31) * 255 / 31;
}

static const char *const args[] = { "-M", "blackbox", "-icount", "shift=1,sleep=off", 0 };

const struct qemu_pedal qemu_pedal = {
    .binary = "~/.cache/blackbox-qemu/build/qemu-system-pi32v2", .args = args,
    .cycles_budget = 1450666, .bytes_per_pixel = 2, .rgb = rgb565,
};
