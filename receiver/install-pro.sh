#!/bin/sh
# Stage an approved VRX Pro widget payload supplied by the authenticated host.
#
# The Pro ships picker + mapster as ONE unified bundle: a /opt/ascent tree (map
# engine, runtime bridge, the two overlays, ascent-start.sh) plus a picker tree
# under /usrdata/ascent/widgets/picker, with two boot hooks (S99zascent for the
# map overlay, S99zascentpicker for the picker). This mirrors the MAX mapster
# installer (receiver/install-max.sh) -- same atomic hard-link publish, same
# digest table, same fail-to-stock discipline -- but writes the Pro layout.
#
# IT IS DESIGNED TO FAIL BACK TO STOCK. Every payload byte is digest-checked
# before any receiver file is created; a mismatch aborts before the first write.
# Publishing is hard-link only and never replaces a live file. If anything fails,
# the trap removes exactly what this run created and the unit is left stock.
#
# The overlays attach by relaunching GlassesUI with LD_PRELOAD at the next boot
# (ascent-start.sh / S99zascentpicker); app_monitor restores stock GlassesUI if
# that relaunch loses the race, so the worst outcome is a stock VRX. The single
# RC/GPS uart tap is added to S99ar8030 as one grep-guarded, idempotent marked
# line, with the stock file backed up to S99ar8030.orig for surgical removal;
# the adjacent pro-smolrtsp-v1 hook, NetRunner and Service Mode lines are never
# touched. Activation/runtime verification is a separate host lifecycle step.
set -eu
umask 077
[ "$#" -eq 1 ]
payload=$1
root=/opt/ascent
picker=/usrdata/ascent/widgets/picker
runtime=/usrdata/ascent/runtime
state=/usrdata/ascent/widget_state
boot=/etc/init.d/S99zascent
pickerboot=/etc/init.d/S99zascentpicker
s99ar=/etc/init.d/S99ar8030
manifest=$root/ascent.manifest
pmanifest=$picker/ascent.manifest
tap=$picker/libascent_uart_mirror_tap.so
tapmarker='# ascent-picker-uart-tap-v1'
lock=$root/.pro-widget-lock

prepare_directory() {
    if [ ! -e "$1" ] && [ ! -L "$1" ]; then
        prepare_directory "$(dirname "$1")"
        mkdir "$1"
    fi
    [ -d "$1" ] && [ ! -L "$1" ] && [ "$(readlink -f "$1")" = "$1" ]
}
digest_matches() {
    [ -f "$1" ] && [ ! -L "$1" ] || return 1
    hash=$(sha256sum "$1") || return 1
    [ "${hash%% *}" = "$2" ]
}

# member | destination-key | sha256. Validate ALL supplied bytes first.
table='ascent-start.sh|@opt/ascent-start.sh|ebf36e97c09b1ac0ef8aff57b25b4adea03b33b2a5baec81686da87cfe89535c
ascent_map_engine|@opt/bin/ascent_map_engine|1c3feb0d3549928e8f5e47b29665b09fc136354da9081cb245d4c7798081ac4d
ascent_picker_overlay|@opt/bin/ascent_picker_overlay|cb0c85988aebbcf928559536bfab8c9bfac0022185d8f7efc9c375bce4731e0c
ascent_runtime_bridge|@opt/bin/ascent_runtime_bridge|067433ea4599bb8f2c3482daf94a426aea4092a01370b5ea2a2eefc58314a9c8
libascent_frame_overlay.so|@opt/bin/libascent_frame_overlay.so|b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128
ascent_runtime_bridge|@bridge|067433ea4599bb8f2c3482daf94a426aea4092a01370b5ea2a2eefc58314a9c8
ascent_picker_rt|@picker/ascent_picker_rt|933463555123d5f2aab3c30ef39b193f3c6a4a4f5652535ad6ea3fd1626248fe
picker_ascent_picker_overlay|@picker/ascent_picker_overlay|cb0c85988aebbcf928559536bfab8c9bfac0022185d8f7efc9c375bce4731e0c
libascent_uart_mirror_tap.so|@picker/libascent_uart_mirror_tap.so|35b27ea25dc1189bedacfcf15b4193103092bec0cb66421b2e0b3c62e9b5b4b7
picker_libascent_frame_overlay.so|@picker/libascent_frame_overlay.so|b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128
picker-start.sh|@picker/picker-start.sh|fbf70405e99adfd19f5d56aa8a49ddac481de443afc8099b0b9b2636eceb646a
S99zascent|@boot|8ce5712663ea3f239bbe6345eaef967f237e6a66434f34affcfaf7e7ad4f2a49
S99zascentpicker|@pickerboot|fbf70405e99adfd19f5d56aa8a49ddac481de443afc8099b0b9b2636eceb646a'
while IFS='|' read -r member key digest; do
    digest_matches "$payload/$member" "$digest"
done <<EOF
$table
EOF

for dir in "$root" "$root/bin" "$root/maps" "$root/var" "$picker" "$runtime" "$state" "$(dirname "$boot")"; do
    prepare_directory "$dir"
done
mkdir "$lock"
installed=
temporary=
committed=no
cleanup() {
    result=$?
    trap - 0 HUP INT TERM
    set +e
    if [ "$committed" = no ]; then
        for file in $installed; do rm -f "$file" || result=74; done
    fi
    [ -z "$temporary" ] || rm -f "$temporary" || result=74
    rmdir "$lock" 2>/dev/null
    exit "$result"
}
trap cleanup 0
trap 'exit 73' HUP INT TERM

[ ! -L "$manifest" ]
[ ! -L "$pmanifest" ]

destination() {
    case "$1" in
        @bridge) printf '%s\n' "$runtime/ascent_runtime_bridge" ;;
        @boot) printf '%s\n' "$boot" ;;
        @pickerboot) printf '%s\n' "$pickerboot" ;;
        @opt/*) printf '%s\n' "$root/${1#@opt/}" ;;
        @picker/*) printf '%s\n' "$picker/${1#@picker/}" ;;
    esac
}
# Any pre-existing destination must already match (idempotent re-install).
while IFS='|' read -r member key digest; do
    file=$(destination "$key")
    if [ -e "$file" ] || [ -L "$file" ]; then digest_matches "$file" "$digest"; fi
done <<EOF
$table
EOF

# Publish each file by hard-link, never replacing a live file.
while IFS='|' read -r member key digest; do
    file=$(destination "$key")
    if [ ! -e "$file" ]; then
        temporary=$(mktemp "$file.stage.XXXXXX")
        cp "$payload/$member" "$temporary"
        chmod 755 "$temporary"
        digest_matches "$temporary" "$digest"
        ln "$temporary" "$file"
        installed="$installed $file"
        rm "$temporary"
        temporary=
    fi
    digest_matches "$file" "$digest"
done <<EOF
$table
EOF

# Receiver-side verification manifests the two trees sha256sum -c against.
printf '%s  %s\n' \
    1c3feb0d3549928e8f5e47b29665b09fc136354da9081cb245d4c7798081ac4d bin/ascent_map_engine \
    > "$manifest.stage.$$"
printf '%s  %s\n' cb0c85988aebbcf928559536bfab8c9bfac0022185d8f7efc9c375bce4731e0c bin/ascent_picker_overlay >> "$manifest.stage.$$"
printf '%s  %s\n' 067433ea4599bb8f2c3482daf94a426aea4092a01370b5ea2a2eefc58314a9c8 bin/ascent_runtime_bridge >> "$manifest.stage.$$"
printf '%s  %s\n' b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128 bin/libascent_frame_overlay.so >> "$manifest.stage.$$"
printf '%s  %s\n' ebf36e97c09b1ac0ef8aff57b25b4adea03b33b2a5baec81686da87cfe89535c ascent-start.sh >> "$manifest.stage.$$"
(cd "$root" && sha256sum -c "$manifest.stage.$$" >/dev/null)
[ -e "$manifest" ] || { mv "$manifest.stage.$$" "$manifest"; installed="$installed $manifest"; }
rm -f "$manifest.stage.$$"

cp "$payload/../picker-manifest" "$pmanifest.stage.$$" 2>/dev/null || cat > "$pmanifest.stage.$$" <<'PMAN'
933463555123d5f2aab3c30ef39b193f3c6a4a4f5652535ad6ea3fd1626248fe  ascent_picker_rt
cb0c85988aebbcf928559536bfab8c9bfac0022185d8f7efc9c375bce4731e0c  ascent_picker_overlay
35b27ea25dc1189bedacfcf15b4193103092bec0cb66421b2e0b3c62e9b5b4b7  libascent_uart_mirror_tap.so
b9a0ee64bd7213f94b9f366a2754a0c184fee8e1704d4930fa7e931931306128  libascent_frame_overlay.so
fbf70405e99adfd19f5d56aa8a49ddac481de443afc8099b0b9b2636eceb646a  picker-start.sh
PMAN
(cd "$picker" && sha256sum -c "$pmanifest.stage.$$" >/dev/null)
[ -e "$pmanifest" ] || { mv "$pmanifest.stage.$$" "$pmanifest"; installed="$installed $pmanifest"; }
rm -f "$pmanifest.stage.$$"

# RC/GPS uart tap: one grep-guarded, idempotent marked line on the ar_ldy_gnd
# launch, with the stock S99ar8030 backed up for surgical removal. The adjacent
# pro-smolrtsp-v1 hook and every other line are left exactly as found.
if [ -f "$s99ar" ] && [ ! -L "$s99ar" ]; then
    if ! grep -Fq "$tapmarker" "$s99ar"; then
        [ -e "$picker/S99ar8030.orig" ] || {
            cp "$s99ar" "$picker/S99ar8030.orig"
            installed="$installed $picker/S99ar8030.orig"
        }
        awk -v tap="$tap" -v marker="$tapmarker" '
            $0 ~ /nice -n -6 \/ar8030soc\/ar_ldy_gnd/ && index($0, marker) == 0 && !done {
                sub(/nice -n -6 \/ar8030soc\/ar_ldy_gnd/,
                    "LD_PRELOAD=" tap " nice -n -6 /ar8030soc/ar_ldy_gnd")
                $0 = $0 "  " marker
                done=1
            }
            {print}
        ' "$s99ar" > "$s99ar.stage.$$"
        grep -Fq "$tapmarker" "$s99ar.stage.$$"
        chmod 755 "$s99ar.stage.$$"
        mv "$s99ar.stage.$$" "$s99ar"
    fi
fi

committed=yes
echo PRO_WIDGET_FILES_VERIFIED
