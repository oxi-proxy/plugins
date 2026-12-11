# oxi-proxy plugins

Outbound proxy protocols for [clash-rs](https://github.com/ibigbug/clash-rs), shipped as WebAssembly components instead of being compiled into the core.

- **Drop-in**: download a `.wasm`, declare it in your config, and use it like a built-in `type`.
- **Sandboxed**: a plugin has no file system and no sockets of its own. It reaches the network only through the host's dialer, so `dialer-proxy`, interface binding and routing marks apply to it as they do to built-in proxies.
- **Any language**: plugins implement the `oxi-proxy:plugin@0.1.0` [WIT world](wit/plugin.wit). This repo uses Rust, but any toolchain that emits async component-model components can be used.

> [!NOTE]
> Plugin support in clash-rs is new ([clash-rs#1742](https://github.com/ibigbug/clash-rs/pull/1742)), and the interface may change before 1.0.

## Plugins

| Plugin | TCP | UDP | Notes |
|---|---|---|---|
| [trojan](#trojan) | ✅ | ✅ | `ws` and `grpc` transports are not supported yet |

Built `.wasm` files are attached to each [release](https://github.com/oxi-proxy/plugins/releases).

## Usage

You need a clash-rs build with the `plugin` feature; `plus` builds include it. Plugins are not available on iOS.

1. Put the `.wasm` file under your config directory, for example in `plugins/`.
2. Declare it under `plugins`. The key is the proxy `type` it provides, and it cannot be the name of a built-in type.
3. Use that type in `proxies` or in a proxy provider.

```yaml
plugins:
  trojan-wasm:
    path: plugins/trojan.wasm   # relative to the config directory

proxies:
  - name: my-trojan
    type: trojan-wasm
    server: example.com
    port: 443
    password: secret
    udp: true

rules:
  - MATCH,my-trojan
```

The whole proxy entry is passed to the plugin as JSON, so each plugin documents its own options. clash-rs itself handles common fields such as `dialer-proxy`.

## trojan

A Trojan client that accepts the same options as the built-in `trojan` type and works with trojan-go and Xray servers. The host does the TLS.

| Option | Default | Notes |
|---|---|---|
| `server`, `port`, `password` | required | |
| `sni` | value of `server` | TLS server name |
| `alpn` | `[h2, http/1.1]` | |
| `skip-cert-verify` | `false` | |
| `udp` | `false` | UDP over the Trojan stream |
| `network` | `tcp` | Any other value is rejected |

### Performance

Measured against a local trojan-go server over loopback, with 2 GiB per run, 3 runs each, and the same clash-rs build:

| | built-in `trojan` | `trojan` plugin |
|---|---|---|
| Download | 720–930 MB/s | 660–720 MB/s |
| Upload | 820–1140 MB/s | 780–940 MB/s |
| clash-rs CPU per 2 GiB | 1.4–2.4 s | 3.9–4.9 s |

The plugin's throughput is somewhat lower, and it uses about twice the CPU of the built-in version. Most of the extra cost is copying data between the host and the plugin.

## Writing a plugin

A plugin exports one resource, `proxy`:

- `create(options)`: parse the JSON proxy entry. Return an error to reject the config.
- `supports-udp()`: whether the proxy carries UDP.
- `connect-stream(dialer, target, tx)`: open a TCP-like connection to `target`. `tx` carries bytes from the app; return the stream that carries bytes back to it.
- `connect-datagram(dialer, tx)`: the same for UDP, using `stream<packet>` in both directions.

The `dialer` provides `connect-tcp`, `connect-tls`, `bind-udp` and `resolve`. When the app closes its side, `tx` ends, and the plugin should then end the stream it returned.

[`trojan`](trojan/src) is a complete example: `lib.rs` connects the protocol to the host, and `proto.rs` holds the wire format, which can be unit-tested natively.

To add a plugin to this repo, create a workspace crate with `crate-type = ["cdylib", "rlib"]` and generate bindings from `../wit` with `wit-bindgen`.

## Building

```sh
cargo test --workspace --lib                  # unit tests, run natively
cargo build --release --target wasm32-wasip2  # → target/wasm32-wasip2/release/*.wasm
```

`rust-toolchain.toml` installs the `wasm32-wasip2` target automatically.

`wit/plugin.wit` is a copy of `clash-lib/src/proxy/plugin/wit/plugin.wit` in clash-rs. Keep the two in sync when the interface changes.

## License

Apache-2.0
