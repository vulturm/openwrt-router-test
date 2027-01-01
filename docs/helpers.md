# Testing with a phone or a second router

Some faults show only under load, or only with a router behind the router. Name
the helpers you have in `devtest.local.toml`:

    host = "root@192.0.2.10"        # the router you test
    client = "phone"                # makes the load
    client_mac = "aa:bb:cc:dd:ee:ff"  # its Wi-Fi MAC, so the load runs only while it is on this router
    wds_peer = "root@192.0.2.20"    # connects to the tested router over 4-address Wi-Fi

Each value is anything `ssh` accepts, such as `ssh://user@192.0.2.30:8022`, and
each helper must accept your SSH key.

## `make load`: a phone or laptop

Finds connections the NSS firmware refuses when many are opened at once.

The client must be on the tested router's own Wi-Fi and have `curl`. An Android
phone with Termux will do.

It uploads for a minute, 24 files at a time, to a public speed test. That can be
several GB, so do not use a metered link. `load_url` takes another server.
If the client is on a dynamic VLAN, that VLAN's interfaces then get names without
a number (`devtest-a`), and the upload runs again. Clients of those networks
reconnect twice. Only files in `/tmp` change, so a reboot undoes it.

`make nss-crash` uses the client too, to see that connections are accelerated
again after the restarts.

## `make stress`: the same phone, with iperf3

The client also needs `iperf3` and an address this machine can reach, and
`client_mac` must be set. Keep it close to the tested router and on its charger:
one that is far away stays on another access point after the first crash.

If it stays away even so, name a command on this machine that brings it back. It
has 120 seconds. For a laptop with NetworkManager:

    client_wifi_restart = "ssh laptop 'nohup sh -c \"sleep 1; nmcli radio wifi off; sleep 4; nmcli radio wifi on\" >/dev/null 2>&1 </dev/null &'"

The laptop must do both steps by itself, as here: the first one ends the SSH connection.

On Android a Wi-Fi restart may not be enough. Android 9 leaves a network that refused
the phone alone for 5 minutes, even across a restart. Choosing the network in the
Wi-Fi settings ends that, and a script can do it with `adb` over a USB cable:
`uiautomator dump` tells where the network is on the screen, `input tap` chooses it.

## `make wds`: a second OpenWrt router

Finds faults with the hosts behind a 4-address (WDS) link: a host that moves,
reconnects of the link. `make aging` checks that a host that falls silent is kept.

    second router  --- 4-address Wi-Fi --->  tested router  --->  your network

The second router's Wi-Fi uplink must use the same SSID and band as an access
point of the tested router that takes 4-address stations (`wds '1'`). The test moves that uplink here, holds it, and lets it go
back where it was.

- Whatever is behind the second router loses its network for a few seconds, about 12 times.
- If the tested router disappears for a minute, the second one lets go by itself, so it is not left cut off.

If the second router has a radio with no interface on it, that radio also plays two
clients of a dynamic VLAN, to see that `isolate` keeps them apart. The access point
they join restarts three times. It must have a passphrase for that VLAN which any
station may use.

One check plays a host on your wired network and needs raw sockets. If you do
not run it as root, name a python3 that may open them:

    raw_python = "docker run -i --rm --init --net=host --cap-add NET_RAW --entrypoint python3 IMAGE -"
