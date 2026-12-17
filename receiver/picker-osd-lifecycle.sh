#!/bin/sh
# Operates only on the reviewed shared Ascent VRX supervisor layout.
set -eu
umask 077
root=/usrdata/ascent/native-widgets-v1
state=/usrdata/ascent/widget_state
stage=/tmp/ascent-picker-classic-staged
marker="$state/picker.enabled"
supervisor=/tmp/ascent-native-supervisor
stopped="$supervisor/picker.stopped"
names='ascent_picker_rt ascent_picker_overlay ascent_picker_ipc_client'
case "${1:-}" in load|unload|status) action=$1;; *) exit 2;; esac

digest() {
    [ -f "$1" ] && [ ! -L "$1" ] || return 1
    hash=$(sha256sum "$1") || return 1
    [ "${hash%% *}" = "$2" ]
}

for directory in "$root" "$state"; do
    [ -d "$directory" ] && [ "$(readlink -f "$directory")" = "$directory" ] || exit 3
done
if ! digest "$root/native-start.sh" 252f2928fbc2e91a6a662b3e0380f92d31817458a801acb6b52e0a03ec7f60f5; then
    if digest "$root/native-start.sh" 13c85c672112fbf1e1e2daa794c6cf1a35fb90b6d7ad9310f454ebcf6d65b74d; then
        digest "$root/payload.sha256" 71baf3022c331b48b9c3cb79cd408b8c0f40d576ade8f97a03f435c3e40a6df8 || exit 3
    else
        digest "$root/native-start.sh" df26872db8fec9520523a45f4394be6fef504140c3499b9e27e8237f40ce3507 || exit 3
        digest "$root/payload.sha256" 7e8a64af122a603e03a784a9c3865ef8c61fbd65145f8af304b47077b9aedc41 || digest "$root/payload.sha256" e3cf653ec7b2e79124b072eee8d1c40e37580f9bc06038f3d04256b6d24e5347 || digest "$root/payload.sha256" 84c66b1f4619e5714a41d0c2f651b8eebd1cc3c69179e8ab58658c3626ba19e3 || exit 3
    fi
    (cd "$root" && sha256sum -c payload.sha256 >/dev/null) || exit 3
fi
[ -f "$root/payload.sha256" ] && [ ! -L "$root/payload.sha256" ] || exit 3
if grep -E 'ascent_picker_(rt|overlay|ipc_client)' "$root/payload.sha256" >/dev/null; then
    exit 3
else
    [ "$?" -eq 1 ] || exit 3
fi

# Volatile lock. A receiver restart clears an interrupted operation.
lock=/tmp/ascent-picker-lifecycle
if [ "$action" = status ]; then
    [ ! -e "$lock" ] || exit 4
else
    mkdir "$lock" || exit 4
    trap 'rmdir "$lock"' EXIT
    trap 'exit 1' HUP INT TERM
fi
if [ "$action" = load ]; then
    digest "$root/native-start.sh" 13c85c672112fbf1e1e2daa794c6cf1a35fb90b6d7ad9310f454ebcf6d65b74d || exit 3
fi
present=0
generation=none
[ ! -L "$marker" ] && { [ ! -e "$marker" ] || [ -f "$marker" ]; } || exit 3

for name in $names; do
    case "$name" in
        ascent_picker_rt) expected=3701136b25f2a0c0fe997d4c43f7e9416f8a958042c51696398bd806b016b50c; previous=52a7c762d95dc13da22810e6c2b2c745a9d4dc7df02de8d77f38de11541a1ced ;;
        ascent_picker_overlay) expected=37865b2eb3b5b5c327d087d270889c25370dc4807a8af899cb2c9f2e57f5dfa5; previous=cffb0d28d1ca98ef7f3aecccd9d13459551950deef8ffc2fafa157d881931830 ;;
        ascent_picker_ipc_client) previous=none; expected=88972c8684f66cd860fc30bd0f271686e44e1e8b0597df8615cae6eea1c99302 ;;
    esac
    if [ -e "$root/$name" ] || [ -L "$root/$name" ]; then
        if digest "$root/$name" "$expected"; then
            if [ "$previous" != none ]; then
                [ "$generation" != old ] || exit 3
                generation=current
            fi
        else
            digest "$root/$name" "$previous" || exit 3
            [ "$generation" != current ] || exit 3
            generation=old
        fi
        present=$((present + 1))
    fi
    if [ "$action" = load ]; then
        [ -d "$stage" ] && [ "$(readlink -f "$stage")" = "$stage" ] || exit 3
        digest "$stage/$name" "$expected" || exit 3
    fi
done

stop_picker() {
        if [ -d "$supervisor" ]; then
            [ "$(readlink -f "$supervisor")" = "$supervisor" ] || exit 3
            rm -f "$stopped"
        fi
        rm -f "$marker"
        attempt=0
        while :; do
            running=no
            for process in /proc/[0-9]*/exe; do
                executable=$(readlink "$process" 2>/dev/null) || continue
                case "$executable" in
                    "$root/ascent_picker_rt"|"$root/ascent_picker_overlay") running=yes; break ;;
                esac
            done
            if [ "$running" = no ]; then
                if [ ! -e "$supervisor" ] ||
                   { [ -f "$stopped" ] && [ ! -L "$stopped" ]; }; then
                    break
                fi
            fi
            [ "$attempt" -lt 15 ] || exit 6
            attempt=$((attempt + 1))
            sleep 1
        done
        for name in $names; do rm -f "$root/$name"; done
        sync
}
case "$action" in
    status)
        if [ "$present" -eq 0 ] && [ ! -e "$marker" ]; then
            for process in /proc/[0-9]*/exe; do
                executable=$(readlink "$process" 2>/dev/null) || continue
                case "$executable" in "$root/ascent_picker_rt"*|"$root/ascent_picker_overlay"*) exit 3;; esac
            done
            echo PICKER_CLASSIC_ABSENT
        elif [ "$present" -eq 3 ] && [ -f "$marker" ]; then
            echo PICKER_CLASSIC_ENABLED
        else
            echo PICKER_CLASSIC_PARTIAL
        fi
        ;;
    load)
        # Stop only Picker through the existing supervisor. Keep the Mapster
        # marker and processes intact, including on interrupted upgrades.
        if [ "$generation" = old ]; then
            [ "$present" -eq 3 ] || exit 3
            stop_picker
        fi
        for name in $names; do
            if [ ! -e "$root/$name" ]; then
                temporary=$(mktemp "$root/.picker-stage.XXXXXX")
                if ! cp "$stage/$name" "$temporary" || ! chmod 755 "$temporary" ||
                   ! ln "$temporary" "$root/$name"; then
                    rm -f "$temporary"
                    exit 5
                fi
                rm -f "$temporary"
            fi
        done
        if [ ! -e "$marker" ]; then (set -C; : > "$marker"); fi
        sync
        printf '%s\n' PICKER_CLASSIC_LOAD_STAGED
        ;;
    unload)
        stop_picker
        printf '%s\n' PICKER_CLASSIC_UNLOADED
        ;;
esac
