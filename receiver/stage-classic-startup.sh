#!/bin/sh
# Prepare the shared Ascent VRX startup files in a previously empty
# layout. Running services and firmware-owned files are outside this operation.
set -eu
umask 077
parent=/usrdata/ascent
root="$parent/native-widgets-v1"
stage=/tmp/ascent-classic-startup-input
lock=/tmp/ascent-classic-startup-lock
files='gui_run.native.sh libascent_native_qt_overlay.so libascent_native_uart_tap.so manifest.json native-start.sh payload.sha256 uart-launch.sh ui-launch.sh'

verify() (
    cd "$1" || exit 3
    for name in $files; do
        [ -f "$name" ] && [ ! -L "$name" ] || exit 3
    done
    for entry in ./* ./.[!.]* ./..?*; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        case " $files " in *" ${entry#./} "*) ;; *) exit 3;; esac
    done
    sha256sum -c - >/dev/null <<'PINS'
fa6968282c7e80835f079beceed6f5b793ea0bd2754ed5a10bd8408ad02d9eef  gui_run.native.sh
98937757b2017602be22f140f3df3b6baf54ec37812436505d7ed4ea4f483373  libascent_native_qt_overlay.so
00b050f4e5d3b71423ddc8cb2cb3ef4cd76ce1c039d5eccfed6e7fa6e3ec9381  libascent_native_uart_tap.so
dbe276b3a23d0ce169ec901c55b5301bbc02555a33e00cda05c6d23060264622  manifest.json
df26872db8fec9520523a45f4394be6fef504140c3499b9e27e8237f40ce3507  native-start.sh
7e8a64af122a603e03a784a9c3865ef8c61fbd65145f8af304b47077b9aedc41  payload.sha256
1ac2f1dd52f7be9313896195ee8105c2686ae45ffefe9ff34cb5a01944ec23b7  uart-launch.sh
abcdc5cda766206174c1a9a9d30bf2861f21a64a19ae4b6b7b03d54464848c0d  ui-launch.sh
PINS
)

[ -d "$parent" ] && [ "$(readlink -f "$parent")" = "$parent" ] || exit 3
[ -d "$stage" ] && [ "$(readlink -f "$stage")" = "$stage" ] || exit 3
mkdir "$lock" || exit 4
# Both the lock and upload are volatile. Publish a complete host by rename,
# so a power cut leaves either stock layout or all reviewed files in place.
candidate=
cleanup() {
    if [ -n "$candidate" ]; then
        for name in $files .enabled; do rm -f "$candidate/$name"; done
        rmdir "$candidate"
    fi
    rmdir "$lock"
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
verify "$stage"
[ ! -e "$root" ] && [ ! -L "$root" ] || exit 3
state="$parent/widget_state"
mkdir -p "$state"
[ "$(readlink -f "$state")" = "$state" ] || exit 3
candidate=$(mktemp -d "$parent/.startup-prepare.XXXXXX")
for name in $files; do
    cp "$stage/$name" "$candidate/$name"
    case "$name" in *.sh) chmod 755 "$candidate/$name";; esac
done
verify "$candidate"
: > "$candidate/.enabled"
sync
[ ! -e "$root" ] && [ ! -L "$root" ] || exit 3
mv -T "$candidate" "$root"
candidate=
sync
echo CLASSIC_WIDGET_STARTUP_STAGED
