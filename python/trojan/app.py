"""Trojan outbound for clash-rs, written in Python.

Same options and wire format as the Rust `trojan` plugin. TLS is done by the
host, so the plugin only adds Trojan's request header and UDP framing.
"""

import hashlib
import json

import componentize_py_async_support as aio
import wit
from componentize_py_async_support.streams import (
    ByteStreamReader,
    ByteStreamWriter,
    StreamReader,
    StreamWriter,
)
from componentize_py_types import Err
from wit.exports.oxi_proxy.plugin_v0_1 import outbound
from wit.imports.oxi_proxy.plugin_v0_1.host import Dialer
from wit.imports.oxi_proxy.plugin_v0_1.types import Address, Packet, TlsOptions

import proto

READ_SIZE = 64 * 1024


# Pumps, run with `aio.spawn` so they outlive the call that starts them


async def send_bytes(header: bytes, src: ByteStreamReader, dst: ByteStreamWriter) -> None:
    with src, dst:
        await dst.write_all(header)
        while not src.writer_dropped and not dst.reader_dropped:
            data = await src.read(READ_SIZE)
            if data:
                await dst.write_all(data)


async def send_packets(header: bytes, src: StreamReader[Packet], dst: ByteStreamWriter) -> None:
    with src, dst:
        await dst.write_all(header)
        while not src.writer_dropped and not dst.reader_dropped:
            for p in await src.read(64):
                try:
                    frame = proto.encode_udp(p.addr.host, p.addr.port, p.data)
                except ValueError:
                    continue
                await dst.write_all(frame)


async def recv_packets(src: ByteStreamReader, dst: StreamWriter[Packet]) -> None:
    buf = bytearray()
    with src, dst:
        while not src.writer_dropped and not dst.reader_dropped:
            buf += await src.read(READ_SIZE)
            try:
                while (f := proto.decode_udp(buf)) is not None:
                    await dst.write_all([Packet(f.data, Address(f.host, f.port))])
            except ValueError:
                return


# The plugin


class Trojan(outbound.Proxy):
    def __init__(self, server: Address, tls: TlsOptions, password: str, udp: bool):
        self.server = server
        self.tls = tls
        self.hash = hashlib.sha224(password.encode()).hexdigest().encode()
        self.udp = udp

    @classmethod
    def create(cls, options: str) -> "Trojan":
        o = json.loads(options)
        for key in ("server", "port", "password"):
            if key not in o:
                raise Err(f"missing option `{key}`")
        network = o.get("network") or "tcp"
        if network != "tcp":
            raise Err(f"network `{network}` is not supported by this plugin")
        tls = TlsOptions(
            sni=o.get("sni") or o["server"],
            alpn=o.get("alpn") or ["h2", "http/1.1"],
            skip_cert_verify=bool(o.get("skip-cert-verify", False)),
        )
        return cls(Address(o["server"], int(o["port"])), tls, str(o["password"]), bool(o.get("udp", False)))

    def request(self, cmd: int, host: str, port: int) -> bytes:
        try:
            return proto.request(self.hash, cmd, host, port)
        except ValueError as e:
            raise Err(str(e))

    def supports_udp(self) -> bool:
        return self.udp

    async def connect_stream(self, dialer: Dialer, target: Address, tx: ByteStreamReader) -> ByteStreamReader:
        header = self.request(proto.CONNECT, target.host, target.port)
        to_server, upstream = wit.byte_stream()
        aio.spawn(send_bytes(header, tx, to_server))
        with dialer:
            return await dialer.connect_tls(self.server, self.tls, upstream)

    async def connect_datagram(self, dialer: Dialer, tx: StreamReader[Packet]) -> StreamReader[Packet]:
        header = self.request(proto.UDP_ASSOCIATE, "0.0.0.0", 0)
        to_server, upstream = wit.byte_stream()
        aio.spawn(send_packets(header, tx, to_server))
        with dialer:
            downstream = await dialer.connect_tls(self.server, self.tls, upstream)
        to_app, packets = wit.oxi_proxy_plugin_v0_1_types_packet_stream()
        aio.spawn(recv_packets(downstream, to_app))
        return packets


@outbound.guest
class Outbound:
    proxy = Trojan
