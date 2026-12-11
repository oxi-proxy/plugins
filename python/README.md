# Python plugins

Plugins written in Python and built with [componentize-py](https://github.com/bytecodealliance/componentize-py), which bundles your code with a CPython interpreter into one component.

| Plugin | Output |
|---|---|
| [trojan](trojan) | `target/trojan-py.wasm` |

## Build and test

Needs [uv](https://docs.astral.sh/uv/) (or `pip install componentize-py`), version 0.26 or newer.

```sh
cd python/trojan
python3 -m unittest                     # wire-format tests, run natively
uvx componentize-py -d ../../wit -w plugin componentize app -o ../target/trojan-py.wasm
```

`app` is the module that registers the plugin; componentize-py also packs the modules it imports (`proto.py` here).

## Writing a plugin

To see the generated API for your editor, run `uvx componentize-py -d ../../wit -w plugin bindings bindings` and open `bindings/wit/`.

The core of [`trojan/app.py`](trojan/app.py):

```python
class Trojan(outbound.Proxy):
    @classmethod
    def create(cls, options: str) -> "Trojan":
        o = json.loads(options)          # the proxy entry from the config
        ...                              # raise Err("...") to reject it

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

Things to know:

- **Streams**: `wit.byte_stream()` returns a `(writer, reader)` pair for `stream<u8>`, and `wit.oxi_proxy_plugin_v0_1_types_packet_stream()` one for `stream<packet>`. Close each end with `with`, so the other side sees the end of the stream.
- **Background work**: a connection keeps running after `connect_stream` returns. Start the copying with `componentize_py_async_support.spawn(...)`, as `send_bytes` does.
- **Errors**: raise `componentize_py_types.Err("message")` from a `connect_*` call to fail that connection; clash-rs logs the message. Raised from `create`, it fails every connection through the proxy, since `create` runs on first use.
- **Other exceptions** trap the plugin. clash-rs logs `plugin instance failed` with a wasm backtrace, not the Python traceback, fails the connection and restarts the plugin for the next one. Catch and log anything you want to see.
- **Logging**: `host.log(LogLevel.INFO, "...")` (from `wit.imports.oxi_proxy.plugin_v0_1`) writes to the clash-rs log; `print` output is not shown.
- **Imports**: the standard library works, but `open`, `os.listdir` and `socket` fail: there are no files or sockets. Pure-Python packages can be copied next to `app.py`; componentize-py bundles them.

## Cost

The interpreter makes the component about 23 MB, and clash-rs used 86–245 MiB of memory with the Trojan plugin, against 30–40 MiB with the Rust one. Per CPU core, the Python Trojan plugin carried 22% less download and 39% less upload than built-in `trojan`; see [Performance](../README.md#performance). Data that passes through your Python code is what costs: a protocol that encrypts every byte in Python would be far slower.
