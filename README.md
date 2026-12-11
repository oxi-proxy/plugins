# oxi-proxy plugins

Outbound proxy protocols for [clash-rs](https://github.com/ibigbug/clash-rs), shipped as WebAssembly components instead of being compiled into the core.

- **Write it in any language**: a plugin is a WebAssembly component that implements the `oxi-proxy:plugin@0.1.0` [WIT world](wit/plugin.wit). This repo has the same protocol in Python and in Rust; any toolchain that supports component-model async can be used.
- **Drop-in**: download a `.wasm`, declare it in your config, and use it like a built-in `type`.
- **Sandboxed**: a plugin has no file system and no sockets of its own. It reaches the network only through clash-rs, so `dialer-proxy`, interface binding and routing marks apply to it as they do to built-in proxies.

> [!NOTE]
> Plugin support in clash-rs is new ([clash-rs#1742](https://github.com/ibigbug/clash-rs/pull/1742)), and the interface may change before 1.0.

## Plugins

| Plugin | Language | File | TCP | UDP | Notes |
|---|---|---|---|---|---|
| [trojan-py](trojan-py) | Python | `trojan-py.wasm` | ✅ | ✅ | Example; about 23 MB and 250 MB of memory |
| [trojan-rs](trojan-rs) | Rust | `trojan.wasm` | ✅ | ✅ | About 230 KB, for everyday use |

Neither supports the `ws` or `grpc` transports yet. Built files are attached to each [release](https://github.com/oxi-proxy/plugins/releases).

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

## Writing a plugin

A plugin exports one resource, `proxy`, and gets a `dialer` from clash-rs for each connection. Here is the core of [`trojan-py/app.py`](trojan-py/app.py):

```python
class Trojan(outbound.Proxy):
    @classmethod
    def create(cls, options: str) -> "Trojan":
        o = json.loads(options)          # the proxy entry from the config
        ...

    def supports_udp(self) -> bool:
        return self.udp

    async def connect_stream(self, dialer, target, tx):
        # `tx` carries bytes from the app. Send the Trojan header, then copy `tx`.
        header = self.request(proto.CONNECT, target.host, target.port)
        to_server, upstream = wit.byte_stream()
        aio.spawn(send_bytes(header, tx, to_server))
        # clash-rs does TLS; its reply stream goes straight back to the app.
        with dialer:
            return await dialer.connect_tls(self.server, self.tls, upstream)


@outbound.guest
class Outbound:
    proxy = Trojan
```

The interface:

| | |
|---|---|
| `create(options)` | Parse the JSON proxy entry. Raise `Err` to reject the config. |
| `supports-udp()` | Whether the proxy carries UDP. |
| `connect-stream(dialer, target, tx)` | Open a TCP-like connection to `target`. `tx` carries bytes from the app; return the stream that carries bytes back to it. |
| `connect-datagram(dialer, tx)` | The same for UDP, using `stream<packet>` in both directions. |
| `dialer.connect-tcp` / `connect-tls` / `bind-udp` / `resolve` | Network access, provided by clash-rs. |

When the app closes its side, `tx` ends; the plugin should then end the stream it returned.

Keep the wire format in its own module so it can be unit-tested without building the component, as `proto.py` and `proto.rs` do here.

### Choosing a language

The Python plugin is about as fast as the Rust one for Trojan, because Trojan only adds a header and the bulk data is copied in 64 KiB chunks. The cost is size and memory: the component carries a CPython interpreter, so it is about 23 MB and the clash-rs process uses roughly 250 MB instead of 50 MB. Protocols that encrypt or transform every byte will also be much slower in Python. Use Python to prototype or for light protocols, and a compiled language for plugins many people will run.

| Language | Toolchain | Build |
|---|---|---|
| Python | [componentize-py](https://github.com/bytecodealliance/componentize-py) 0.26+ | `cd trojan-py && uvx componentize-py -d ../wit -w plugin componentize app -o trojan-py.wasm` |
| Rust | [wit-bindgen](https://github.com/bytecodealliance/wit-bindgen) 0.64+, `async-spawn` feature | `cargo build --release --target wasm32-wasip2` |

Other languages work as long as their toolchain supports component-model async (`async` functions and `stream<T>`).

## trojan options

Both versions accept the same options as the built-in `trojan` type and work with trojan-go and Xray servers.

| Option | Default | Notes |
|---|---|---|
| `server`, `port`, `password` | required | |
| `sni` | value of `server` | TLS server name |
| `alpn` | `[h2, http/1.1]` | |
| `skip-cert-verify` | `false` | |
| `udp` | `false` | UDP over the Trojan stream |
| `network` | `tcp` | Any other value is rejected |

### Performance

Measured against a local trojan-go server over loopback, in the same clash-rs build:

| | built-in `trojan` | `trojan-rs` | `trojan-py` |
|---|---|---|---|
| Download | 720–930 MB/s | 660–720 MB/s | 660–710 MB/s |
| Upload | 820–1140 MB/s | 750–940 MB/s | 730–790 MB/s |
| clash-rs CPU per 2 GiB uploaded | 1.4–1.9 s | 4.2–4.5 s | 4.8–5.3 s |
| clash-rs memory | ~50 MB | ~50 MB | ~250 MB |

Most of a plugin's extra CPU is spent copying data between clash-rs and the plugin, whatever the language.

## Development

```sh
cargo test --workspace --lib                        # Rust unit tests, run natively
python3 -m unittest discover -s trojan-py           # Python unit tests, run natively
cargo build --release --target wasm32-wasip2        # → target/wasm32-wasip2/release/*.wasm
```

`rust-toolchain.toml` installs the `wasm32-wasip2` target automatically.

`wit/plugin.wit` is a copy of `clash-lib/src/proxy/plugin/wit/plugin.wit` in clash-rs. Keep the two in sync when the interface changes.

## License

Apache-2.0
