//! Trojan outbound for clash-rs, as an `oxi-proxy:plugin` component.
//!
//! TLS is done by the host. Transports (`network: ws`/`grpc`) are not
//! supported yet.

pub mod proto;

#[cfg(target_family = "wasm")]
mod plugin {
    use serde::Deserialize;
    use wit_bindgen::{StreamReader, StreamResult};

    use crate::proto;

    wit_bindgen::generate!({
        path: "../../wit",
        world: "plugin",
        generate_all,
    });

    use exports::oxi_proxy::plugin::outbound::{Address, Guest, GuestProxy, Packet, Proxy};
    use oxi_proxy::plugin::{host::Dialer, types::TlsOptions};

    const READ_SIZE: usize = 64 * 1024;

    #[derive(Deserialize)]
    #[serde(rename_all = "kebab-case")]
    struct Options {
        server: String,
        port: u16,
        password: String,
        sni: Option<String>,
        #[serde(default)]
        skip_cert_verify: bool,
        alpn: Option<Vec<String>>,
        #[serde(default)]
        udp: bool,
        network: Option<String>,
    }

    struct Component;

    impl Guest for Component {
        type Proxy = Trojan;
    }

    struct Trojan {
        server: Address,
        tls: TlsOptions,
        hash: String,
        udp: bool,
    }

    // Writes `header`, then copies `from` into `to` until either side ends.
    async fn send(
        header: Vec<u8>,
        mut from: StreamReader<u8>,
        mut to: wit_bindgen::StreamWriter<u8>,
    ) {
        if !to.write_all(header).await.is_empty() {
            return;
        }
        loop {
            let (res, buf) = from.read(Vec::with_capacity(READ_SIZE)).await;
            if !buf.is_empty() && !to.write_all(buf).await.is_empty() {
                return;
            }
            if !matches!(res, StreamResult::Complete(_)) {
                return;
            }
        }
    }

    impl GuestProxy for Trojan {
        fn create(options: String) -> Result<Proxy, String> {
            let o: Options = serde_json::from_str(&options).map_err(|e| e.to_string())?;
            if let Some(n) = o.network.as_deref().filter(|n| *n != "tcp") {
                return Err(format!("network `{n}` is not supported by this plugin"));
            }
            Ok(Proxy::new(Trojan {
                tls: TlsOptions {
                    sni: Some(o.sni.unwrap_or_else(|| o.server.clone())),
                    alpn: o
                        .alpn
                        .unwrap_or_else(|| vec!["h2".into(), "http/1.1".into()]),
                    skip_cert_verify: o.skip_cert_verify,
                },
                server: Address {
                    host: o.server,
                    port: o.port,
                },
                hash: proto::password_hash(&o.password),
                udp: o.udp,
            }))
        }

        fn supports_udp(&self) -> bool {
            self.udp
        }

        async fn connect_stream(
            &self,
            dialer: Dialer,
            target: Address,
            tx: StreamReader<u8>,
        ) -> Result<StreamReader<u8>, String> {
            let header = proto::request(&self.hash, proto::CMD_CONNECT, &target.host, target.port)?;
            let (w, r) = wit_stream::new::<u8>();
            wit_bindgen::spawn_local(send(header, tx, w));
            dialer
                .connect_tls(self.server.clone(), self.tls.clone(), r)
                .await
        }

        async fn connect_datagram(
            &self,
            dialer: Dialer,
            mut tx: StreamReader<Packet>,
        ) -> Result<StreamReader<Packet>, String> {
            let header = proto::request(&self.hash, proto::CMD_UDP_ASSOCIATE, "0.0.0.0", 0)?;
            let (mut w, r) = wit_stream::new::<u8>();
            wit_bindgen::spawn_local(async move {
                if !w.write_all(header).await.is_empty() {
                    return;
                }
                while let Some(p) = tx.next().await {
                    let Ok(frame) = proto::encode_udp(&p.addr.host, p.addr.port, &p.data) else {
                        continue;
                    };
                    if !w.write_all(frame).await.is_empty() {
                        return;
                    }
                }
            });
            let mut rx = dialer
                .connect_tls(self.server.clone(), self.tls.clone(), r)
                .await?;
            let (mut out, packets) = wit_stream::new::<Packet>();
            wit_bindgen::spawn_local(async move {
                let mut buf = Vec::new();
                loop {
                    let (res, chunk) = rx.read(Vec::with_capacity(READ_SIZE)).await;
                    buf.extend_from_slice(&chunk);
                    loop {
                        match proto::decode_udp(&mut buf) {
                            Ok(Some(f)) => {
                                let p = Packet {
                                    data: f.data,
                                    addr: Address {
                                        host: f.host,
                                        port: f.port,
                                    },
                                };
                                if out.write_one(p).await.is_some() {
                                    return;
                                }
                            }
                            Ok(None) => break,
                            Err(_) => return,
                        }
                    }
                    if !matches!(res, StreamResult::Complete(_)) {
                        return;
                    }
                }
            });
            Ok(packets)
        }
    }

    export!(Component);
}
