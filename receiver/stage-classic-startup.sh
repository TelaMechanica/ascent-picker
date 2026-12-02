#!/bin/sh
# Prepare the application's common startup files in a previously empty Classic
# layout. Running services and firmware-owned files are outside this operation.
set -eu
umask 077
parent=/usrdata/ascent
root="$parent/native-widgets-v1"
stage="$parent/.classic-startup-input"
lock="$parent/.classic-startup-lock"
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
f82d809d9bf301ab605f7d88d75ab53e6e21c83000992c23e8c8c5741a6f8eda  manifest.json
364816ccac19c3e3159178b56210398804f1ed6aa7e5ac9ca30090e53332e503  native-start.sh
120078f4e91e3f6aad83bd33a8ea7acf4bb017d464ffa60fed266f04856c782d  payload.sha256
1ac2f1dd52f7be9313896195ee8105c2686ae45ffefe9ff34cb5a01944ec23b7  uart-launch.sh
9ab8d5f8fad620ee87eae2438872b08ca78b42886a8962cd52136192c079adb7  ui-launch.sh
PINS
)

[ -d "$parent" ] && [ "$(readlink -f "$parent")" = "$parent" ] || exit 3
[ -d "$stage" ] && [ "$(readlink -f "$stage")" = "$stage" ] || exit 3
mkdir "$lock" || exit 4
owned=no
cleanup() {
    if [ "$owned" = yes ]; then
        for name in $files; do rm -f "$root/$name"; done
        rmdir "$root"
    fi
    rmdir "$lock"
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
verify "$stage"
if [ -e "$root" ] || [ -L "$root" ]; then
    [ -d "$root" ] && [ "$(readlink -f "$root")" = "$root" ] || exit 3
    verify "$root"
else
    mkdir "$root"
    owned=yes
    for name in $files; do
        cp "$stage/$name" "$root/$name"
        case "$name" in *.sh) chmod 755 "$root/$name";; esac
    done
    verify "$root"
    sync
    owned=no
fi
echo CLASSIC_WIDGET_STARTUP_STAGED
