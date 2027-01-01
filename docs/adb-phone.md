# An Android phone on a USB cable

With `adb` you can bring the phone back to your Wi-Fi when it has no network at
all. `adb` can run on this machine or on a router near the phone.

## Bring the phone back to its Wi-Fi

Turn on USB debugging on the phone, connect the cable, run `adb devices` and accept
the key on the phone, with "Always allow". Then:

    tools/android-rejoin.sh "My Wi-Fi"                      # adb on this machine
    tools/android-rejoin.sh "My Wi-Fi" root@192.0.2.20      # adb on a router

The network must be saved on the phone. For `make stress`:

    client_wifi_restart = "tools/android-rejoin.sh 'My Wi-Fi' root@192.0.2.20"

`AFTER=com.termux/.app.TermuxActivity` in front of the command opens that app at the
end. Tried on Android 9 (OnePlus 5T), where it takes 40 to 60 seconds. Other versions
may name things differently on the screen and in `dumpsys`.

## `adb` on a big-endian router

`apk add adb` is enough on little-endian routers (ARM, x86). On big-endian ones, such
as ath79, OpenWrt's `adb` up to 5.0.2-r5 shows the phone as `offline` or asks for
approval every time. The branch `adb-big-endian` of `vulturm/openwrt-ppe-nss` has the
fixes. Build it with the SDK of the router's own release and target, here 25.12.0 and
ath79/mikrotik:

```sh
url=https://downloads.openwrt.org/releases/25.12.0/targets/ath79/mikrotik
sdk=openwrt-sdk-25.12.0-ath79-mikrotik_gcc-14.3.0_musl.Linux-x86_64
curl -fO $url/$sdk.tar.zst
curl -f $url/sha256sums | grep "$sdk" | sha256sum -c
tar --zstd -xf $sdk.tar.zst

git clone -q --depth 1 --filter=blob:none --sparse -b adb-big-endian https://github.com/vulturm/openwrt-ppe-nss adb-src
git -C adb-src sparse-checkout set package/utils/adb

cd $sdk
./scripts/feeds update base
./scripts/feeds install mbedtls zlib
cp -r ../adb-src/package/utils/adb package/
make defconfig
make package/adb/compile -j"$(nproc)"
ls bin/packages/*/base/adb-*.apk
```

If the 217 MB download crawls, take the same file from a mirror, such as
https://ftp.snt.utwente.nl/pub/software/openwrt; the checksum still comes from OpenWrt.

Install it on the router:

```sh
scp -O bin/packages/*/base/adb-*.apk root@192.0.2.20:/tmp/adb.apk
ssh root@192.0.2.20 'apk add --allow-untrusted /tmp/adb.apk; adb kill-server; rm -f /root/.android/adbkey*; adb devices'
```

The `rm` drops a key the old version wrote wrong. Accept the new one on the phone.
