# ASCENT Picker

## What it does

The Picker chooses which aircraft VTX the goggles follow. The Picker **runtime runs
headless on the receiver** (`ascent_picker_rt`) — it switches the VTX source and draws
the on-goggles selection bar, driven by an **RC channel** in flight (and by a manual
SELECT). **It does not run on the PC.**

What this repo maintains is that receiver runtime plus the **host-side configuration
surface**: lay out the bar's **cells**, assign each to a VTX from your fleet (by BbId)
with a **glyph**, choose the **RC switch channel**, review the **activation projection**
(which cells are valid on the connected receiver), preview the bar, and **apply** the
configuration — or deploy the runtime — to the receiver. The configuration tool is
host-side and works offline; applying/deploying and any live SELECT need a connected
receiver. Real captures, prebuilt binaries, credential files and private bootstrap are
excluded.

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
| Ascent VRX Max | The standalone build and archive recipe is below. On-device qualification of the standalone archive and its Widget Manager lifecycle is pending. |
| Ascent VRX | The repository includes the Ascent VRX-specific pair release and explicit peer selection path and build/package recipes. Standalone Ascent VRX Widget Manager packaging and lifecycle validation are pending. |

Receiver binaries are hash-pinned and are not committed.

### Ascent VRX Max receiver build

With AArch64 GCC and binutils installed, build into a separate directory and
create the archive and its digest inventory:

```sh
sh receiver/build-max.sh /tmp/picker-max-build
python3 receiver/package-max.py /tmp/picker-max-build /tmp/picker-max.zip
```

This is the Ascent VRX Max runtime and startup package. Receiver installation, update and
rollback require the approved Widget Manager release inventory and qualification.

### Ascent VRX owner build

This recipe targets the Ascent VRX Gnd485 receiver on Ground 19.2.14. It enables
the Ascent VRX pair-release and explicit-peer switching path and links against the
exact libc for that profile. Supply that libc from your own authorized copy.

```sh
python3 receiver/build-classic.py --libc /path/to/libc-2.25.so --output /tmp/picker-classic-owner
python3 receiver/package-classic.py /tmp/picker-classic-owner /tmp/picker-classic.zip
```

The build produces `ascent_picker_rt` and a digest receipt. Use the Ascent VRX
recipe only for the specified profile. Use the separate archive for Ascent VRX Max.
