#include <SDL.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "live.h"
#include "font5x7.h"

/* The window, laid out from the pedal's description: the screen, then encoders and knobs in rows of four (keys
 * Q/W, E/R, ...), buttons in rows of three (keys 1, 2, ...), the lights. */
enum { WIDTH = 912, ROTARIES = 4, BUTTONS = 3, DRAG_STEP = 8 };
enum { MOUSE = 1, KEY = 2 };

static const uint32_t ink = 0xe8edf3, muted = 0xa0abb9, accent = 0x73d2c3;
static const char rotary_keys[] = "qwertyasdfghzxcv", button_keys[] = "1234567890";
static const struct pedal_desc *desc;
static SDL_Rect lcd, demo;
static int height, rotary_index[PEDAL_MAX_CONTROLS], button_index[PEDAL_MAX_CONTROLS], n_rotaries, n_buttons;
static int lights_y;

struct ui_state {
    int rotation[PEDAL_MAX_CONTROLS];               /* encoders: detents mod 16; knobs: the value */
    unsigned pressed[PEDAL_MAX_CONTROLS];
    int knob, button, delta, click;
    bool dragged, demo_playing;
};

static int knob_x(int r) { return 576 + r % ROTARIES * 88; }
static int knob_y(int r) { return 161 + r / ROTARIES * 110; }
static SDL_Rect button_rect(int b)
{
    int top = n_rotaries ? knob_y(n_rotaries - 1) + 90 : 132;
    return (SDL_Rect){ 531 + b % BUTTONS * 122, top + b / BUTTONS * 54, 110, 42 };
}

static void layout(void)
{
    int s = SDL_min(480 / (int)desc->screen_w, 384 / (int)desc->screen_h);
    if (s < 1) s = 1;
    lcd = (SDL_Rect){ 24, 74, (int)desc->screen_w * s, (int)desc->screen_h * s };
    for (unsigned i = 0; i < desc->n_controls; i++)
        if (desc->controls[i].kind == PEDAL_BUTTON) button_index[n_buttons++] = (int)i;
        else rotary_index[n_rotaries++] = (int)i;
    lights_y = n_buttons ? button_rect(n_buttons - 1).y + 60 : n_rotaries ? knob_y(n_rotaries - 1) + 90 : 132;
    demo = (SDL_Rect){ 715, lights_y - 4, 172, 42 };
    height = SDL_max(lcd.y + lcd.h + 4, SDL_max(demo.y + demo.h, lights_y + 24 * (int)desc->n_lights)) + 58;
}

static void color(SDL_Renderer *r, uint32_t rgb)
{
    SDL_SetRenderDrawColor(r, (uint8_t)(rgb >> 16), (uint8_t)(rgb >> 8), (uint8_t)rgb, 255);
}

static void fill(SDL_Renderer *r, int x, int y, int w, int h, uint32_t rgb)
{
    SDL_Rect rect = { x, y, w, h };
    color(r, rgb);
    SDL_RenderFillRect(r, &rect);
}

static void text(SDL_Renderer *r, int x, int y, int scale, uint32_t rgb, const char *s)
{
    color(r, rgb);
    while (*s && x + 5 * scale < WIDTH) {
        unsigned char c = (unsigned char)*s++;
        if (c < 0x20 || c > GP5_FONT5X7_LAST) c = '?';
        for (int col = 0; col < 5; col++)
            for (int row = 0; row < 7; row++)
                if (font[c - 0x20][col] & (1 << row)) {
                    SDL_Rect px = { x + col * scale, y + row * scale, scale, scale };
                    SDL_RenderFillRect(r, &px);
                }
        x += 6 * scale;
    }
}

static void center_text(SDL_Renderer *r, int x, int y, int scale, uint32_t rgb, const char *s)
{
    text(r, x - (int)strlen(s) * 3 * scale, y, scale, rgb, s);
}

static void disk(SDL_Renderer *r, int x, int y, int radius, uint32_t rgb)
{
    color(r, rgb);
    for (int dy = -radius; dy <= radius; dy++) {
        int dx = (int)sqrt((double)(radius * radius - dy * dy));
        SDL_RenderDrawLine(r, x - dx, y + dy, x + dx, y + dy);
    }
}

static void label(const struct pedal_control *c, char *out)
{
    unsigned i = 0;
    for (; c->name[i] && i < 15; i++) out[i] = (char)(c->name[i] >= 'a' && c->name[i] <= 'z' ? c->name[i] - 32 : c->name[i]);
    out[i] = 0;
    for (unsigned j = 0; c->kind == PEDAL_BUTTON && j < desc->n_controls; j++)
        if (desc->controls[j].kind != PEDAL_BUTTON && !strcmp(desc->controls[j].name, c->name)) strcat(out, " PUSH");
}

static void redraw(SDL_Renderer *r, SDL_Texture *screen, const char *title,
                   const struct ui_state *ui, const char *client)
{
    uint32_t pixels[desc->screen_w * desc->screen_h], lights[PEDAL_MAX_JACKS];
    struct pedal_counters counters;
    char line[160], name[24];
    sim_live_screen(pixels, lights, &counters);
    SDL_UpdateTexture(screen, NULL, pixels, (int)desc->screen_w * (int)sizeof pixels[0]);
    color(r, 0x14181e);
    SDL_RenderClear(r);
    fill(r, lcd.x - 4, lcd.y - 4, lcd.w + 8, lcd.h + 8, 0x303843);
    SDL_RenderCopy(r, screen, NULL, &lcd);
    text(r, 24, 24, 3, ink, title);
    text(r, 531, 76, 2, ink, "Controls");
    text(r, 531, 104, 2, muted, "Scroll or drag to turn");
    for (int i = 0; i < n_rotaries; i++) {
        const struct pedal_control *c = &desc->controls[rotary_index[i]];
        int x = knob_x(i), y = knob_y(i);
        double angle = c->kind == PEDAL_KNOB
            ? (ui->rotation[i] - c->min) * 4.71238898 / (c->max > c->min ? c->max - c->min : 1) - 2.35619449
            : ui->rotation[i] * (6.283185307179586 / 16.0);
        disk(r, x, y, 25, ui->knob == i ? accent : 0x536173);
        disk(r, x, y, 22, 0x2b3440);
        disk(r, x + (int)(15.0 * sin(angle)), y - (int)(15.0 * cos(angle)), 2, ink);
        text(r, x - 39, y - 6, 2, muted, "-");
        text(r, x + 29, y - 6, 2, muted, "+");
        label(c, name);
        center_text(r, x, y + 37, 2, ink, name);
        if (2 * i + 1 < (int)sizeof rotary_keys - 1) {
            snprintf(line, sizeof line, "%c / %c", rotary_keys[2 * i] - 32, rotary_keys[2 * i + 1] - 32);
            center_text(r, x, y + 58, 1, muted, line);
        }
    }
    for (int i = 0; i < n_buttons; i++) {
        SDL_Rect button = button_rect(i);
        bool down = ui->pressed[i] != 0;
        label(&desc->controls[button_index[i]], name);
        if (i < (int)sizeof button_keys - 1) snprintf(line, sizeof line, "%s [%c]", name, button_keys[i]);
        else snprintf(line, sizeof line, "%s", name);
        fill(r, button.x, button.y, button.w, button.h, down ? accent : 0x2b3440);
        center_text(r, button.x + button.w / 2, button.y + (button.h - 14) / 2, strlen(line) > 9 ? 1 : 2,
                    down ? 0x14221f : ink, line);
    }
    for (unsigned i = 0; i < desc->n_lights; i++) {
        disk(r, 538, lights_y + 6 + 24 * (int)i, 5, lights[i]);
        text(r, 553, lights_y + 24 * (int)i, 2, muted, desc->lights[i]);
    }
    if (sim_live_demo_available()) {
        bool playing = ui->demo_playing;
        int x = demo.x + demo.w / 2;
        fill(r, demo.x, demo.y, demo.w, demo.h, playing ? accent : 0x2b3440);
        center_text(r, x, demo.y + 7, 2, playing ? 0x14221f : ink,
                    playing ? "Stop Sample" : "Play Sample");
        center_text(r, x, demo.y + 27, 1, playing ? 0x14221f : muted, "[SPACE]");
    }
    fill(r, 24, height - 46, WIDTH - 48, 1, 0x303843);
    int n = snprintf(line, sizeof line, "JACK: %s |", client);
    for (unsigned i = 0; i < desc->n_inputs + desc->n_outputs && n < (int)sizeof line; i++)
        n += snprintf(line + n, sizeof line - n, " %s", i < desc->n_inputs ? desc->inputs[i] : desc->outputs[i - desc->n_inputs]);
    if (n < (int)sizeof line)
        n += snprintf(line + n, sizeof line - n, " | underruns %u", sim_live_underruns());
    if (counters.cycles_budget && n < (int)sizeof line)
        snprintf(line + n, sizeof line - n, " | late %llu", (unsigned long long)counters.late_blocks);
    text(r, 24, height - 30, 2, muted, line);
    SDL_RenderPresent(r);
}

static void turn(struct ui_state *ui, int index, int change)
{
    const struct pedal_control *c = &desc->controls[rotary_index[index]];
    if (!change) return;
    if (c->kind == PEDAL_KNOB) {
        int step = SDL_max(1, (c->max - c->min) / 32);
        ui->rotation[index] = SDL_clamp(ui->rotation[index] + change * step, c->min, c->max);
        sim_live_control(rotary_index[index], ui->rotation[index]);
        return;
    }
    ui->rotation[index] = (ui->rotation[index] + change % 16) % 16;
    sim_live_control(rotary_index[index], change);
}

static void press(struct ui_state *ui, int index, unsigned source, bool down)
{
    bool was = ui->pressed[index] != 0;
    if (down) ui->pressed[index] |= source;
    else ui->pressed[index] &= ~source;
    bool now = ui->pressed[index] != 0;
    if (was != now) sim_live_control(button_index[index], now);
}

static int hit_knob(int x, int y)
{
    for (int i = 0; i < n_rotaries; i++)
        if (x >= knob_x(i) - 44 && x < knob_x(i) + 44 && y >= knob_y(i) - 29 && y < knob_y(i) + 73) return i;
    return -1;
}

static void mouse_button(struct ui_state *ui, const SDL_MouseButtonEvent *event)
{
    if (event->button != SDL_BUTTON_LEFT) return;
    if (event->type == SDL_MOUSEBUTTONUP) {
        if (ui->button >= 0) press(ui, ui->button, MOUSE, false);
        if (ui->knob >= 0 && !ui->dragged) turn(ui, ui->knob, ui->click);
        ui->button = ui->knob = -1;
        SDL_CaptureMouse(SDL_FALSE);
        return;
    }
    SDL_Point point = { event->x, event->y };
    if (SDL_PointInRect(&point, &demo) && sim_live_demo_available()) {
        sim_live_control(SIM_DEMO, !ui->demo_playing);
        return;
    }
    for (int i = 0; i < n_buttons; i++) {
        SDL_Rect rect = button_rect(i);
        if (!SDL_PointInRect(&point, &rect)) continue;
        ui->button = (int)i;
        press(ui, ui->button, MOUSE, true);
        SDL_CaptureMouse(SDL_TRUE);
        return;
    }
    ui->knob = hit_knob(event->x, event->y);
    if (ui->knob < 0) return;
    ui->click = event->x < knob_x(ui->knob) ? -1 : 1;
    ui->delta = 0;
    ui->dragged = false;
    SDL_CaptureMouse(SDL_TRUE);
}

static bool handle(SDL_Renderer *r, struct ui_state *ui, const SDL_Event *event)
{
    switch (event->type) {
    case SDL_QUIT:
        return false;
    case SDL_KEYDOWN:
    case SDL_KEYUP: {
        SDL_Keycode key = event->key.keysym.sym;
        bool down = event->type == SDL_KEYDOWN;
        if (key == SDLK_ESCAPE && down) return false;
        if (key == SDLK_SPACE && down && !event->key.repeat && sim_live_demo_available())
            sim_live_control(SIM_DEMO, !ui->demo_playing);
        for (int i = 0; i < n_buttons && i < (int)sizeof button_keys - 1; i++)
            if (button_keys[i] == key) press(ui, i, KEY, down);
        for (int i = 0; down && i < n_rotaries && 2 * i + 1 < (int)sizeof rotary_keys - 1; i++) {
            if (rotary_keys[2 * i] == key) turn(ui, i, -1);
            if (rotary_keys[2 * i + 1] == key) turn(ui, i, 1);
        }
        break;
    }
    case SDL_MOUSEBUTTONDOWN:
    case SDL_MOUSEBUTTONUP:
        mouse_button(ui, &event->button);
        break;
    case SDL_MOUSEMOTION:
        if (ui->knob >= 0) {
            ui->delta -= event->motion.yrel;
            int steps = ui->delta / DRAG_STEP;
            if (steps) ui->dragged = true;
            ui->delta %= DRAG_STEP;
            turn(ui, ui->knob, steps);
        }
        break;
    case SDL_MOUSEWHEEL: {
        int x, y;
        float lx, ly;
        SDL_GetMouseState(&x, &y);
        SDL_RenderWindowToLogical(r, x, y, &lx, &ly);
        int index = hit_knob((int)lx, (int)ly);
        if (index >= 0) turn(ui, index, event->wheel.direction == SDL_MOUSEWHEEL_FLIPPED ?
                                        -event->wheel.y : event->wheel.y);
        break;
    }
    case SDL_WINDOWEVENT:
        if (event->window.event == SDL_WINDOWEVENT_CLOSE) return false;
        if (event->window.event == SDL_WINDOWEVENT_FOCUS_LOST) {
            for (int i = 0; i < n_buttons; i++) press(ui, i, MOUSE | KEY, false);
            ui->button = ui->knob = -1;
            SDL_CaptureMouse(SDL_FALSE);
        }
        break;
    }
    return true;
}

int sim_live_ui(const struct pedal_desc *d, const char *title, const char *client)
{
    desc = d;
    layout();
    if (SDL_Init(SDL_INIT_VIDEO) < 0) {
        fprintf(stderr, "SDL video: %s\n", SDL_GetError());
        return 1;
    }
    SDL_SetHint(SDL_HINT_RENDER_SCALE_QUALITY, "0");
    SDL_Window *window = SDL_CreateWindow(title, SDL_WINDOWPOS_CENTERED, SDL_WINDOWPOS_CENTERED,
                                         WIDTH, height, SDL_WINDOW_RESIZABLE | SDL_WINDOW_ALLOW_HIGHDPI);
    SDL_Renderer *renderer = window ? SDL_CreateRenderer(window, -1, 0) : NULL;
    SDL_Texture *screen = renderer ? SDL_CreateTexture(renderer, SDL_PIXELFORMAT_RGB888,
                                    SDL_TEXTUREACCESS_STREAMING, (int)d->screen_w, (int)d->screen_h) : NULL;
    int result = 0;
    if (!screen || SDL_RenderSetLogicalSize(renderer, WIDTH, height) < 0) {
        fprintf(stderr, "SDL display: %s\n", SDL_GetError());
        result = 1;
    } else {
        SDL_SetWindowMinimumSize(window, WIDTH * 2 / 3, height * 2 / 3);
        struct ui_state ui = { .button = -1, .knob = -1 };
        for (int i = 0; i < n_rotaries; i++) ui.rotation[i] = d->controls[rotary_index[i]].initial;
        bool show = true;
        while (show && sim_live_running()) {
            SDL_Event event;
            while (show && SDL_PollEvent(&event)) show = handle(renderer, &ui, &event);
            if (show) {
                ui.demo_playing = sim_live_demo_playing();
                redraw(renderer, screen, title, &ui, client);
                SDL_Delay(16);
            }
        }
        for (int i = 0; i < n_buttons; i++) press(&ui, i, MOUSE | KEY, false);
    }
    SDL_DestroyTexture(screen);
    SDL_DestroyRenderer(renderer);
    SDL_DestroyWindow(window);
    SDL_QuitSubSystem(SDL_INIT_VIDEO);
    return result;
}
