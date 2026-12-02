#!/bin/sh
# Operates only on the reviewed shared Classic supervisor layout.
set -eu
umask 077
root=/usrdata/ascent/native-widgets-v1
state=/usrdata/ascent/widget_state
stage=/usrdata/ascent/.picker-classic-staged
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
    digest "$root/native-start.sh" 364816ccac19c3e3159178b56210398804f1ed6aa7e5ac9ca30090e53332e503 || exit 3
    digest "$root/payload.sha256" 120078f4e91e3f6aad83bd33a8ea7acf4bb017d464ffa60fed266f04856c782d || exit 3
    (cd "$root" && sha256sum -c payload.sha256 >/dev/null) || exit 3
fi
[ -f "$root/payload.sha256" ] && [ ! -L "$root/payload.sha256" ] || exit 3
if grep -E 'ascent_picker_(rt|overlay|ipc_client)' "$root/payload.sha256" >/dev/null; then
    exit 3
else
    [ "$?" -eq 1 ] || exit 3
fi

lock="$state/.picker-lifecycle"
if [ "$action" = status ]; then
    [ ! -e "$lock" ] || exit 4
else
    mkdir "$lock" || exit 4
    trap 'rmdir "$lock"' EXIT
    trap 'exit 1' HUP INT TERM
fi
present=0
[ ! -L "$marker" ] && { [ ! -e "$marker" ] || [ -f "$marker" ]; } || exit 3

for name in $names; do
    case "$name" in
        ascent_picker_rt) expected=52a7c762d95dc13da22810e6c2b2c745a9d4dc7df02de8d77f38de11541a1ced ;;
        ascent_picker_overlay) expected=cffb0d28d1ca98ef7f3aecccd9d13459551950deef8ffc2fafa157d881931830 ;;
        ascent_picker_ipc_client) expected=88972c8684f66cd860fc30bd0f271686e44e1e8b0597df8615cae6eea1c99302 ;;
    esac
    if [ -e "$root/$name" ] || [ -L "$root/$name" ]; then
        digest "$root/$name" "$expected" || exit 3
        present=$((present + 1))
    fi
    if [ "$action" = load ]; then
        [ -d "$stage" ] && [ "$(readlink -f "$stage")" = "$stage" ] || exit 3
        digest "$stage/$name" "$expected" || exit 3
    fi
done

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
        printf '%s\n' PICKER_CLASSIC_UNLOADED
        ;;
esac
