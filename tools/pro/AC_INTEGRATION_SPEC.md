# AC+ Widget Manager — VRX Pro picker/mapster integration spec

Goal: AC+ Widget Manager recognizes `ascent_vrx_pro` and offers **Load / Unload** for
picker + mapster, treating the Pro as a MAX-family platform with the captured Pro deltas.
This spec is deterministic so the in-product build is mechanical; the on-device **deploy must
be bench-verified** before the Load offer is advertised as working (CLAUDE.md: no unverified button).

## 1. Pro platform profile (ascent_core — new `pro_profile.py`)
A single data record, all values live-captured (see PRO_PROFILE.md):
- `device_name = 'ascent_vrx_pro'`, `firmware = 'Ascent_VRX_Pro_18_21_10'`, board `VRX_PRO`, kernel `5.10.198`
- `glassesui_path = '/ar8030soc/GlassesUI'`, `glassesui_sha = '5cfb237fe224a16d4c922286ac215eba7c783306423f505451e17f589e95e319'`
- `overlay_lib = 'libascent_frame_overlay.so'` (same blit-shim as MAX)
- `widget_host = '/opt/ascent'` (+ `/usrdata/ascent/widgets/picker`), `rc_serial = '/dev/ttyS0'`
- boot hooks: `S99zascent`, `S99zascentpicker`, and the one-line `S99ar8030` uart-tap edit (reversible via `.orig`)

## 2. Eligibility (ascent_core/tracker_bench.py `receiver_lifecycle`)
Add a Pro branch parallel to `picker_max` / `classic_ready`: `pro_ready = device_name=='Ascent_VRX_pro'
and firmware=='Ascent_VRX_Pro_18_21_10'`. When pro_ready, emit picker+mapster offers under a
`picker-pro` / `mapster-pro` release id. **Gate the offer on a Pro-support feature flag that stays
off until the deploy is bench-proven** — do not advertise a Load that hasn't run on a Pro.

## 3. Dispatch (runtime/dev_harness.py `netrunner_widget_action` + status)
Route `ascent_vrx_pro` to Pro methods (not the MAX hardcoded-path commands): status ->
`picker_pro_inventory`, action install/unload -> `apply_picker_pro_action`. Mirror for mapster.

## 4. Reviewed Pro program (ascent_core/picker_unload.py + a reviewed archive)
The Pro deploy/remove commands are the exact, proven steps in `tools/pro/pro_widget_lifecycle.sh`
(deploy: gate on the Pro GlassesUI sha, untar the Pro package rooted at /, chmod the S99 hooks,
reboot; remove: stop the two launchers, restore `S99ar8030.orig`, drop the hooks + dirs, keep
RTSP/NetRunner/Service-Mode, reboot). Package these as a digest-pinned reviewed receiver program,
same model as `PICKER_MAX_PROVIDERS`, with a **Pro profile gate** (device_name + GlassesUI sha)
so it fails closed on anything but a Pro.

## 5. Pro package
Canonical artifact = the captured, proven-working deployment
(`ascent-corpus/pro_legacy_widgets_2026-12-03/pro_legacy_widgets.tgz`): `/opt/ascent` +
`/usrdata/ascent/widgets/picker` + the three S99 hooks. The operator's note stands: this build was
proven (map visible) and is not materially changed, so a current repackage of it deploys the same.
A from-source rebuild (MAX source + ttyS0 + Pro gate) is the clean long-term package; the ttyS0 tap
+ Pro gate are not yet in committed source.

## 6. Recognize / repair / remove (the three verbs)
- **recognize**: `picker_pro_inventory` probes `/opt/ascent/bin` + `/usrdata/ascent/widgets/picker`,
  digests the binaries, compares to the Pro package pins -> `installed` / `legacy` / `absent`.
- **repair**: `apply_picker_pro_action(install)` deploys the current Pro package over the host.
- **remove**: `apply_picker_pro_action(unload)` runs the proven removal (bench-verified this session).

## 7. Verification gates (bench)
Load->overlay renders on the goggles (HDMI capture confirms); RC on ttyS0 drives select/zoom;
attitude arrow (ascent-mapster PR #13) tracks with live flight; Unload->clean stock reboot.
Only after these does the Pro Load offer flip from feature-flagged/experimental to advertised.
