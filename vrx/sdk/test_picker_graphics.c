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

int main(int argc, char **argv)
{
    assert(argc == 2);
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
    assert(ac_picker_take(&g, 7, 42, &c, b, N, 600) == 0);
    assert(!g.items[0].pixels);

    assert(ac_graphics_surface(&g, 0, 601));
    publish(&p, 602, ink);
    assert(ac_graphics_surface(&g, 1, 603));
    assert(ac_picker_take(&g, 7, 42, &c, b, N, 604) == 0);
    assert(!g.items[0].pixels);
    publish(&p, 605, ink);
    assert(ac_picker_take(&g, 7, 42, &c, b, N, 606) == 1);
    assert(ac_picker_take(&g, 7, 43, &c, a, N, 607) == -1);
    assert(!g.items[0].pixels);
    publish(&p, 608, ink);
    assert(ac_picker_take(&g, 7, 42, &c, a, N - 1, 609) == -1);
    p.hdr->frames++;
    assert(ac_picker_take(&g, 7, 42, &c, a, N, 610) == -1);
    assert(!g.items[0].pixels);
    ac_graphics_config peer = {8, 0, 0, 1, 1, 2, 10, 500};
    assert(ac_graphics_register(&g, peer));
    assert(ac_graphics_publish(&g, 8, &ink, 1, 1, 1, 1, 611, 611));
    assert(ac_graphics_unregister(&g, 7));
    assert(ac_picker_take(&g, 7, 42, &c, a, N, 612) == -1);
    assert(g.count == 1 && g.items[0].pixels == &ink);
    a_frame_consumer_detach(&c);
    a_frame_producer_close(&p);
    assert(unlink(argv[1]) == 0);
    return 0;
}
