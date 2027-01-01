/* Optional Max display-owner adapter. Build with the AC graphics SDK and
 * this widget's existing frame transport. No launcher or producer changes.
 * The owner registers a fresh layer ID for each approved producer instance,
 * supplies a dedicated attached consumer and rotates disjoint scratch buffers.
 * Accepted pixels stay borrowed until replacement, withdrawal or unregister.
 * Report menu/video transitions via ac_graphics_surface before polling. */
#ifndef ASCENT_PICKER_GRAPHICS_H
#define ASCENT_PICKER_GRAPHICS_H

#include "graphics_v3.h"

static inline int ac_picker_take(ac_graphics *g, unsigned id, au64 instance,
                                 a_frame_consumer *c, au32 *back,
                                 size_t capacity_pixels, au64 now)
{
    return ac_graphics_take_v3(g, id, instance, c, back, capacity_pixels,
                               now, 400u);
}
#endif
