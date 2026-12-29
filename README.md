# PS4 Headless MCP

MCP server for a PS4 over Remote Play. It runs without a window and does not use macOS UI automation.

## Tools

| Tool | Purpose |
| --- | --- |
| `ps4_status` | Check reachability and show host status. |
| `ps4_profiles` | List saved PSN profiles and profiles registered with the PS4. |
| `ps4_connect` | Start a headless Remote Play session. |
| `ps4_disconnect` | Stop the session. |
| `ps4_screenshot` | Return the latest video frame as PNG. |
| `ps4_press` | Press, release, or tap a button. |
| `ps4_stick` | Move a stick briefly, then center it. |

Valid buttons: `UP`, `DOWN`, `LEFT`, `RIGHT`, `L1`, `R1`, `L2`, `R2`, `CROSS`, `CIRCLE`, `SQUARE`, `TRIANGLE`, `OPTIONS`, `SHARE`, `PS`, `L3`, `R3`, `TOUCHPAD`.

## Setup

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

`pyee<12` is required. Newer releases break `pyremoteplay` imports.

## Register once

Power on the PS4, connect it to the same network, and enable Remote Play.

1. On the PS4, open **Settings > Remote Play Connection Settings > Add Device**.
2. Run:

```sh
.venv/bin/pyremoteplay 192.168.1.13 --register
```

3. Open the printed PSN login URL, sign in, and paste the final redirect URL.
4. Enter the 8-digit PIN shown by the PS4.

Registration is saved in `~/.pyremoteplay/.profile.json`.

## Run

```sh
.venv/bin/python ps4_mcp.py
# Or over HTTP/SSE:
.venv/bin/python ps4_mcp.py --transport streamable-http
```

## Resources & Prompts

- **Resources**: `ps4://status`, `ps4://profiles`
- **Prompt**: `ps4_navigate` (guided Remote Play inspection/navigation workflow)

The server uses stdio. Add it to `opencode.jsonc`:

```jsonc
"ps4": {
  "type": "local",
  "command": [
    "/Users/mac/Desktop/projects/ps4-mcp/.venv/bin/python",
    "/Users/mac/Desktop/projects/ps4-mcp/ps4_mcp.py"
  ]
}
```

Environment variables:

- `PS4_HOST`: defaults to `192.168.1.13`.
- `PS4_USER`: defaults to the first profile registered with the host.

## Flow

1. `ps4_status` to check the console.
2. `ps4_connect`.
3. `ps4_screenshot` to see the current screen.
4. `ps4_press` or `ps4_stick` to navigate.
5. `ps4_screenshot` again to verify.
6. `ps4_disconnect` when done.

The first frame can take a few seconds after `ps4_connect`.

## Test

```sh
.venv/bin/python -m unittest -v test_ps4_mcp
```
