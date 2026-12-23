"""Answers ARP and ping for one made-up host on a wired network, from raw frames.

Run on its own, with the right to open raw sockets:
    python3 responder.py INTERFACE MAC ADDRESS SECONDS
"""

import socket
import struct
import sys
import time

ETH_ARP, ETH_IP, ETH_ALL = 0x0806, 0x0800, 0x0003
PACKET_ADD_MEMBERSHIP, SOL_PACKET, PACKET_MR_PROMISC = 1, 263, 1


def checksum(data):
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xffff) + (total >> 16)
    return ~total & 0xffff


def reply(frame, mac, address):
    """The frame that answers `frame` as the host (mac, address), or None when it asks that host nothing."""
    to, sender, kind = frame[0:6], frame[6:12], struct.unpack("!H", frame[12:14])[0]
    if kind == ETH_ARP and frame[20:22] == b"\0\1" and frame[38:42] == address:
        asker = frame[22:32]
        answer = struct.pack("!HHBBH", 1, ETH_IP, 6, 4, 2) + mac + address + asker
        return (sender + mac + struct.pack("!H", ETH_ARP) + answer).ljust(60, b"\0")
    if kind != ETH_IP or to != mac or frame[30:34] != address or frame[23] != 1:
        return None
    header_length = (frame[14] & 0xf) * 4
    length = struct.unpack("!H", frame[16:18])[0]
    header, body = bytearray(frame[14:14 + header_length]), bytearray(frame[14 + header_length:14 + length])
    if body[0] != 8:
        return None
    header[8] = 64
    header[12:16], header[16:20] = frame[30:34], frame[26:30]
    header[10:12] = b"\0\0"
    header[10:12] = struct.pack("!H", checksum(bytes(header)))
    body[0] = 0
    body[2:4] = b"\0\0"
    body[2:4] = struct.pack("!H", checksum(bytes(body)))
    return sender + mac + struct.pack("!H", ETH_IP) + bytes(header) + bytes(body)


def serve(interface, mac, address, seconds):
    raw = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_ALL))
    raw.bind((interface, 0))
    promiscuous = struct.pack("iHH8s", socket.if_nametoindex(interface), PACKET_MR_PROMISC, 0, b"")
    raw.setsockopt(SOL_PACKET, PACKET_ADD_MEMBERSHIP, promiscuous)
    raw.settimeout(0.5)
    print("ready", flush=True)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            answer = reply(raw.recv(2048), mac, address)
        except TimeoutError:
            continue
        if answer:
            raw.send(answer)


if __name__ == "__main__":
    serve(sys.argv[1], bytes.fromhex(sys.argv[2].replace(":", "")), socket.inet_aton(sys.argv[3]), float(sys.argv[4]))
