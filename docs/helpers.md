# Testing with a phone or a second router

Some faults show only under load, or only with a router behind the router. These
checks are skipped until you name a helper.

## `CLIENT=`: a phone or laptop that makes the load

Finds connections the NSS firmware refuses when many are opened at once.

    make test HOST=root@192.0.2.10 ACTIVE=1 CLIENT=phone ONLY=loaded

The client must:

- be on the tested router's own Wi-Fi
- accept your SSH key (`CLIENT=` is anything `ssh` accepts, such as `ssh://user@192.0.2.30:8022`)
- have `curl`; an Android phone with Termux will do

It uploads for a minute, 24 files at a time, to a public speed test. That can be
several GB, so do not use a metered link. `load_url` in `devtest.toml` takes
another server.

## `CHILD=`: a second OpenWrt router

Finds faults with the hosts behind a 4-address (WDS) link: a host that moves,
reconnects of the link, a host that falls silent.

    make test HOST=root@192.0.2.10 ACTIVE=1 CHILD=root@192.0.2.20 ONLY=child
    make aging HOST=root@192.0.2.10 CHILD=root@192.0.2.20

The child must have a Wi-Fi uplink with the same SSID as one of the tested
router's access points. The tests move that uplink here, hold it, and let it go
back where it was.

- Whatever is behind the child loses its network for a few seconds, about 12 times.
- If the tested router disappears for a minute, the child lets go by itself, so it is not left cut off.

One check plays a host on your wired network and needs raw sockets. If you do
not run it as root, name a python3 that may open them, in `devtest.local.toml`:

    raw_python = "docker run -i --rm --net=host --cap-add NET_RAW --entrypoint python3 IMAGE -"
