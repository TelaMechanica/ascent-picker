# ASCENT Picker

## What it does

The Picker is a standalone ASCENT widget for choosing which aircraft VTX the goggles
follow — the on-goggles selection bar and the logic behind it. From its own UI you lay
out the bar's **cells**, assign each to a VTX from your fleet (by BbId) with a
**glyph**, set the **RC channel** that switches between them in flight, see the
**activation projection** (which cells are valid on the connected receiver), preview
the bar, **apply** the configuration to the receiver, and make a deliberate **SELECT**.

It runs on its own, like the Tracker widget — its own web UI, its own loopback server,
and the receiver runtime it configures, all maintained here. The configuration surface
works offline; applying a selection needs a connected receiver. Real captures, prebuilt
binaries, credential files and private bootstrap are excluded.

## Downloads

- **SDK preview ZIP** — put this in the ASCENT Control Widgets folder and choose
  **Rescan**. It uses the public Widget SDK 0.1 declarative schema; the catalog
  validates its metadata and text view. It does not start the monitor or deploy a
  receiver.
- **Standalone monitor ZIP** — extract it, then run `python host/widget_server.py`
  and open the printed local URL. The configuration surface works offline;
  applying a selection needs a connected receiver. The monitor uses the Python
  standard library.

See the [Picker guide](docs/picker-widget.md) for the UI, the offline/receiver
split and the activation rule, and
[qualification and AC+ integration](docs/qualification-and-host-integration.md)
for scope, the honesty gate and open bench items.

## Development

Install the (standard-library-only) host dependencies with
`python -m pip install -r host/requirements.txt`. Then:

```sh
python -B -m unittest discover -s tests      # host, projection and server contracts (GCC required)
python -I run_host_checks.py --output <fresh-directory>   # 5 native ASan/UBSan suites
python -I tools/check_tree.py                # source privacy
node --check widget/picker.js                # widget UI syntax
```

The projection test compiles the native parser/geometry/validation helpers and
compares them against the host twin; it never runs a receiver daemon or an RF
operation. All checks use synthetic data and qualify no hardware.

Build the catalog package with `python tools/build_sdk_preview.py picker-sdk-preview.zip`.
Build the standalone bundle (deterministic) with
`python tools/build_picker_widget.py picker-standalone.zip`
(add `--source-tree` to build from the working tree before committing).

## Receiver status

| Receiver | Implementation and package status |
| --- | --- |
| VRX MAX | The standalone build and archive recipe is below. On-device qualification of the standalone archive and its Widget Manager lifecycle is pending. |
| Classic VRX | The repository includes the Classic-specific pair release and explicit peer selection path and build/package recipes. Standalone Classic Widget Manager packaging and lifecycle validation are pending. |

Receiver binaries are hash-pinned and are not committed.

### MAX receiver build

With AArch64 GCC and binutils installed, build into a separate directory and
create the archive and its digest inventory:

```sh
sh receiver/build-max.sh /tmp/picker-max-build
python3 receiver/package-max.py /tmp/picker-max-build /tmp/picker-max.zip
```

This is the MAX runtime and startup package. Receiver installation, update and
rollback require the approved Widget Manager release inventory and qualification.

### Classic VRX owner build

This recipe targets the Classic Gnd485 receiver on Ground 19.2.14. It enables
the Classic pair-release and explicit-peer switching path and links against the
exact libc for that profile. Supply that libc from your own authorized copy.

```sh
python3 receiver/build-classic.py --libc /path/to/libc-2.25.so --output /tmp/picker-classic-owner
python3 receiver/package-classic.py /tmp/picker-classic-owner /tmp/picker-classic.zip
```

The build produces `ascent_picker_rt` and a digest receipt. Use the Classic
recipe only for the specified profile. The MAX archive is for VRX MAX.
