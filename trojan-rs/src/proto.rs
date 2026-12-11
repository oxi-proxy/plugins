//! Trojan wire format.

use sha2::{Digest, Sha224};
use std::net::IpAddr;

pub const CMD_CONNECT: u8 = 0x01;
pub const CMD_UDP_ASSOCIATE: u8 = 0x03;

const ATYP_IPV4: u8 = 0x01;
const ATYP_DOMAIN: u8 = 0x03;
const ATYP_IPV6: u8 = 0x04;

/// Hex SHA-224 of the password, as sent in every request.
pub fn password_hash(password: &str) -> String {
    Sha224::digest(password.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

fn put_addr(buf: &mut Vec<u8>, host: &str, port: u16) -> Result<(), String> {
    match host.parse::<IpAddr>() {
        Ok(IpAddr::V4(ip)) => {
            buf.push(ATYP_IPV4);
            buf.extend_from_slice(&ip.octets());
        }
        Ok(IpAddr::V6(ip)) => {
            buf.push(ATYP_IPV6);
            buf.extend_from_slice(&ip.octets());
        }
        Err(_) => {
            let len = u8::try_from(host.len()).map_err(|_| format!("domain too long: {host}"))?;
            buf.push(ATYP_DOMAIN);
            buf.push(len);
            buf.extend_from_slice(host.as_bytes());
        }
    }
    buf.extend_from_slice(&port.to_be_bytes());
    Ok(())
}

/// `hash CRLF cmd addr port CRLF`
pub fn request(hash: &str, cmd: u8, host: &str, port: u16) -> Result<Vec<u8>, String> {
    let mut buf = Vec::with_capacity(hash.len() + host.len() + 12);
    buf.extend_from_slice(hash.as_bytes());
    buf.extend_from_slice(b"\r\n");
    buf.push(cmd);
    put_addr(&mut buf, host, port)?;
    buf.extend_from_slice(b"\r\n");
    Ok(buf)
}

/// `addr port len CRLF payload`
pub fn encode_udp(host: &str, port: u16, data: &[u8]) -> Result<Vec<u8>, String> {
    let len =
        u16::try_from(data.len()).map_err(|_| format!("udp payload too large: {}", data.len()))?;
    let mut buf = Vec::with_capacity(data.len() + host.len() + 10);
    put_addr(&mut buf, host, port)?;
    buf.extend_from_slice(&len.to_be_bytes());
    buf.extend_from_slice(b"\r\n");
    buf.extend_from_slice(data);
    Ok(buf)
}

#[derive(Debug, PartialEq)]
pub struct UdpFrame {
    pub host: String,
    pub port: u16,
    pub data: Vec<u8>,
}

/// Takes one complete frame off the front of `buf`, or returns `None` until
/// enough bytes have arrived.
pub fn decode_udp(buf: &mut Vec<u8>) -> Result<Option<UdpFrame>, String> {
    let Some(&atyp) = buf.first() else {
        return Ok(None);
    };
    let (host, addr_len) = match atyp {
        ATYP_IPV4 => {
            let Some(b) = buf.get(1..5) else {
                return Ok(None);
            };
            (IpAddr::from(<[u8; 4]>::try_from(b).unwrap()).to_string(), 5)
        }
        ATYP_IPV6 => {
            let Some(b) = buf.get(1..17) else {
                return Ok(None);
            };
            (
                IpAddr::from(<[u8; 16]>::try_from(b).unwrap()).to_string(),
                17,
            )
        }
        ATYP_DOMAIN => {
            let Some(&len) = buf.get(1) else {
                return Ok(None);
            };
            let end = 2 + len as usize;
            let Some(b) = buf.get(2..end) else {
                return Ok(None);
            };
            let host = String::from_utf8(b.to_vec()).map_err(|_| "bad domain")?;
            (host, end)
        }
        other => return Err(format!("bad address type {other}")),
    };
    let Some(rest) = buf.get(addr_len..addr_len + 6) else {
        return Ok(None);
    };
    let port = u16::from_be_bytes([rest[0], rest[1]]);
    let len = u16::from_be_bytes([rest[2], rest[3]]) as usize;
    if &rest[4..6] != b"\r\n" {
        return Err("missing CRLF in udp frame".into());
    }
    let start = addr_len + 6;
    if buf.len() < start + len {
        return Ok(None);
    }
    let data = buf[start..start + len].to_vec();
    buf.drain(..start + len);
    Ok(Some(UdpFrame { host, port, data }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hash_matches_reference() {
        assert_eq!(
            password_hash("example"),
            "312b3e578a63c0a34ed3f359263f01259e5cda07df73771d26928be5"
        );
    }

    #[test]
    fn request_layout() {
        let r = request("h", CMD_CONNECT, "example.com", 443).unwrap();
        let mut want = b"h\r\n\x01\x03\x0bexample.com".to_vec();
        want.extend_from_slice(&443u16.to_be_bytes());
        want.extend_from_slice(b"\r\n");
        assert_eq!(r, want);

        let r = request("h", CMD_UDP_ASSOCIATE, "1.2.3.4", 53).unwrap();
        assert_eq!(&r[3..], b"\x03\x01\x01\x02\x03\x04\x00\x35\r\n");
    }

    #[test]
    fn udp_round_trip_across_partial_reads() {
        let mut wire = encode_udp("::1", 53, b"abc").unwrap();
        wire.extend(encode_udp("example.org", 80, b"").unwrap());
        wire.extend(encode_udp("10.0.0.1", 9, &[7; 300]).unwrap());

        let mut buf = Vec::new();
        let mut got = Vec::new();
        for b in wire {
            buf.push(b);
            while let Some(f) = decode_udp(&mut buf).unwrap() {
                got.push(f);
            }
        }
        assert!(buf.is_empty());
        assert_eq!(
            got,
            vec![
                UdpFrame {
                    host: "::1".into(),
                    port: 53,
                    data: b"abc".to_vec()
                },
                UdpFrame {
                    host: "example.org".into(),
                    port: 80,
                    data: vec![]
                },
                UdpFrame {
                    host: "10.0.0.1".into(),
                    port: 9,
                    data: vec![7; 300]
                },
            ]
        );
    }

    #[test]
    fn rejects_garbage() {
        let mut buf = vec![9, 0, 0];
        assert!(decode_udp(&mut buf).is_err());
        assert!(encode_udp("a", 1, &vec![0; 70_000]).is_err());
    }
}
