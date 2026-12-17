#!/bin/sh
# Shared first-generation Ascent VRX host. Widget installers own their
# enable markers and executables. The common GUI and UART hooks stay in place.
set -eu
umask 077
ROOT=/usrdata/ascent/native-widgets-v1
STATE=/usrdata/ascent/widget_state
LOCK=/tmp/ascent-native-supervisor
LEASE=/tmp/ascent_native_widgets.enable

regular() { [ -f "$1" ] && [ ! -L "$1" ]; }
directory() { [ -d "$1" ] && [ "$(readlink -f "$1")" = "$1" ]; }
digest() {
    regular "$ROOT/$1" && [ -x "$ROOT/$1" ] || return 1
    hash=$(sha256sum "$ROOT/$1") || return 1
    [ "${hash%% *}" = "$2" ]
}
picker_ready() {
    regular "$STATE/picker.enabled" &&
    { { digest ascent_picker_rt 52a7c762d95dc13da22810e6c2b2c745a9d4dc7df02de8d77f38de11541a1ced &&
    digest ascent_picker_overlay cffb0d28d1ca98ef7f3aecccd9d13459551950deef8ffc2fafa157d881931830; } ||
      { digest ascent_picker_rt 3701136b25f2a0c0fe997d4c43f7e9416f8a958042c51696398bd806b016b50c &&
    digest ascent_picker_overlay 37865b2eb3b5b5c327d087d270889c25370dc4807a8af899cb2c9f2e57f5dfa5; }; } &&
    digest ascent_picker_ipc_client 88972c8684f66cd860fc30bd0f271686e44e1e8b0597df8615cae6eea1c99302
}
mapster_ready() {
    regular "$STATE/mapster.enabled" &&
    digest ascent_map_engine 914fec10502d3eeb99cee9b99f5b7fd31535ef59b07038d15cbb471316881ebe &&
    digest ascent_runtime_bridge 894f2c9a55eb0d56f37363778bd8ca488628a8a5f71cda84a5deda649c9eb47c
}
owner() {
    directory "$LOCK" && regular "$LOCK/pid" || return 1
    old=$(cat "$LOCK/pid") || return 1
    case "$old" in ''|*[!0-9]*|0|1) return 1;; esac
    [ "$(tr '\000' ' ' < "/proc/$old/cmdline")" = "/bin/sh $ROOT/native-start.sh supervise " ]
}
directory "$ROOT" && directory "$STATE" || exit 1
case "${1:-}" in
 stop)
    # Full host shutdown only. Removing one widget never invokes this.
    if [ ! -e "$LOCK" ] && [ ! -L "$LOCK" ]; then exit 0; fi
    owner || exit 1
    rm -f "$ROOT/.enabled"
    kill -TERM "$old"
    i=0
    while [ -e "$LOCK" ]; do
        [ "$i" -lt 12 ] || exit 1
        sleep 1
        i=$((i+1))
    done
    exit 0 ;;
 start|supervise)
    regular "$ROOT/.enabled" || exit 0
    regular "$ROOT/payload.sha256" || exit 1
    for name in native-start.sh gui_run.native.sh ui-launch.sh uart-launch.sh libascent_native_qt_overlay.so libascent_native_uart_tap.so; do
        regular "$ROOT/$name" || exit 1
    done
    (cd "$ROOT" && sha256sum -c payload.sha256 >/dev/null 2>&1) || exit 1
    if [ "$1" = start ]; then
        if [ -e "$LOCK" ] || [ -L "$LOCK" ]; then owner; exit; fi
        /bin/sh "$ROOT/native-start.sh" supervise </dev/null >/tmp/ascent_native_supervisor.log 2>&1 &
        i=0
        until owner; do
            [ "$i" -lt 5 ] || exit 1
            sleep 1
            i=$((i+1))
        done
        exit 0
    fi ;;
 *) exit 2 ;;
esac

# The supervisor, not its caller, takes the singleton lock. Never displace
# an unknown owner, a stale lock, or an existing unrelated process.
mkdir "$LOCK" || exit 1
rt=''; picker=''; map=''; bridge=''
alive() {
    [ -n "$1" ] && [ -r "/proc/$1/status" ] &&
    awk -v parent="$$" '/^PPid:/ {owned=($2==parent)} /^State:/ {running=($2!="Z")} END {exit !(owned && running)}' "/proc/$1/status" 2>/dev/null
}
stop_owned() {
    [ -n "$1" ] || return 0
    if alive "$1"; then
        kill -TERM "$1" 2>/dev/null || true
        sleep 1
        if alive "$1"; then kill -KILL "$1" 2>/dev/null || true; fi
    fi
    wait "$1" 2>/dev/null || true
}
cleanup() {
    trap - EXIT HUP INT TERM
    stop_owned "$picker"; stop_owned "$rt"; stop_owned "$map"; stop_owned "$bridge"
    rm -f "$LOCK/picker.stopped" "$LOCK/mapster.stopped" "$LOCK/pid"
    if [ "$leased" = yes ]; then rm -f "$LEASE"; fi
    rmdir "$LOCK" || true
}
leased=no
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT
trap 'exit 129' HUP
echo $$ > "$LOCK/pid"
for path in /proc/[0-9]*/exe; do
    target=$(readlink "$path" 2>/dev/null) || continue
    case "$target" in
        "$ROOT/ascent_picker_rt"*|"$ROOT/ascent_picker_overlay"*|"$ROOT/ascent_map_engine"*|"$ROOT/ascent_runtime_bridge"*) exit 1;;
    esac
done
(set -C; : > "$LEASE")
leased=yes
if [ ! -d "$ROOT/layout" ]; then mkdir "$ROOT/layout"; fi
directory "$ROOT/layout" || exit 1
layout='ascent_picker_geom ascent_picker_size ascent_overlay_geom ascent_map_size ascent_overlay_visible ascent_map_opacity ascent_map_zoom'
for f in $layout; do
    [ ! -L "/tmp/$f" ] || exit 1
    if regular "$ROOT/layout/$f"; then cp "$ROOT/layout/$f" "/tmp/$f"; fi
done
[ -f /tmp/ascent_picker_geom ] || echo '80 500' > /tmp/ascent_picker_geom
[ -f /tmp/ascent_picker_size ] || echo '960 96' > /tmp/ascent_picker_size
[ -f /tmp/ascent_overlay_geom ] || echo '50 50' > /tmp/ascent_overlay_geom
[ -f /tmp/ascent_map_size ] || echo '560 340' > /tmp/ascent_map_size
while regular "$ROOT/.enabled"; do
    if regular "$STATE/picker.enabled"; then
        rm -f "$LOCK/picker.stopped"
        if ! alive "$rt" || ! alive "$picker"; then
            if picker_ready; then
                if ! alive "$rt"; then
                    "$ROOT/ascent_picker_rt" >>/tmp/ascent_picker_native.log 2>&1 & rt=$!
                fi
                if ! alive "$picker"; then
                    "$ROOT/ascent_picker_overlay" >>/tmp/ascent_picker_overlay_native.log 2>&1 & picker=$!
                fi
            fi
        fi
    else
        stop_owned "$picker"; picker=''
        stop_owned "$rt"; rt=''
        [ -L "$STATE/picker.enabled" ] || : > "$LOCK/picker.stopped"
    fi
    if regular "$STATE/mapster.enabled"; then
        rm -f "$LOCK/mapster.stopped"
        if ! alive "$map" || ! alive "$bridge"; then
            if mapster_ready; then
                if ! alive "$map"; then
                    ASCENT_MAP_W=560 ASCENT_MAP_H=340 ASCENT_TILE_SLOTS=24 "$ROOT/ascent_map_engine" >>/tmp/ascent_map_native.log 2>&1 & map=$!
                fi
                if ! alive "$bridge"; then
                    "$ROOT/ascent_runtime_bridge" -b 192.168.3.102 -p 50140 -f >>/tmp/ascent_bridge_native.log 2>&1 & bridge=$!
                fi
            fi
        fi
    else
        stop_owned "$map"; map=''
        stop_owned "$bridge"; bridge=''
        [ -L "$STATE/mapster.enabled" ] || : > "$LOCK/mapster.stopped"
    fi
    touch "$LEASE"
    for f in $layout; do
        if regular "/tmp/$f" && ! cmp -s "/tmp/$f" "$ROOT/layout/$f"; then
            temp=$(mktemp "$ROOT/layout/.save.XXXXXX")
            cp "/tmp/$f" "$temp" && mv -f "$temp" "$ROOT/layout/$f"
        fi
    done
    sleep 3
done
