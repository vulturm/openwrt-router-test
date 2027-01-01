#!/bin/bash
# android-rejoin.sh SSID [SSH-HOST]
# Brings an Android phone back to a saved Wi-Fi network by choosing it on the screen,
# the only thing that ends the 5 minutes for which Android 9 avoids a network that refused it.
# adb runs on SSH-HOST, or here without one. AFTER=package/activity is opened at the end.
SSID=$1 HOST=$2
case $SSID in
  ''|*[!A-Za-z0-9\ ._-]*) echo "usage: $0 SSID [SSH-HOST] (SSID: letters, digits, space . _ -)" >&2; exit 2;;
esac

on_host() { if [ -n "$HOST" ]; then timeout 35 ssh -n -o BatchMode=yes -o ConnectTimeout=6 "$HOST" "$1"; else timeout 35 bash -c "$1" </dev/null; fi; }
phone() { on_host "adb shell '$1' </dev/null" | tr -d '\r'; }
connected() { phone 'dumpsys wifi | grep -m1 mWifiInfo' | grep -q "SSID: $SSID,.*COMPLETED"; }
leave() {
  phone 'am force-stop com.android.settings; input keyevent KEYCODE_HOME'
  [ -z "$AFTER" ] || phone "am start -W -n $AFTER >/dev/null; sleep 2; case \$(dumpsys input_method) in *mInputShown=true*) input keyevent KEYCODE_BACK;; esac"
  on_host 'adb kill-server'
}
# Where the network is in the list: "left top right bottom", or nothing.
find_network() {
  phone "svc wifi enable; input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard; am force-stop com.android.settings
    am start -W -a android.settings.WIFI_SETTINGS >/dev/null; sleep 2; f=/data/local/tmp/wifi.xml
    for i in 1 2 3 4 5; do uiautomator dump \$f >/dev/null 2>&1; grep -q \"text=.$SSID.\" \$f && break; sleep 1; done; cat \$f; rm -f \$f" |
    grep -oE "text=\"$SSID\"[^>]*bounds=\"[^\"]*\"" | head -1 | sed -E 's/.*bounds="\[([0-9]+),([0-9]+)\]\[([0-9]+),([0-9]+)\]"/\1 \2 \3 \4/'
}

on_host 'adb get-state' >/dev/null || { echo "adb finds no phone that accepts it" >&2; exit 1; }
connected && { echo "already on $SSID"; on_host 'adb kill-server'; exit 0; }
trap leave EXIT
for _ in 1 2 3 4; do
  read -r left top right bottom < <(find_network)
  connected && break
  [ -n "$bottom" ] || continue
  phone "input tap $(((left + right) / 2)) $(((top + bottom) / 2)); sleep 4"
  connected && break
done
connected || { echo "still not on $SSID" >&2; exit 1; }
echo "on $SSID"
