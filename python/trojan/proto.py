"""Trojan wire format. Pure Python, so it can be tested without building the
component."""

import ipaddress
import struct
from dataclasses import dataclass

CONNECT = 0x01
UDP_ASSOCIATE = 0x03


@dataclass
class Frame:
    host: str
    port: int
    data: bytes


def request(password_hash: bytes, cmd: int, host: str, port: int) -> bytes:
    """`hash CRLF cmd addr port CRLF`"""
    return password_hash + b"\r\n" + bytes([cmd]) + encode_addr(host, port) + b"\r\n"


def encode_addr(host: str, port: int) -> bytes:
    try:
        ip = ipaddress.ip_address(host)
        head = (b"\x01" if ip.version == 4 else b"\x04") + ip.packed
    except ValueError:
        name = host.encode()
        if len(name) > 255:
            raise ValueError(f"domain too long: {host}")
        head = b"\x03" + bytes([len(name)]) + name
    return head + struct.pack(">H", port)


def encode_udp(host: str, port: int, data: bytes) -> bytes:
    """`addr port len CRLF payload`"""
    if len(data) > 0xFFFF:
        raise ValueError(f"udp payload too large: {len(data)}")
    return encode_addr(host, port) + struct.pack(">H", len(data)) + b"\r\n" + data


def decode_udp(buf: bytearray) -> Frame | None:
    """Takes one frame off the front of `buf`, or returns None until a whole
    frame has arrived."""
    if not buf:
        return None
    atyp = buf[0]
    if atyp == 0x01:
        end = 5
    elif atyp == 0x04:
        end = 17
    elif atyp == 0x03:
        if len(buf) < 2:
            return None
        end = 2 + buf[1]
    else:
        raise ValueError(f"bad address type {atyp}")
    if len(buf) < end + 6:
        return None
    port, size = struct.unpack_from(">HH", buf, end)
    if buf[end + 4 : end + 6] != b"\r\n":
        raise ValueError("missing CRLF in udp frame")
    start = end + 6
    if len(buf) < start + size:
        return None
    raw = bytes(buf[1:end])
    host = raw[1:].decode() if atyp == 0x03 else str(ipaddress.ip_address(raw))
    data = bytes(buf[start : start + size])
    del buf[: start + size]
    return Frame(host, port, data)
