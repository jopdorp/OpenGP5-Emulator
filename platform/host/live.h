#ifndef GP5_HOST_LIVE_H
#define GP5_HOST_LIVE_H

#include <stdbool.h>
#include <stdint.h>
#include "pedal.h"

#define SIM_DEMO (-1)                   /* the control that plays or stops the demo clip */

int sim_live_ui(const struct pedal_desc *d, const char *title, const char *client);
void sim_live_control(int control, int value);
void sim_live_screen(uint32_t *pixels, uint32_t *lights, struct pedal_counters *counters);
bool sim_live_running(void);
unsigned sim_live_underruns(void);
bool sim_live_demo_available(void);
bool sim_live_demo_playing(void);

#endif
