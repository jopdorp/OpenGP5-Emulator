/* A pedal that is a QEMU machine: qemu_pedal.c implements pedal.h by starting the machine and running it in
 * lock-step over the pedal link (the device side, pedal-link.c, sits in the QEMU tree). Each such pedal gives
 * pedal_describe() and this, in its own file (platform/host/blackbox/blackbox.c). */
#ifndef QEMU_PEDAL_H
#define QEMU_PEDAL_H

#include <stdint.h>

struct qemu_pedal {
    const char *binary;                         /* the QEMU program; a leading ~/ is the home directory */
    const char *const *args;                    /* machine and clock options; the link adds -machine link=, -kernel */
    uint32_t cycles_budget;                     /* guest instructions per audio block */
    unsigned bytes_per_pixel;                   /* the screen as the machine keeps it */
    uint32_t (*rgb)(const uint8_t *pixel);      /* one of its pixels as 0xRRGGBB */
};

extern const struct qemu_pedal qemu_pedal;

#endif
