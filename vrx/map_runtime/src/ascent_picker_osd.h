/* ascent_picker_osd.h — render the on-goggles Picker bar control text FROM controller state.
 * PURE + host-testable; the daemon writes the returned text to the overlay control file, which
 * the existing ascent_pickerbar renderer consumes. Addendum §8: when the Picker is not active
 * (< 2 active-valid) the bar is HIDDEN ("show 0"), never a one/zero-aircraft bar. Live highlights require
 * consecutive linked samples for a unique configured peer. */
#ifndef ASCENT_PICKER_OSD_H
#define ASCENT_PICKER_OSD_H
#include "ascent_types.h"
#include "ascent_picker_ctl.h"
#include "ascent_picker_cfg.h"

/* Writes the pickerbar control text (NUL-terminated) for the current controller + config state.
 * Returns the length. Rack preserves all positions. Single mode draws one box. Disabled => "show 0\n" (hidden). */
void a_posd_observe(a_pctl *c, const au8 *peer, au64 now);
int a_posd_format(const a_pctl *c, const a_pcfg *cfg, char *out, int cap);

#endif
