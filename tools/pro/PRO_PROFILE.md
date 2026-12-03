# VRX Pro widget profile — live-captured 2026-12-03 (the bench VRX Pro, fw 18.21.10)

**Pro = MAX-family, not Classic.** Same SoC (RK3568) and the **same blit-shim overlay**
(`libascent_frame_overlay.so` LD_PRELOADed into GlassesUI — build-max.sh produces exactly this;
the Classic uses `libascent_native_qt_overlay.so` instead). So the MAX picker/mapster binaries are
the right architecture for the Pro. Three Pro-specific deltas, all captured live:

| Delta | Pro value | MAX value |
|---|---|---|
| RC serial | **`/dev/ttyS0` @ 115200** (ELRS/CRSF via `ar_ldy_gnd`) | `/dev/ttyS2` @ 420000 |
| GlassesUI (overlay gate) | `/ar8030soc/GlassesUI` sha `5cfb237fe224a16d4c922286ac215eba7c783306423f505451e17f589e95e319` | `/tmp/fpvdata/bin/GlassesUI` |
| Widget host dirs | `/opt/ascent/bin` + `/usrdata/ascent/widgets/picker` | `/usrdata/ascent/widgets/picker` |

**Boot wiring** (the deploy must install, the remove must undo):
- `/etc/init.d/S99zascent` → `/opt/ascent/ascent-start.sh` (waits for stock GlassesUI, kills it,
  relaunches with `LD_PRELOAD=/opt/ascent/bin/libascent_frame_overlay.so`; starts `ascent_map_engine`
  + `ascent_runtime_bridge`). `app_monitor.sh` restores stock GlassesUI if ours dies.
- `/etc/init.d/S99zascentpicker` → `picker-start.sh supervise` (supervises `ascent_picker_rt` +
  `ascent_picker_overlay` from `/usrdata/ascent/widgets/picker`).
- `S99ar8030` one-line edit: adds `LD_PRELOAD=.../libascent_uart_mirror_tap.so` to the `ar_ldy_gnd`
  launch (the RC tap). Reversible via `S99ar8030.orig`.

**RC ring compatibility:** the tap keeps the `ttyS2` *filenames* (`/tmp/ascent_ttyS2_{rx,tx}.ring`)
as shared data names even though the physical port is ttyS0. Picker already reads the RX ring.

**Known gaps (bench):** the ttyS0 tap + Pro GlassesUI gate were a baked hotfix, NOT in committed
source — a current Pro package must rebuild the MAX source with ttyS0 + the Pro gate. CRSF
**attitude (0x1E) decode is absent** (only RC channels 0x16), so RC/zoom/select work but the map
arrow does not. Contributor rates (a contributor Pro): ELRS→VRX ~1.36 KB/s RC, VRX→ELRS ~141 B/s telemetry.

Legacy artifacts (the exact ttyS0-hotfixed binaries + scripts) captured at
`ascent-corpus/pro_legacy_widgets_2026-12-03/pro_legacy_widgets.tgz`.

`tools/pro/pro_widget_lifecycle.sh {status|remove|deploy}` is the standalone repair mechanic;
AC+ Widget Manager wraps the same three verbs behind the MAX picker/mapster path for `ascent_vrx_pro`.
