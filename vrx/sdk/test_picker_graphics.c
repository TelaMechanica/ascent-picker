/* Use the real v3 transport and the platform's graphics registry. */
#include <assert.h>
#include <unistd.h>
#include "picker_graphics.h"

enum { W = 640, H = 96, N = W * H };
static au32 a[N + 1], b[N], screen[N];

static void publish(a_frame_producer *p, au64 when, au32 color)
{
    au32 *pixels = a_frame_producer_begin(p);
    assert(pixels);
    memset(pixels, 0, N * sizeof(*pixels));
    pixels[N - 1] = color;
    a_frame_producer_publish(p, when);
}

/* Force the two publication windows around the real transport copy. */
static a_frame_producer *writer;
static int window;
int __real_a_frame_consumer_take(a_frame_consumer *, void *, ausize);
int __wrap_a_frame_consumer_take(a_frame_consumer *c, void *dst, ausize bytes)
{
    if (window == 1 || window == 3)
        publish(writer, 1100, 0xff123456);
    int rc = __real_a_frame_consumer_take(c, dst, bytes);
    if (window == 2)
        publish(writer, 1100, 0xff123456);
    if (window != 3)
        window = 0;
    return rc;
}

static void overlap(const char *path, int when)
{
    a_frame_producer p;
    a_frame_consumer c;
    assert(a_frame_producer_open_sz(&p, path, 17, W, H));
    a_frame_consumer_init(&c, path);
    assert(a_frame_consumer_attach(&c));
    ac_graphics g = {0};
    ac_graphics_config cfg = {1, 0, 0, W, H, 0, 20, 500};
    assert(ac_graphics_register(&g, cfg));
    publish(&p, 1000, 0xffabcdef);
    assert(ac_picker_take(&g, 1, 17, &c, a, N, 1000) == 1);
    publish(&p, 1080, 0xff000000);
    writer = &p;
    window = when;
    int rc = ac_picker_take(&g, 1, 17, &c, b, N, 1100);
    if (when == 3) {
        assert(rc == 0 && c.last_seq == 1 && g.items[0].pixels == a);
        assert(g.items[0].captured == 1000 && a[N - 1] == 0xffabcdef);
        window = 0;
        rc = ac_picker_take(&g, 1, 17, &c, b, N, 1101);
    }
    assert(rc == 1 && c.last_seq == p.hdr->seq);
    assert(g.items[0].pixels == b && b[N - 1] == 0xff123456);
    /* Final publication followed by silence, then normal expiry. */
    assert(ac_picker_take(&g, 1, 17, &c, a, N, 1600) == 0);
    assert(!g.items[0].pixels);
    a_frame_consumer_detach(&c);
    a_frame_producer_close(&p);
    assert(!unlink(path));
    writer = NULL;
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    for (int when = 1; when <= 3; ++when)
        overlap(argv[1], when);
    a_frame_producer p;
    a_frame_consumer c;
    assert(a_frame_producer_open_sz(&p, argv[1], 42, W, H));
    a_frame_consumer_init(&c, argv[1]);
    assert(a_frame_consumer_attach(&c));
    ac_graphics g = {0};
    ac_graphics_config cfg = {7, 0, 0, W, H, 1, 20, 500};
    assert(ac_graphics_register(&g, cfg));
    const au32 ink = 0xff00aa55;
    publish(&p, 100, ink);
    assert(ac_picker_take(&g, 7, 42, &c, a, N, 101) == 1);
    assert(ac_graphics_draw(&g, screen, W, H, W, 1, 102) == 1);
    assert(!screen[0] && screen[N - 1] == ink);

    publish(&p, 110, 0xffffffff);
    assert(ac_picker_take(&g, 7, 42, &c, a, N, 111) == -1);
    assert(ac_picker_take(&g, 7, 42, &c, a + 1, N, 111) == -1);
    assert(ac_picker_take(&g, 7, 42, &c, b, N, 112) == 0);
    assert(g.items[0].pixels == a && a[N - 1] == ink);
    /* The final frame is still available at the next eligible poll. */
    assert(c.last_seq == 1 && ac_picker_take(&g, 7, 42, &c, b, N, 151) == 1);
    assert(g.items[0].pixels == b && g.items[0].captured == 110);
    assert(ac_picker_take(&g, 7, 42, &c, a, N, 610) == 0);
    assert(!g.items[0].pixels);

    assert(ac_graphics_surface(&g, 0, 621));
    publish(&p, 622, ink);
    assert(ac_graphics_surface(&g, 1, 623));
    assert(ac_picker_take(&g, 7, 42, &c, b, N, 624) == 0);
    assert(!g.items[0].pixels);
    publish(&p, 625, ink);
    assert(ac_picker_take(&g, 7, 42, &c, b, N, 626) == 1);
    assert(ac_picker_take(&g, 7, 43, &c, a, N, 627) == -1);
    assert(!g.items[0].pixels);
    publish(&p, 628, ink);
    assert(ac_picker_take(&g, 7, 42, &c, a, N - 1, 629) == -1);
    p.hdr->frames++;
    assert(ac_picker_take(&g, 7, 42, &c, a, N, 630) == -1);
    assert(!g.items[0].pixels);
    ac_graphics_config peer = {8, 0, 0, 1, 1, 2, 10, 500};
    assert(ac_graphics_register(&g, peer));
    assert(ac_graphics_publish(&g, 8, &ink, 1, 1, 1, 1, 631, 631));
    assert(ac_graphics_unregister(&g, 7));
    assert(ac_picker_take(&g, 7, 42, &c, a, N, 632) == -1);
    assert(g.count == 1 && g.items[0].pixels == &ink);
    a_frame_consumer_detach(&c);
    a_frame_producer_close(&p);
    assert(unlink(argv[1]) == 0);
    return 0;
}
