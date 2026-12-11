# Rust plugins

Plugins written in Rust with [wit-bindgen](https://github.com/bytecodealliance/wit-bindgen), in one Cargo workspace.

| Plugin | Output |
|---|---|
| [trojan](trojan) | `target/wasm32-wasip2/release/trojan.wasm` |

## Build and test

```sh
cd rust
cargo test --workspace --lib                     # wire-format tests, run natively
cargo build --release --target wasm32-wasip2     # → target/wasm32-wasip2/release/*.wasm
```

`rust-toolchain.toml` installs the `wasm32-wasip2` target. The release profile optimizes for size; the Trojan plugin is about 230 KB.

## Writing a plugin

Add a crate to the workspace with:

```toml
[lib]
crate-type = ["cdylib", "rlib"]   # rlib lets `cargo test` run natively

[dependencies]
wit-bindgen.workspace = true      # 0.64+, with the async-spawn feature
```

Generate bindings from the shared WIT and implement `GuestProxy`. The core of [`trojan/src/lib.rs`](trojan/src/lib.rs):

```rust
wit_bindgen::generate!({ path: "../../wit", world: "plugin", generate_all });

impl GuestProxy for Trojan {
    fn create(options: String) -> Result<Proxy, String> {
        let o: Options = serde_json::from_str(&options).map_err(|e| e.to_string())?;
        // ...
    }

    async fn connect_stream(
        &self,
        dialer: Dialer,
        target: Address,
        tx: StreamReader<u8>,
    ) -> Result<StreamReader<u8>, String> {
        let header = proto::request(&self.hash, proto::CMD_CONNECT, &target.host, target.port)?;
        let (w, r) = wit_stream::new::<u8>();
        wit_bindgen::spawn_local(send(header, tx, w));   // header, then copy `tx`
        dialer.connect_tls(self.server.clone(), self.tls.clone(), r).await
    }
    // supports_udp, connect_datagram ...
}

export!(Component);
```

Things to know:

- **Streams**: `wit_stream::new::<T>()` returns a `(writer, reader)` pair. Dropping a writer ends the stream for the reader.
- **Background work**: a connection keeps running after `connect_stream` returns. Start the copying with `wit_bindgen::spawn_local`.
- **Wasm-only code**: put the bindings behind `#[cfg(target_family = "wasm")]` and keep the protocol in a plain module (`proto.rs` here), so `cargo test` runs on the host.
- **Errors**: return `Err(String)` from a `connect_*` call to fail that connection. From `create`, it fails every connection through the proxy, since `create` runs on first use. A panic traps the plugin; clash-rs fails the connection and restarts the plugin for the next one.
- **Logging**: `oxi_proxy::plugin::host::log(LogLevel::Info, "...")` writes to the clash-rs log; stdout and stderr are not shown.
