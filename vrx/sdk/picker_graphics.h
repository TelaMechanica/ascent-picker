/* Optional Max display-owner adapter. Build with the AC graphics SDK and
 * this widget's existing frame transport. No launcher or producer changes.
 * The owner registers a fresh layer ID for each approved producer instance,
 * supplies a dedicated attached consumer and rotates disjoint scratch buffers.
 * Accepted pixels stay borrowed until replacement, withdrawal or unregister.
 * Report menu/video transitions via ac_graphics_surface before polling. */
#ifndef ASCENT_PICKER_GRAPHICS_H
#define ASCENT_PICKER_GRAPHICS_H

#include "graphics.h"
#ifdef __cplusplus
extern "C" {
#endif
#include "ascent_frame.h"
#ifdef __cplusplus
}
#endif

/* Return 1 for publication, 0 for no update, -1 for invalid input.
 * Publication time describes Picker graphics, not camera capture time. */
static inline int ac_picker_take(ac_graphics *g, unsigned id, au64 instance,
                                 a_frame_consumer *c, au32 *back,
                                 size_t capacity_pixels, au64 now)
{
    if (!ac_graphics_find(g, id) || !ac_graphics_tick(g, now))
        return -1;
    if (!instance || !c || !c->map || !c->hdr || c->instance_id != instance ||
        c->hdr->instance_id != instance || c->hdr->flags != A_FF_PRODUCER_LIVE ||
        c->w < A_FRAME_MIN_W || c->w > A_FRAME_MAX_W ||
        c->h < A_FRAME_MIN_H || c->h > 400u ||
        !back || capacity_pixels < (size_t)c->w * c->h ||
        c->map_bytes != A_FRAME_FILE_BYTES_OF(c->w, c->h) ||
        c->buf_bytes != A_FRAME_BUF_BYTES_OF(c->w, c->h)) {
        ac_graphics_withdraw(g, id);
        return -1;
    }
    /* A skipped or rate-limited update must leave displayed storage intact. */
    for (unsigned i = 0; i < g->count; ++i) {
        const ac_graphics_layer *p = &g->items[i];
        if (!p->pixels)
            continue;
        uintptr_t dst = (uintptr_t)back, src = (uintptr_t)p->pixels;
        size_t used = ((size_t)(p->height - 1) * p->stride + p->width) * sizeof(*back);
        if (dst <= src ? src - dst < c->buf_bytes : dst - src < used)
            return -1;
    }

    const volatile a_frame_hdr *h = c->hdr;
    au64 seq = h->seq;
    __sync_synchronize();
    au64 stamp = h->publish_ms;
    int result = a_frame_consumer_take(c, back, c->buf_bytes);
    if (result == A_FRAME_TAKE_NO_NEW)
        return 0;
    /* The v3 copy can tolerate a concurrent publish. Do not pair an
     * older image with the newer publication's timestamp. */
    __sync_synchronize();
    if (result != A_FRAME_TAKE_OK || !seq || seq != c->last_seq ||
        h->instance_id != instance || h->frames != seq ||
        h->active != (seq - 1) % A_FRAME_BUFFERS ||
        h->publish_ms != stamp || h->seq != seq) {
        ac_graphics_withdraw(g, id);
        return -1;
    }
    return ac_graphics_publish(g, id, back, c->w, c->h, c->w, seq, stamp, now);
}
#endif
