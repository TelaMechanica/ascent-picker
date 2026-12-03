#!/bin/sh
# Pro (RK3568, fw 18.21.10) picker+mapster lifecycle over Service Mode SSH.
# The Pro shares the MAX blit-shim overlay (libascent_frame_overlay.so into GlassesUI)
# but differs in three live-captured ways: RC serial /dev/ttyS0 (vs MAX ttyS2), GlassesUI at
# /ar8030soc/GlassesUI (digest 5cfb237f...), and widget host /opt/ascent + /usrdata/ascent/widgets/picker.
# This is the standalone repair mechanic; AC+ Widget Manager wraps the same three verbs.
#
# Usage: pro_widget_lifecycle.sh <status|remove|deploy> <host> <keyfile> [package.tgz]
set -eu
VERB=${1:?verb}; HOST=${2:?host}; KEY=${3:?keyfile}; PKG=${4:-}
SSH="ssh -i $KEY -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=8"
PRO_GLASSESUI_SHA=5cfb237fe224a16d4c922286ac215eba7c783306423f505451e17f589e95e319

case "$VERB" in
status)   # read-only
  $SSH "root@$HOST" '
    echo "glassesui_sha=$(sha256sum /ar8030soc/GlassesUI 2>/dev/null | cut -d" " -f1)"
    echo "picker_overlay=$(pidof ascent_picker_overlay >/dev/null 2>&1 && echo running || echo absent)"
    echo "map_engine=$(pidof ascent_map_engine >/dev/null 2>&1 && echo running || echo absent)"
    echo "rc_tap=$(tr "\0" "\n" < /proc/$(pidof ar_ldy_gnd 2>/dev/null|cut -d" " -f1)/environ 2>/dev/null | grep -q uart_mirror_tap && echo loaded || echo none)"
    echo "hooks=$(ls /etc/init.d/S99zascent* 2>/dev/null | tr "\n" " " )"
    echo "opt_ascent=$(ls /opt/ascent 2>/dev/null | tr "\n" " ")"
    echo "rc_serial=$(for p in $(pidof ar_ldy_gnd 2>/dev/null); do readlink /proc/$p/fd/* 2>/dev/null|grep -o "/dev/ttyS[0-9]"; done | sort -u | tr "\n" " ")"'
  ;;
remove)   # reverse of deploy; restores stock boot, keeps RTSP/NetRunner/Service-Mode, then reboots
  $SSH "root@$HOST" '
    set -e
    [ -x /etc/init.d/S99zascentpicker ] && /etc/init.d/S99zascentpicker stop || true
    [ -x /etc/init.d/S99zascent ] && /etc/init.d/S99zascent stop || true
    [ -f /usrdata/ascent/widgets/picker/S99ar8030.orig ] && cp -a /usrdata/ascent/widgets/picker/S99ar8030.orig /etc/init.d/S99ar8030 || true
    rm -f /etc/init.d/S99zascent /etc/init.d/S99zascentpicker
    rm -rf /opt/ascent/bin /opt/ascent/ascent-start.sh /opt/ascent/ascent.manifest /opt/ascent/maps /opt/ascent/var
    rm -rf /usrdata/ascent/widgets/picker /usrdata/ascent/runtime /usrdata/ascent/widget_state
    nohup reboot >/dev/null 2>&1 &'
  echo "removal issued; Pro will reboot to a clean stock display"
  ;;
deploy)   # install a Pro package (tar rooted at /, carrying /opt/ascent, /usrdata/ascent/widgets/picker,
          # and the three S99 hooks incl. the ttyS0-preload S99ar8030) then reboot to start the overlay.
  [ -n "$PKG" ] && [ -f "$PKG" ] || { echo "deploy needs a package.tgz"; exit 2; }
  cat "$PKG" | $SSH "root@$HOST" '
    set -e
    g=$(sha256sum /ar8030soc/GlassesUI 2>/dev/null | cut -d" " -f1)
    [ "$g" = '"$PRO_GLASSESUI_SHA"' ] || { echo "REFUSE: GlassesUI digest $g != expected Pro gate"; exit 3; }
    tmp=$(mktemp); cat > "$tmp"
    tar xzf "$tmp" -C / && rm -f "$tmp"
    chmod +x /etc/init.d/S99zascent /etc/init.d/S99zascentpicker /etc/init.d/S99ar8030 2>/dev/null || true
    nohup reboot >/dev/null 2>&1 &'
  echo "deploy issued; Pro will reboot and bring up picker+mapster. Verify overlay on the goggles + RC on ttyS0."
  ;;
*) echo "usage: $0 <status|remove|deploy> <host> <keyfile> [package.tgz]"; exit 2 ;;
esac
