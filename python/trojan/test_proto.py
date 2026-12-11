import hashlib
import unittest

import proto


class ProtoTest(unittest.TestCase):
    def test_request_layout(self):
        r = proto.request(b"h", proto.CONNECT, "example.com", 443)
        self.assertEqual(r, b"h\r\n\x01\x03\x0bexample.com\x01\xbb\r\n")
        r = proto.request(b"h", proto.UDP_ASSOCIATE, "1.2.3.4", 53)
        self.assertEqual(r[3:], b"\x03\x01\x01\x02\x03\x04\x00\x35\r\n")

    def test_hash_matches_rust_plugin(self):
        self.assertEqual(
            hashlib.sha224(b"example").hexdigest(),
            "312b3e578a63c0a34ed3f359263f01259e5cda07df73771d26928be5",
        )

    def test_udp_round_trip_across_partial_reads(self):
        wire = (
            proto.encode_udp("::1", 53, b"abc")
            + proto.encode_udp("example.org", 80, b"")
            + proto.encode_udp("10.0.0.1", 9, bytes([7]) * 300)
        )
        buf, got = bytearray(), []
        for b in wire:
            buf.append(b)
            while (f := proto.decode_udp(buf)) is not None:
                got.append(f)
        self.assertEqual(buf, bytearray())
        self.assertEqual(
            got,
            [
                proto.Frame("::1", 53, b"abc"),
                proto.Frame("example.org", 80, b""),
                proto.Frame("10.0.0.1", 9, bytes([7]) * 300),
            ],
        )

    def test_rejects_garbage(self):
        with self.assertRaises(ValueError):
            proto.decode_udp(bytearray(b"\x09\x00\x00"))
        with self.assertRaises(ValueError):
            proto.encode_udp("a", 1, bytes(70_000))


if __name__ == "__main__":
    unittest.main()
