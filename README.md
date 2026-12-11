# oxi-proxy plugins

Outbound proxy protocols for [clash-rs](https://github.com/ibigbug/clash-rs), shipped as WebAssembly components instead of being compiled into the core.

- **Write it in any language**: a plugin is a WebAssembly component that implements the `oxi-proxy:plugin@0.1.0` [WIT world](wit/plugin.wit). This repo has the same protocol in [Python](python) and in [Rust](rust); any toolchain that supports component-model async can be used.
- **Drop-in**: download a `.wasm`, declare it in your config, and use it like a built-in `type`.
- **Sandboxed**: a plugin cannot open files or sockets. It reaches the network only through clash-rs, so `dialer-proxy` and routing marks apply to its connections as they do to built-in proxies.

> [!NOTE]
> Plugin support in clash-rs is new ([clash-rs#1742](https://github.com/ibigbug/clash-rs/pull/1742)), and the interface may change before 1.0.

## Plugins

| Plugin | File | TCP | UDP | Notes |
|---|---|---|---|---|
| trojan, [Rust](rust/trojan) | `trojan.wasm` | ✅ | ✅ | For everyday use |
| trojan, [Python](python/trojan) | `trojan-py.wasm` | ✅ | ✅ | Example of a Python plugin |

Both trojan plugins take the [same options](#trojan-options) and don't support the `ws` or `grpc` transports yet. Built files are attached to each [release](https://github.com/oxi-proxy/plugins/releases). See [Performance](#performance) for how they compare with built-in `trojan`.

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

## Performance

`bench/bench.py` measures how much traffic one CPU core of clash-rs can carry through built-in `trojan` and each plugin. It starts a trojan-go server in Docker and one clash-rs per variant, pins clash-rs to one core and everything else to the other cores, and pushes 1 GiB over 8 parallel SOCKS5 connections on loopback, so clash-rs is the bottleneck.

```sh
python3 bench/bench.py --clash /path/to/clash-rs   # built with the plugin feature; needs Docker and openssl
```

Linux x86_64, clash-rs release build, median of 3 runs:

| | Download | Upload | CPU per GiB, down | CPU per GiB, up | clash-rs memory |
|---|---|---|---|---|---|
| built-in `trojan` | 1202 MB/s | 1188 MB/s | 0.84 s | 0.67 s | 21 MiB |
| Rust plugin | 1070 MB/s (−11%) | 965 MB/s (−19%) | 0.99 s | 1.01 s | 30 MiB |
| Python plugin | 939 MB/s (−22%) | 719 MB/s (−39%) | 1.14 s | 1.49 s | 86 MiB |

A second run with 16 connections gave the same picture (within 10%).

- **A Rust plugin carries 10–20% less per core** than built-in code.
- **The Python plugin falls further behind on upload** (−39%), the direction in which its Python code copies every chunk. On download it returns the server's stream to clash-rs unchanged, and it trails the Rust plugin by about 10%.
- **Memory** grows with the plugin: the Python component carries a CPython interpreter. Without pinning, on a 32-core machine, clash-rs used about 40 MiB with the Rust plugin and 245 MiB with the Python one.
- Real links are usually much slower than one core can push, so on a desktop the difference rarely shows; on a router it shows as CPU load.

## Writing a plugin

A plugin is a WebAssembly component built against [`wit/plugin.wit`](wit/plugin.wit). It exports one resource, `proxy`, and gets a `dialer` from clash-rs for each connection:

| | |
|---|---|
| `create(options)` | Parse the JSON proxy entry. Called when the proxy is first used, not at config load; if it returns an error, every connection through the proxy fails with that message. |
| `supports-udp()` | Whether the proxy carries UDP. |
| `connect-stream(dialer, target, tx)` | Open a TCP-like connection to `target`. `tx` carries bytes from the app; return the stream that carries bytes back to it. |
| `connect-datagram(dialer, tx)` | The same for UDP, using `stream<packet>` in both directions. |
| `dialer.connect-tcp` / `connect-tls` / `bind-udp` / `resolve` | Network access, provided by clash-rs. |
| `log(level, message)` | Writes to the clash-rs log, tagged with the plugin name. |

When the app closes its side, `tx` ends; the plugin should then end the stream it returned. Keep the wire format in its own module so it can be unit-tested without building the component.

Pick a language and follow its guide; each has the Trojan plugin as a worked example:

| Language | Guide | Toolchain | Plugin file | Memory in clash-rs |
|---|---|---|---|---|
| Python | [python/](python) | componentize-py 0.26+ | ~23 MB | 86–245 MiB |
| Rust | [rust/](rust) | wit-bindgen 0.64+ | ~230 KB | 30–40 MiB |

Python is the quickest way to write and try a protocol. Its plugins carry a CPython interpreter and pass data through slower Python code (see [Performance](#performance)), so use a compiled language for plugins many people will run. Other languages work as long as their toolchain supports component-model async (`async` functions and `stream<T>`).

## trojan options

The option names match the built-in `trojan` type. Tested against trojan-go.

| Option | Default | Notes |
|---|---|---|
| `server`, `port`, `password` | required | |
| `sni` | value of `server` | TLS server name |
| `alpn` | `[h2, http/1.1]` | |
| `skip-cert-verify` | `false` | |
| `udp` | `false` | UDP over the Trojan stream |
| `network` | `tcp` | Any other value is rejected |

## Repository layout

```
wit/plugin.wit    the interface; a copy of clash-lib/src/proxy/plugin/wit/plugin.wit in clash-rs
python/           Python plugins and how to build them
rust/             Rust plugins (a Cargo workspace) and how to build them
bench/bench.py    benchmark against built-in trojan; needs Docker and openssl
```

Keep `wit/plugin.wit` in sync with clash-rs when the interface changes.

## License

Apache-2.0
