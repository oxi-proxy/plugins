# oxi-proxy plugins

Outbound protocol plugins for [clash-rs](https://github.com/ibigbug/clash-rs), built as WebAssembly components against the `oxi-proxy:plugin@0.1.0` world (`wit/plugin.wit`, copied from clash-rs).

Plugins reach the network only through the host's dialer, so `dialer-proxy`, interface binding and routing marks apply to them. TLS is done by the host.

## Plugins

| Plugin | Status | Notes |
|---|---|---|
| [`trojan`](trojan) | TCP and UDP | No `ws`/`grpc` transports yet |

## Using a plugin

clash-rs needs the `plugin` feature (included in `plus` builds).

```yaml
plugins:
  trojan-wasm:
    path: plugins/trojan.wasm   # relative to the config directory

proxies:
  - name: my-trojan
    type: trojan-wasm           # the name declared under `plugins`
    server: example.com
    port: 443
    password: secret
    sni: example.com            # default: server
    skip-cert-verify: false     # default: false
    alpn: [h2, http/1.1]        # default: [h2, http/1.1]
    udp: true                   # default: false
```

The whole proxy entry is passed to the plugin as JSON, so options use the same names as the built-in protocol.

## Building

```sh
cargo test --workspace --lib                         # protocol unit tests, native
cargo build --release --target wasm32-wasip2         # target/wasm32-wasip2/release/*.wasm
```

`rust-toolchain.toml` pulls in the `wasm32-wasip2` target.
