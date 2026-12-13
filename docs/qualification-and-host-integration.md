# Picker qualification and AC+ integration

## Scope and honesty gate

The standalone Picker widget separates two things that the desktop host keeps
together, and it keeps them separate on purpose:

- **Host-side configuration** — read/validate/persist the Picker configuration
  and compute the RC/PWM activation projection. This is pure host logic and runs
  with no receiver attached. It is exercised by `tests/test_picker_host.py`,
  `tests/test_host_projection.py` and `tests/test_widget_server.py`.
- **Receiver-backed operations** — SELECT, APPLY, discovery, runtime status,
  Claim, Update+Enroll, and receiver-fleet admin. These require a connected,
  enrolled receiver. With no receiver wired, every one of them reports that a
  receiver is required; none fabricates device state. This mirrors the Tracker
  monitor, where the flash/build endpoints are gated behind availability.

A green run of these checks qualifies the host contracts and the native
projection/parser logic. It does **not** qualify hardware, a receiver cold boot,
RF switching, or standalone Widget Manager lifecycle. Those remain bench items.

## Native runtime contracts carried forward

- The host activation/PWM/center logic is the Python twin of the native runtime
  (`vrx/map_runtime/src/ascent_cells.c`). `tests/test_host_projection.py`
  compiles the native geometry/parser/validation helpers and compares outputs
  sample-for-sample, including that a name alone is never receiver membership,
  that invalid cells never become native targets, that duplicate IDs cannot
  serialize as two valid aircraft, and that label newlines cannot inject
  configuration directives.
- The five native suites (`switch`, `cells`, `pctl`, `picker_glue`,
  `picker_rc_source`) build and run under AddressSanitizer and
  UndefinedBehaviorSanitizer via `run_host_checks.py`.

## AC+ host scope

The public SDK ZIP (`tools/build_sdk_preview.py`) describes the Picker in Widget
Manager under the declarative Widget SDK 0.1 schema. Its manifest version is an
independent `0.x` line; the receiver runtime release line (`1.2.x`) is separate.
The catalog validates metadata and the text view only — it does not start the
monitor or deploy the receiver.

An in-app APPLY/SELECT that writes to a receiver needs a reviewed native AC+ host
integration that supplies a `picker_app.Receiver` adapter. The adapter must read
this receiver's T2 fleet, compare-and-swap the serialized config, and submit a
single SELECT; the host must resolve every target to an exact BB ID before any RF
operation, confirm the target is powered (a hard rule), and never retry a timed-
out switch. A failed or lost CH7 release pulse never gates the picker switch —
the switch proceeds and PARK is best-effort.

## Privacy

Source carries no real device identities: synthetic BB IDs are built at runtime,
reserved sentinels are constructed rather than written as literals, and
`tools/check_tree.py` plus the public `privacy_review.py` run in CI (the latter
over the built archives). A clean scan is evidence, not an exhaustive review.

## Receiver unload preflight

The standalone local endpoint `GET /api/picker/removal-status` reads the
installed payload, startup attachment, running Picker processes, and mapped
Picker libraries. It recognizes the exact reviewed Ascent VRX Max 1.2.1 payload even if
its ZIP has been removed from the PC. When Picker is running, the preflight
requires a receiver-owned quiescence observation before considering removal.

A library still mapped by GlassesUI or the Ground process is reported as in
use. A shared native runtime is reported separately.

The standalone `POST /api/picker/unload` with an empty JSON object supports a
verified independent Ascent VRX Max installation with detached libraries. It obtains
the receiver-owned quiescence reply if Picker is running, removes the exact
Picker startup hook and payload, then verifies the result. Busy, faulted,
shared, mapped, and unverified installations are refused. Other widgets'
startup and shared layout files are preserved. The operation is covered by
host fixtures and awaits receiver qualification and AC/AC+ integration.
