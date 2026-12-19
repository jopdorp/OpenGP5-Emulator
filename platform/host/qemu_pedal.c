/* pedal.h for a QEMU machine. pedal_create starts QEMU (qemu_pedal.h names it) on a Unix socket; every block
 * of audio is one exchange, so the guest's time only moves while the host feeds it and offline runs give the
 * same samples on every run. Messages {u32 type, u32 bytes, payload}, host order: 'A' audio in / {u64
 * instructions, u32 late blocks, audio out}, 'C' {control, value}, 'S' screen, 'M' {address, length} memory.
 * Backend args after the image go to QEMU as they are. pedal_command "peek ADDR LEN" prints guest memory. */
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "pedal.h"
#include "qemu_pedal.h"

struct pedal {
    int fd;
    pid_t pid;
    struct pedal_counters counters;
    uint64_t instructions;
    uint8_t *screen;
    size_t screen_bytes;
};

static int io(int fd, void *buf, size_t n, int out)
{
    for (size_t done = 0; done < n;) {
        ssize_t r = out ? send(fd, (char *)buf + done, n - done, MSG_NOSIGNAL) : read(fd, (char *)buf + done, n - done);
        if (r <= 0 && !(r < 0 && errno == EINTR)) return -1;
        if (r > 0) done += r;
    }
    return 0;
}

static int send_msg(struct pedal *p, uint32_t type, const void *payload, uint32_t bytes)
{
    uint32_t h[2] = { type, bytes };
    return io(p->fd, h, sizeof h, 1) || io(p->fd, (void *)payload, bytes, 1) ? -1 : 0;
}

/* the reply of the given type into buf (bytes long), -1 if QEMU went away or answered otherwise */
static int reply(struct pedal *p, uint32_t type, void *buf, uint32_t bytes)
{
    uint32_t h[2];
    if (io(p->fd, h, sizeof h, 0) || h[0] != type || h[1] != bytes || io(p->fd, buf, bytes, 0)) {
        fprintf(stderr, "the QEMU machine stopped\n");
        return -1;
    }
    return 0;
}

struct pedal *pedal_create(const char *image, int argc, char **argv)
{
    const struct pedal_desc *d = pedal_describe();
    struct sockaddr_un addr = { .sun_family = AF_UNIX };
    char dir[] = "/tmp/qemu-pedal-XXXXXX", link[sizeof addr.sun_path + 8], binary[1024];
    const char *home = getenv("HOME");
    struct pedal *p = calloc(1, sizeof *p);
    int listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0), n = 0, nargs = 0;
    struct pollfd wait = { .events = POLLIN };

    p->fd = p->pid = -1;
    if (!mkdtemp(dir)) { perror("mkdtemp"); close(listener); pedal_destroy(p); return NULL; }
    snprintf(addr.sun_path, sizeof addr.sun_path, "%s/link", dir);
    snprintf(link, sizeof link, "link=%s", addr.sun_path);
    snprintf(binary, sizeof binary, "%s%s", strncmp(qemu_pedal.binary, "~/", 2) ? "" : home,
             qemu_pedal.binary + (strncmp(qemu_pedal.binary, "~/", 2) ? 0 : 1));

    const char *fixed[] = { "-machine", link, "-kernel", image, "-display", "none", "-monitor", "none",
                            "-serial", "none", "-nodefaults" };
    while (qemu_pedal.args[nargs]) nargs++;
    char **qargv = calloc(1 + nargs + sizeof fixed / sizeof *fixed + argc + 1, sizeof *qargv);
    qargv[n++] = binary;
    for (const char *const *a = qemu_pedal.args; *a; a++) qargv[n++] = (char *)*a;
    for (unsigned i = 0; i < sizeof fixed / sizeof *fixed; i++) qargv[n++] = (char *)fixed[i];
    for (int i = 0; i < argc; i++) qargv[n++] = argv[i];
    if (bind(listener, (struct sockaddr *)&addr, sizeof addr) || listen(listener, 1)) perror("pedal link");
    else if ((p->pid = fork()) < 0) perror("fork");
    else if (!p->pid) {
        close_range(3, ~0U, 0);                 /* QEMU must not hold JACK's or the link's descriptors */
        execv(binary, qargv);
        perror(binary);
        _exit(127);
    }
    free(qargv);
    wait.fd = listener;
    for (int i = 0; p->pid > 0 && p->fd < 0 && i < 300; i++) {    /* up to 30 s, but not after QEMU died */
        if (poll(&wait, 1, 100) == 1) p->fd = accept4(listener, NULL, NULL, SOCK_CLOEXEC);
        else if (waitpid(p->pid, NULL, WNOHANG) == p->pid) p->pid = -1;
    }
    close(listener);
    unlink(addr.sun_path);
    rmdir(dir);
    if (p->fd < 0) {
        fprintf(stderr, "%s did not start\n", binary);
        pedal_destroy(p);
        return NULL;
    }
    p->screen_bytes = (size_t)d->screen_w * d->screen_h * qemu_pedal.bytes_per_pixel;
    p->screen = malloc(p->screen_bytes);
    p->counters.cycles_budget = qemu_pedal.cycles_budget;
    for (unsigned i = 0; i < d->n_controls; i++) pedal_set(p, i, d->controls[i].initial);
    return p;
}

int pedal_run(struct pedal *p, const int32_t *in, int32_t *out, unsigned frames)
{
    const struct pedal_desc *d = pedal_describe();
    unsigned n = d->block_frames;
    struct { uint64_t instructions; uint32_t late; } __attribute__((packed)) head;

    for (unsigned f = 0; f < frames; f += n) {
        uint32_t bytes = n * d->n_outputs * 4;
        uint32_t h[2];
        if (send_msg(p, 'A', in + f * d->n_inputs, n * d->n_inputs * 4) ||
            io(p->fd, h, sizeof h, 0) || h[0] != 'A' || h[1] != sizeof head + bytes ||
            io(p->fd, &head, sizeof head, 0) || io(p->fd, out + f * d->n_outputs, bytes, 0)) {
            fprintf(stderr, "the QEMU machine stopped\n");
            return -1;
        }
        if (p->instructions && head.instructions - p->instructions > p->counters.cycles_max)
            p->counters.cycles_max = head.instructions - p->instructions;
        p->instructions = head.instructions;
        p->counters.late_blocks = head.late;
        p->counters.blocks++;
    }
    return 0;
}

void pedal_screen(struct pedal *p, uint32_t *pixels, uint32_t *lights)
{
    const struct pedal_desc *d = pedal_describe();
    if (!send_msg(p, 'S', NULL, 0) && !reply(p, 'S', p->screen, p->screen_bytes))
        for (size_t i = 0; i < (size_t)d->screen_w * d->screen_h; i++)
            pixels[i] = qemu_pedal.rgb(p->screen + i * qemu_pedal.bytes_per_pixel);
    memset(lights, 0, sizeof *lights * d->n_lights);
}

void pedal_set(struct pedal *p, unsigned control, int value)
{
    int32_t c[2] = { (int32_t)control, value };
    send_msg(p, 'C', c, sizeof c);
}

int pedal_command(struct pedal *p, const char *line)
{
    uint32_t m[2];
    if (sscanf(line, "peek %i %i", (int *)&m[0], (int *)&m[1]) != 2 || m[1] > 4096) return -1;
    uint8_t buf[4096];
    if (send_msg(p, 'M', m, sizeof m) || reply(p, 'M', buf, m[1])) return -1;
    printf("peek 0x%08x", m[0]);
    for (uint32_t i = 0; i < m[1]; i++) printf(" %02x", buf[i]);
    printf("\n");
    return 0;
}

void pedal_counters(struct pedal *p, struct pedal_counters *c)
{
    *c = p->counters;
}

void pedal_destroy(struct pedal *p)
{
    struct timespec tick = { 0, 10000000 };
    int status;

    if (p->fd >= 0) close(p->fd);                /* QEMU leaves when the link closes */
    for (int i = 0; p->pid > 0 && i < 200 && waitpid(p->pid, &status, WNOHANG) == 0; i++) nanosleep(&tick, NULL);
    if (p->pid > 0 && waitpid(p->pid, &status, WNOHANG) == 0) {
        kill(p->pid, SIGKILL);
        waitpid(p->pid, &status, 0);
    }
    free(p->screen);
    free(p);
}
