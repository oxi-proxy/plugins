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
| [python/trojan](python/trojan) | Python | `trojan-py.wasm` | ✅ | ✅ | Example; 23 MB file, ~245 MiB memory |
| [rust/trojan](rust/trojan) | Rust | `trojan.wasm` | ✅ | ✅ | 230 KB file; for everyday use |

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

A plugin exports one resource, `proxy`, and gets a `dialer` from clash-rs for each connection. Here is the core of [`python/trojan/app.py`](python/trojan/app.py):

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

For Trojan, the Python plugin uses about the same CPU as the Rust one (see [Performance](#performance)), because Trojan only adds a header and bulk data is copied in 64 KiB chunks. The cost is size and memory: the component carries a CPython interpreter, so the file is about 23 MB and clash-rs uses about 245 MiB instead of 40 MiB. Protocols that encrypt or transform every byte will also be much slower in Python. Use Python to prototype or for light protocols, and a compiled language for plugins many people will run.

| Language | Toolchain | Build |
|---|---|---|
| Python | [componentize-py](https://github.com/bytecodealliance/componentize-py) 0.26+ | `cd python/trojan && uvx componentize-py -d ../../wit -w plugin componentize app -o ../target/trojan-py.wasm` |
| Rust | [wit-bindgen](https://github.com/bytecodealliance/wit-bindgen) 0.64+, `async-spawn` feature | `cd rust && cargo build --release --target wasm32-wasip2` |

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

`bench/bench.py` runs the same workload through built-in `trojan` and both plugins: a trojan-go server in Docker, one clash-rs per variant, 1 GiB transfers over SOCKS5 on loopback, median of 3 runs.

```sh
python3 bench/bench.py --clash /path/to/clash-rs   # built with the plugin feature
```

Results on one Linux x86_64 machine (clash-rs release build):

| | CPU per GiB, download | CPU per GiB, upload | clash-rs memory |
|---|---|---|---|
| built-in `trojan` | 1.1 s | 1.0 s | 20 MiB |
| Rust plugin | 2.3 s | 2.5 s | 40 MiB |
| Python plugin | 2.5 s | 2.7 s | 245 MiB |

What this means:

- **Speed is not the limit.** Every variant moved 370–620 MB/s, which is what the benchmark's own client could drive; real links are far slower. An earlier run with `curl` as the client reached 660–930 MB/s for all three.
- **A plugin costs about twice the CPU of built-in code.** Most of that is copying data between clash-rs and the plugin, so it is nearly the same for Rust and Python. On a router or phone, that is the number to watch.
- **Python costs memory, not speed, for Trojan.** The CPython interpreter adds about 200 MiB. Trojan only frames a header; a protocol that encrypts every byte inside the plugin would also be much slower in Python.

## Development

Each language has its own folder; `wit/` and `bench/` are shared.

```
wit/plugin.wit           the interface, copied from clash-rs
python/trojan/           Python plugin (app.py, proto.py, test_proto.py)
rust/                    Cargo workspace; rust/trojan is the Rust plugin
bench/bench.py           benchmark against built-in trojan
```

```sh
(cd rust && cargo test --workspace --lib)                  # Rust unit tests, native
(cd rust && cargo build --release --target wasm32-wasip2)  # → rust/target/wasm32-wasip2/release/*.wasm
(cd python/trojan && python3 -m unittest)                  # Python unit tests, native
python3 bench/bench.py --clash /path/to/clash-rs           # needs Docker and openssl
```

`rust/rust-toolchain.toml` installs the `wasm32-wasip2` target automatically.

`wit/plugin.wit` is a copy of `clash-lib/src/proxy/plugin/wit/plugin.wit` in clash-rs. Keep the two in sync when the interface changes.

## License

Apache-2.0
