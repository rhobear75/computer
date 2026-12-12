# Third-party notices

RHOBEAR Computer is MIT licensed (see `LICENSE`). It includes or builds on the work below.

## Code ported into this repository

### cua cursor-motion (trycua/cua)

The cursor glide (`rhobear_computer/motion.py`, played back by `Backend.glide` in `screen_win.py`) is a Python port
of cua's cursor-motion library, the motion behind Cua Driver: `ease.ts`, `path.ts`, `geom.ts` and the
`signature_arc` style with `steady` timing from `spec.ts` and `plan.ts`
(`libs/typescript/cursor-motion/src/`, https://github.com/trycua/cua, commit be0d4ec8).
`tests/fixtures/cua_motion_golden.json` holds cases copied unchanged from cua's golden fixture
(`libs/cua-driver/rust/crates/cua-cursor-motion/fixtures/golden.json`).

```
MIT License

Copyright (c) 2025 Cua AI, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Packages this program depends on (unmodified, pinned in `pyproject.toml`)

| Package | Licence | Used for |
|---|---|---|
| [mcp](https://github.com/modelcontextprotocol/python-sdk) (official MCP Python SDK) | MIT | the MCP server, stdio and Streamable HTTP |
| [uvicorn](https://github.com/encode/uvicorn) | BSD-3-Clause | the 127.0.0.1 HTTP server |
| [websocket-client](https://github.com/websocket-client/websocket-client) | Apache-2.0 | the outbound connection to the relay |
| [mss](https://github.com/BoboTiG/python-mss) | MIT | screenshots |
| [Pillow](https://github.com/python-pillow/Pillow) | MIT-CMU | image scaling and encoding, the cursor and icon |
| [PyAutoGUI](https://github.com/asweigart/pyautogui) | BSD-3-Clause | mouse buttons, wheel and named keys |

The Windows release also bundles the Python runtime (PSF License) and these packages' own dependencies. The full
list with every licence text, generated from the build itself, is `THIRD_PARTY_LICENSES.txt` inside the release
folder. PyAutoGUI's optional helper MouseInfo (GPL-3.0) is **not** bundled.
