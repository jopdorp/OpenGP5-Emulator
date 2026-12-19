/* The live front end: a pedal.h backend between JACK ports, one per jack, and the window (live_ui.c).
 * A worker thread owns the pedal; the JACK callback only moves samples through two ring buffers and wakes it, so a
 * backend slower than real time costs silence and a counted underrun, never a late callback. That adds one JACK
 * period of latency, as every such hand-off does (JACK's capture_client, the ringbuffer docs).
 *   live <title> <demo.raw or -> <demo rate> <image> [backend args...] */
#include "live.h"

#include <jack/jack.h>
#include <jack/ringbuffer.h>
#include <samplerate.h>

#include <limits.h>
#include <math.h>
#include <pthread.h>
#include <semaphore.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define RING_FRAMES 16384u
#define CHUNK 256u
#define CONTROL_EVENTS 256u
#define SCREEN_READY 4u
#define Q31_SCALE 2147483648.0f

static const struct pedal_desc *desc;
static struct pedal *pedal;
static struct {
    jack_port_t *in[PEDAL_MAX_JACKS], *out[PEDAL_MAX_JACKS];
    jack_ringbuffer_t *in_ring, *out_ring;     /* float frames at the graph's rate: callback -> worker -> callback */
    sem_t wake;
    SRC_STATE *input_src, *output_src;
    unsigned firmware_rate, graph_rate, period, frames, ins, outs;
    atomic_uint requested_rate, underruns;
    unsigned screen_frames;
    double input_ratio, output_ratio;
    int32_t input[PEDAL_MAX_BLOCK * PEDAL_MAX_JACKS];
    unsigned input_used;
} audio;

static atomic_bool running, audio_error;
static struct {
    int32_t *samples;
    size_t count, position;
    atomic_bool playing;
} demo;
static struct {
    int control;
    int value;
} events[CONTROL_EVENTS];
static atomic_uint event_read, event_write;

/* Each side owns one screen. The exchange transfers ownership of the third. */
static struct {
    uint32_t *pixels, lights[PEDAL_MAX_JACKS];
    struct pedal_counters counters;
} screens[3];
static unsigned screen_write = 2, screen_read;
static atomic_uint screen_pending = 1;

bool sim_live_running(void)
{
    return atomic_load(&running);
}

unsigned sim_live_underruns(void)
{
    return atomic_load_explicit(&audio.underruns, memory_order_relaxed);
}

bool sim_live_demo_available(void)
{
    return demo.count != 0;
}

bool sim_live_demo_playing(void)
{
    return atomic_load_explicit(&demo.playing, memory_order_relaxed);
}

void sim_live_control(int control, int value)
{
    unsigned write = atomic_load_explicit(&event_write, memory_order_relaxed);
    unsigned read = atomic_load_explicit(&event_read, memory_order_acquire);
    if (write - read == CONTROL_EVENTS) return;
    events[write % CONTROL_EVENTS].control = control;
    events[write % CONTROL_EVENTS].value = value;
    atomic_store_explicit(&event_write, write + 1, memory_order_release);
}

void sim_live_screen(uint32_t *pixels, uint32_t *lights, struct pedal_counters *counters)
{
    if (atomic_load_explicit(&screen_pending, memory_order_acquire) & SCREEN_READY)
        screen_read = atomic_exchange_explicit(&screen_pending, screen_read, memory_order_acq_rel) & ~SCREEN_READY;
    memcpy(pixels, screens[screen_read].pixels, sizeof *pixels * desc->screen_w * desc->screen_h);
    memcpy(lights, screens[screen_read].lights, sizeof screens[screen_read].lights);
    *counters = screens[screen_read].counters;
}

static void publish_screen(void)
{
    pedal_screen(pedal, screens[screen_write].pixels, screens[screen_write].lights);
    pedal_counters(pedal, &screens[screen_write].counters);
    screen_write = atomic_exchange_explicit(&screen_pending, screen_write | SCREEN_READY, memory_order_acq_rel) & ~SCREEN_READY;
}

static void apply_controls(void)
{
    unsigned read = atomic_load_explicit(&event_read, memory_order_relaxed);
    unsigned write = atomic_load_explicit(&event_write, memory_order_acquire);
    while (read != write) {
        unsigned slot = read++ % CONTROL_EVENTS;
        if (events[slot].control == SIM_DEMO) {
            bool play = events[slot].value != 0;
            if (!sim_live_demo_available() || play == sim_live_demo_playing()) continue;
            demo.position = 0;
            atomic_store_explicit(&demo.playing, play, memory_order_relaxed);
        } else {
            pedal_set(pedal, (unsigned)events[slot].control, events[slot].value);
        }
    }
    atomic_store_explicit(&event_read, read, memory_order_release);
}

static bool queue_output(const float *samples, unsigned frames)
{
    size_t bytes = sizeof *samples * audio.outs * frames;
    return jack_ringbuffer_write_space(audio.out_ring) >= bytes &&
           jack_ringbuffer_write(audio.out_ring, (const char *)samples, bytes) == bytes;
}

static bool resample(SRC_STATE *src, double ratio, const float *input, unsigned frames,
                     unsigned channels, bool (*consume)(const float *, unsigned))
{
    float converted[PEDAL_MAX_BLOCK * PEDAL_MAX_JACKS];
    SRC_DATA data = {
        .data_in = input, .input_frames = frames,
        .data_out = converted, .output_frames = audio.frames, .src_ratio = ratio,
    };
    for (;;) {
        if (src_process(src, &data) || !consume(converted, (unsigned)data.output_frames_gen)) return false;
        data.data_in += data.input_frames_used * channels;
        data.input_frames -= data.input_frames_used;
        if (!data.input_frames && data.output_frames_gen < data.output_frames) return true;
        if (!data.input_frames_used && !data.output_frames_gen) return false;
    }
}

static int32_t q31(float sample)
{
    if (isnan(sample)) return 0;
    if (sample >= 1.0f) return INT32_MAX;
    if (sample <= -1.0f) return INT32_MIN;
    return (int32_t)(sample * Q31_SCALE);
}

static bool load_demo(const char *path, double ratio)
{
    if (!isfinite(ratio) || !src_is_valid_ratio(ratio)) return false;
    FILE *file = fopen(path, "rb");
    if (!file) return false;
    long bytes = fseek(file, 0, SEEK_END) == 0 ? ftell(file) : -1;
    if (bytes > 0 && bytes % sizeof *demo.samples == 0 && fseek(file, 0, SEEK_SET) == 0) {
        demo.samples = malloc(bytes);
        if (demo.samples && fread(demo.samples, 1, bytes, file) == (size_t)bytes)
            demo.count = bytes / sizeof *demo.samples;
    }
    fclose(file);
    if (!demo.count || ratio == 1.0) return demo.count != 0;

    double frames = ceil(demo.count * ratio);
    size_t limit = SIZE_MAX / sizeof(float);
    if (limit > INT_MAX) limit = INT_MAX;
    if (frames > limit || demo.count > limit) return false;
    float *input = malloc(demo.count * sizeof *input);
    float *output = malloc((size_t)frames * sizeof *output);
    SRC_DATA data = {
        .data_in = input, .input_frames = demo.count,
        .data_out = output, .output_frames = (long)frames,
        .src_ratio = ratio, .end_of_input = 1,
    };
    bool ok = false;
    if (input && output) {
        src_int_to_float_array(demo.samples, input, (int)demo.count);
        if (!src_simple(&data, SRC_SINC_FASTEST, 1) && data.output_frames_gen > 0) {
            int32_t *converted = realloc(demo.samples, (size_t)data.output_frames_gen * sizeof *converted);
            if (converted) {
                demo.samples = converted;
                demo.count = data.output_frames_gen;
                for (size_t i = 0; i < demo.count; i++) demo.samples[i] = q31(output[i]);
                ok = true;
            }
        }
    }
    free(output);
    free(input);
    return ok;
}

static bool feed_firmware(const float *samples, unsigned frames)
{
    bool playing = sim_live_demo_playing();
    for (unsigned i = 0; i < frames; i++) {
        int32_t *in = audio.input + audio.ins * audio.input_used++;
        for (unsigned c = 0; c < audio.ins; c++) in[c] = q31(samples[audio.ins * i + c]);
        if (playing) {                                  /* the demo replaces the first input */
            in[0] = demo.samples[demo.position++];
            if (demo.position == demo.count) {
                playing = false;
                atomic_store_explicit(&demo.playing, false, memory_order_relaxed);
            }
        }
        if (audio.input_used != audio.frames) continue;
        int32_t words[PEDAL_MAX_BLOCK * PEDAL_MAX_JACKS];
        float output[PEDAL_MAX_BLOCK * PEDAL_MAX_JACKS];
        if (pedal_run(pedal, audio.input, words, audio.frames)) return false;
        audio.input_used = 0;
        for (unsigned j = 0; j < audio.outs * audio.frames; j++)
            output[j] = (float)words[j] / Q31_SCALE;
        bool ok = audio.output_ratio == 1.0
            ? queue_output(output, audio.frames)
            : resample(audio.output_src, audio.output_ratio, output, audio.frames, audio.outs, queue_output);
        if (!ok) return false;
    }
    return true;
}

static bool configure_rate(unsigned rate)
{
    if (!rate) return false;
    double ratio = (double)rate / audio.firmware_rate;
    if (!src_is_valid_ratio(ratio) || !src_is_valid_ratio(1.0 / ratio)) return false;
    /* Prefill covers the worker's period, block assembly and filter lookahead across quantum changes. */
    unsigned delay = audio.period + audio.frames;
    if (rate != audio.firmware_rate) delay += (unsigned)(3 * audio.frames * ratio + 1);
    if (delay + audio.period >= RING_FRAMES) return false;
    if (src_reset(audio.input_src) || src_reset(audio.output_src) ||
        src_set_ratio(audio.input_src, 1.0 / ratio) || src_set_ratio(audio.output_src, ratio))
        return false;
    audio.graph_rate = rate;
    audio.input_ratio = 1.0 / ratio;
    audio.output_ratio = ratio;
    audio.input_used = 0;
    float silence[CHUNK * PEDAL_MAX_JACKS] = { 0 };
    for (unsigned n; delay; delay -= n)
        if (!queue_output(silence, n = delay < CHUNK ? delay : CHUNK)) return false;
    return true;
}

static bool work(void)
{
    unsigned rate = atomic_load_explicit(&audio.requested_rate, memory_order_acquire);
    if (rate != audio.graph_rate && !configure_rate(rate)) return false;
    apply_controls();
    float input[CHUNK * PEDAL_MAX_JACKS];
    size_t frame = sizeof *input * audio.ins, frames;
    while ((frames = jack_ringbuffer_read_space(audio.in_ring) / frame)) {
        if (frames > CHUNK) frames = CHUNK;
        jack_ringbuffer_read(audio.in_ring, (char *)input, frames * frame);
        bool ok = audio.input_ratio == 1.0
            ? feed_firmware(input, (unsigned)frames)
            : resample(audio.input_src, audio.input_ratio, input, (unsigned)frames, audio.ins, feed_firmware);
        if (!ok) return false;
        audio.screen_frames += (unsigned)frames;
    }
    if (audio.screen_frames >= rate / 30) {
        audio.screen_frames = 0;
        publish_screen();
    }
    return true;
}

static void stop_on_error(void)
{
    atomic_store(&audio_error, true);
    atomic_store(&running, false);
}

static void *worker(void *unused)
{
    (void)unused;
    while (sem_wait(&audio.wake), sim_live_running())
        if (!work()) stop_on_error();
    return NULL;
}

static int process(jack_nframes_t frames, void *unused)
{
    (void)unused;
    const float *inputs[PEDAL_MAX_JACKS];
    float *outputs[PEDAL_MAX_JACKS], buffer[CHUNK * PEDAL_MAX_JACKS];
    bool short_of_audio = false;
    for (unsigned c = 0; c < audio.ins; c++) inputs[c] = jack_port_get_buffer(audio.in[c], frames);
    for (unsigned c = 0; c < audio.outs; c++) outputs[c] = jack_port_get_buffer(audio.out[c], frames);
    for (jack_nframes_t at = 0; at < frames;) {
        unsigned chunk = frames - at > CHUNK ? CHUNK : frames - at, got = 0;
        size_t in_bytes = sizeof *buffer * audio.ins * chunk, frame_out = sizeof *buffer * audio.outs;
        for (unsigned i = 0; i < chunk; i++)
            for (unsigned c = 0; c < audio.ins; c++) buffer[audio.ins * i + c] = inputs[c][at + i];
        if (sim_live_running() && jack_ringbuffer_write_space(audio.in_ring) >= in_bytes)
            jack_ringbuffer_write(audio.in_ring, (const char *)buffer, in_bytes);
        else short_of_audio = true;
        if (desc->realtime && sim_live_running() && !work()) stop_on_error();
        if (sim_live_running()) got = (unsigned)(jack_ringbuffer_read(audio.out_ring, (char *)buffer, chunk * frame_out) / frame_out);
        short_of_audio |= got < chunk;
        for (unsigned i = 0; i < chunk; i++, at++)
            for (unsigned c = 0; c < audio.outs; c++) outputs[c][at] = i < got ? buffer[audio.outs * i + c] : 0.0f;
    }
    if (short_of_audio && sim_live_running()) atomic_fetch_add_explicit(&audio.underruns, 1, memory_order_relaxed);
    sem_post(&audio.wake);
    return 0;
}

static int rate_changed(jack_nframes_t rate, void *unused)
{
    (void)unused;
    atomic_store_explicit(&audio.requested_rate, rate, memory_order_release);
    return 0;
}

static void shutdown(void *unused)
{
    (void)unused;
    atomic_store(&running, false);
}

int main(int argc, char **argv)
{
    if (argc < 5) {
        fprintf(stderr, "usage: %s title demo.raw|- demo_rate image [backend args]\n", argv[0]);
        return 2;
    }
    desc = pedal_describe();
    if (desc->block_frames > PEDAL_MAX_BLOCK || desc->n_inputs > PEDAL_MAX_JACKS || desc->n_outputs > PEDAL_MAX_JACKS ||
        desc->n_lights > PEDAL_MAX_JACKS || desc->n_controls > PEDAL_MAX_CONTROLS) {
        fprintf(stderr, "%s: more blocks, jacks, lights or controls than pedal.h allows\n", desc->name);
        return 2;
    }
    if (!(pedal = pedal_create(argv[4], argc - 5, argv + 5))) return 1;
    audio.firmware_rate = desc->sample_rate;
    audio.frames = desc->block_frames;
    audio.ins = desc->n_inputs;
    audio.outs = desc->n_outputs;
    for (unsigned i = 0; i < 3; i++) screens[i].pixels = calloc(desc->screen_w * desc->screen_h, sizeof *screens[i].pixels);
    if (strcmp(argv[2], "-") && !load_demo(argv[2], audio.firmware_rate / strtod(argv[3], NULL))) {
        fprintf(stderr, "Could not load the demo sample\n");
        free(demo.samples);
        pedal_destroy(pedal);
        return 1;
    }
    jack_status_t status;
    jack_client_t *client = jack_client_open(desc->name, JackNoStartServer | JackUseExactName, &status);
    if (!client) {
        fprintf(stderr, "Could not open the JACK client (status 0x%x)\n", (unsigned)status);
        free(demo.samples);
        pedal_destroy(pedal);
        return 1;
    }

    int result = 1;
    int src_error_code;
    bool worker_started = false;
    pthread_t worker_thread;
    audio.period = desc->realtime ? 0 : jack_get_buffer_size(client);
    audio.in_ring = jack_ringbuffer_create(sizeof(float) * audio.ins * RING_FRAMES);
    audio.out_ring = jack_ringbuffer_create(sizeof(float) * audio.outs * RING_FRAMES);
    if (!audio.in_ring || !audio.out_ring || sem_init(&audio.wake, 0, 0)) goto close;
    audio.input_src = src_new(SRC_SINC_FASTEST, (int)audio.ins, &src_error_code);
    if (audio.input_src) audio.output_src = src_new(SRC_SINC_FASTEST, (int)audio.outs, &src_error_code);
    if (!audio.input_src || !audio.output_src) {
        fprintf(stderr, "Could not initialize the audio resampler: %s\n", src_strerror(src_error_code));
        goto close;
    }

    unsigned rate = jack_get_sample_rate(client);
    atomic_store(&audio.requested_rate, rate);
    if (!configure_rate(rate)) {
        fprintf(stderr, "Could not convert JACK rate %u to firmware rate %u\n", rate, audio.firmware_rate);
        goto close;
    }
    bool ports = true;
    for (unsigned c = 0; c < audio.ins; c++)
        ports &= (audio.in[c] = jack_port_register(client, desc->inputs[c], JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0)) != NULL;
    for (unsigned c = 0; c < audio.outs; c++)
        ports &= (audio.out[c] = jack_port_register(client, desc->outputs[c], JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0)) != NULL;
    if (!ports || jack_set_process_callback(client, process, NULL) ||
        jack_set_sample_rate_callback(client, rate_changed, NULL)) {
        fprintf(stderr, "Could not register JACK ports and callbacks\n");
        goto close;
    }
    jack_on_shutdown(client, shutdown, NULL);
    publish_screen();
    atomic_store(&running, true);
    if ((!desc->realtime && !(worker_started = !pthread_create(&worker_thread, NULL, worker, NULL))) || jack_activate(client)) {
        fprintf(stderr, "Could not activate the JACK client\n");
        goto close;
    }

    fprintf(stderr, "%s at %u Hz (firmware %u Hz)\n", jack_get_client_name(client), rate, audio.firmware_rate);
    result = sim_live_ui(desc, argv[1], jack_get_client_name(client));
    if (atomic_load(&audio_error)) {
        fprintf(stderr, "The JACK audio stream stopped processing\n");
        result = 1;
    }

close:
    atomic_store(&running, false);
    jack_client_close(client);
    if (worker_started) { sem_post(&audio.wake); pthread_join(worker_thread, NULL); }
    if (audio.in_ring) jack_ringbuffer_free(audio.in_ring);
    if (audio.out_ring) jack_ringbuffer_free(audio.out_ring);
    src_delete(audio.output_src);
    src_delete(audio.input_src);
    free(demo.samples);
    pedal_destroy(pedal);
    return result;
}
