# ASCENT Picker widget

The Picker is a standalone ASCENT widget for choosing which aircraft VTX the
goggles follow. Like the Tracker widget, it is self-contained: its own web UI
(`widget/`), its own loopback server (`host/widget_server.py`), and the receiver
runtime it configures (`vrx/map_runtime/`, packaged from `receiver/`).

## Running the standalone monitor

Extract the bundle, then from the extracted tree:

```sh
python host/widget_server.py
```

The server prints a `http://127.0.0.1:<port>/` URL; open it. It serves the Picker
UI and the Picker API on loopback only, with the same cross-origin guards the
Tracker monitor uses (the `Host` header must be the loopback authority; a POST
also needs a matching `Origin`), a single-flight lock on state-changing requests,
a strict Content-Security-Policy, and `no-store` on every response. The host uses
the Python standard library; there is nothing to install.

`--data-dir <path>` chooses where the Picker configuration is stored (by default a
per-user application-data folder). `--parent-pipe` stops the server when its
parent closes stdin, for an embedder that owns the process lifetime.

## What works offline, and what needs a receiver

The **configuration surface is fully offline**. With no receiver connected you
can still:

- accept the switch-release acknowledgement,
- assign aircraft VTXs to bar cells (by nickname or exact BB ID),
- choose the glyph style, bar theme, configured-choice count and RC input
  settings, and
- read the host-side RC/PWM activation projection for the configured cells.

Only the exact BB ID is ever stored or resolved toward the picker/RF layer; a
nickname is a host-side display label (frozen naming architecture). Receiver
names never deploy.

**Applying a selection needs a receiver.** SELECT, APPLY CONFIG TO RECEIVER,
connected-VTX discovery, runtime status, Claim and Update+Enroll, and
receiver-fleet admin all require a connected, enrolled receiver. The standalone
edition ships without a wired receiver adapter, so these report that a receiver
is required rather than inventing device state — the honest gate. An embedder can
set `server.receiver` to a `picker_app.Receiver` implementation to drive them;
the vendored helpers (`picker_deploy`, `picker_claim`, `picker_claim_op`,
`widget_picker_maintenance`, `caddx_picker_link`, `caddx_picker_device`) are
present so that path needs no new protocol code.

### Activation rule (unchanged from the desktop)

The Picker is a multi-aircraft feature. A cell is *active-valid* only when its
exact BB ID is in **this** receiver's stored fleet (T2) — never from a nickname
or the host fleet alone. Fewer than two active-valid cells disables the Picker:
SELECT and headless RC switching are refused and the goggles bar is hidden. The
1000–2000 µs RC range is divided evenly across the active-valid cells, with
±10 µs boundary hysteresis; invalid cells get no PWM region and are never
switched. This logic is the Python twin of the native runtime and is
cross-validated byte-for-byte by `tests/test_host_projection.py`.

## Optional synthetic fleet

With no desktop host present, the dropdowns can be populated from a synthetic
`ascent_picker_fleet.json` in the data directory:

```json
{"schema": "ascent.picker.fleet.v1",
 "entries": [{"bb_id": "AA-BB-CC-DD", "nickname": "Drone A", "kind": "aircraft_vtx"}]}
```

Receiver-kind entries are withheld from the picker dropdowns by design (receivers
never deploy). A missing or malformed file simply yields no options.

## Receiver runtime

The VRX runtime and its MAX packaging live in `vrx/map_runtime/` and `receiver/`.
Receiver binaries are hash-pinned and are **not** committed; build them with the
receiver build/package scripts. See the README for the MAX and Classic recipes.
