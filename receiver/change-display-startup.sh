#!/bin/sh
# Shared dependency transaction. The candidate comes from a verified package.
# Only the four changed files participate. Never restart the radio or display.
set -eu
umask 077
parent=/usrdata/ascent
root=$parent/native-widgets-v1
state=$parent/widget_state
stage=/tmp/ascent-classic-startup-input
lock=/tmp/ascent-classic-startup-lock
case "${1:-}" in
    upgrade) target=1111; order='libascent_native_qt_overlay.so ui-launch.sh manifest.json payload.sha256' ;;
    rollback) target=0000; order='payload.sha256 manifest.json ui-launch.sh libascent_native_qt_overlay.so' ;;
    *) exit 2 ;;
esac
for dir in "$parent" "$root" "$stage" "$state"; do
    [ -d "$dir" ] && [ "$(readlink -f "$dir")" = "$dir" ] || exit 3
done
[ -f "$root/.enabled" ] && [ ! -L "$root/.enabled" ] || exit 3
mkdir "$lock" || exit 4
tmp=
cleanup() {
    if [ -n "$tmp" ]; then rm -f "$tmp"; fi
    rmdir "$lock"
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
for claim in /tmp/ascent-picker-lifecycle "$state"/.mapster-op.*; do
    [ ! -e "$claim" ] && [ ! -L "$claim" ] || exit 4
done

# A partial state must be an exact prefix of the forward transaction.
# Reverse order on rollback keeps every interruption in the same state set.
identify() (
    cd "$1" || exit 3
    result=''
    while read -r name old new; do
        [ -f "$name" ] && [ ! -L "$name" ] || exit 3
        if [ "$1" = "$root" ]; then
            case "$name" in *.sh) [ -x "$name" ] || exit 3;; esac
        fi
        sum=$(sha256sum "$name") || exit 3
        case "${sum%% *}" in
            "$old") [ "$new" = same ] || result=${result}0 ;;
            "$new") result=${result}1 ;;
            *) exit 3 ;;
        esac
    done <<'PINS'
gui_run.native.sh fa6968282c7e80835f079beceed6f5b793ea0bd2754ed5a10bd8408ad02d9eef same
libascent_native_uart_tap.so 00b050f4e5d3b71423ddc8cb2cb3ef4cd76ce1c039d5eccfed6e7fa6e3ec9381 same
native-start.sh df26872db8fec9520523a45f4394be6fef504140c3499b9e27e8237f40ce3507 same
uart-launch.sh 7f11572a2ff9bf8b5d813a22c0ec9e14b6223e6a1d78c8428bc9a699f564940c same
libascent_native_qt_overlay.so 98937757b2017602be22f140f3df3b6baf54ec37812436505d7ed4ea4f483373 38e8e407c6e865db2150a75196c47f4f480b23295ff6391cc775e6e52af2a851
ui-launch.sh abcdc5cda766206174c1a9a9d30bf2861f21a64a19ae4b6b7b03d54464848c0d 892ca05206a1d6b421450f64510b31d3633ca84d6b2f1682d9e0f5a5b6fba540
manifest.json 2529ab691edb4a4e2263ec517b26fafc6bfa67c0a858f859ac82f39a312a0c8c 5e1f4e0f82b109be4743e01a831d953832694bb3fbc75e310e152270759246ba
payload.sha256 e3cf653ec7b2e79124b072eee8d1c40e37580f9bc06038f3d04256b6d24e5347 84c66b1f4619e5714a41d0c2f651b8eebd1cc3c69179e8ab58658c3626ba19e3
PINS
    case "$result" in 0000|1000|1100|1110|1111) echo "$result";; *) exit 3;; esac
)

[ "$(identify "$stage")" = "$target" ] || exit 3
initial=$(identify "$root") || exit 3
if [ "$initial" != "$target" ]; then
    for name in $order; do
        before=$(sha256sum "$root/$name") || exit 3
        wanted=$(sha256sum "$stage/$name") || exit 3
        [ "${before%% *}" != "${wanted%% *}" ] || continue
        tmp=$(mktemp "$parent/.startup-change.XXXXXX")
        cp "$stage/$name" "$tmp"
        case "$name" in *.sh) chmod 755 "$tmp";; *) chmod 644 "$tmp";; esac
        actual=$(sha256sum "$tmp")
        [ "${actual%% *}" = "${wanted%% *}" ] || exit 3
        [ "$(identify "$stage")" = "$target" ] && [ "$(identify "$root")" = "$initial" ] || exit 3
        sync
        mv -f "$tmp" "$root/$name"
        tmp=''
        sync
        initial=$(identify "$root") || exit 3
    done
fi
[ "$(identify "$root")" = "$target" ] || exit 3
echo CLASSIC_WIDGET_STARTUP_VERIFIED
