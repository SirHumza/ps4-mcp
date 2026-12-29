# ps4-mcp

Headless PS4 Remote Play **MCP (Model Context Protocol)** server for **macOS, Linux, and Windows**. Runs without a window or OS UI automation.

## Features

- **Tools** (with MCP `ToolAnnotations`):
  - `ps4_status` — Check reachability and Remote Play host status (`readOnlyHint`, `idempotentHint`)
  - `ps4_profiles` — List saved PSN profiles and profiles registered with the PS4 (`readOnlyHint`, `idempotentHint`)
  - `ps4_connect` — Start a headless Remote Play session (`idempotentHint`)
  - `ps4_disconnect` — Stop the current Remote Play session (`idempotentHint`)
  - `ps4_screenshot` — Capture the latest video frame as a PNG image (`readOnlyHint`)
  - `ps4_press` — Press, release, or tap a controller button
  - `ps4_stick` — Move an analog stick briefly, then return it to center
- **Resources**:
  - `ps4://status` — Live JSON host/session status
  - `ps4://profiles` — Saved and registered PSN profiles
- **Prompts**:
  - `ps4_navigate` — Step-by-step workflow for inspecting and navigating the PS4
- **Transports**: `stdio` (default), `streamable-http`, and `sse`

Valid buttons: `UP`, `DOWN`, `LEFT`, `RIGHT`, `L1`, `R1`, `L2`, `R2`, `CROSS`, `CIRCLE`, `SQUARE`, `TRIANGLE`, `OPTIONS`, `SHARE`, `PS`, `L3`, `R3`, `TOUCHPAD`.

## Installation

### Install with an AI Agent

Paste this into Claude or any coding agent:

```text
Yo install this mcp and config it properly: https://github.com/SirHumza/ps4-mcp

1. Clone https://github.com/SirHumza/ps4-mcp into a local folder (e.g. `~/ps4-mcp` on macOS/Linux or `%USERPROFILE%\ps4-mcp` on Windows), create a Python venv, and install with `pip install -e .` (`.venv/bin/pip` on macOS/Linux, `.venv\Scripts\pip.exe` on Windows; `pyee<12` is required and pinned in `pyproject.toml`).
2. Register the MCP server in my active MCP client config (Claude Desktop / Claude Code / opencode / Cursor / etc.) using stdio transport:
   - command: `<path-to-repo>/.venv/bin/python` (macOS/Linux) or `<path-to-repo>\.venv\Scripts\python.exe` (Windows)
   - args: `["<path-to-repo>/ps4_mcp.py"]`
   - env (optional): `PS4_HOST` (defaults to `192.168.1.13`) and `PS4_USER` (defaults to first registered profile).
3. Verify the installation by running `python -m unittest -v test_ps4_mcp` in the venv and checking that `ps4_mcp.py --help` works.
4. Remind me if I haven't paired my PS4 yet to run `pyremoteplay <PS4_IP> --register` from the venv once.
```

### Manual Installation

```sh
# macOS / Linux
python3 -m venv .venv
.venv/bin/pip install -e .

# Windows (PowerShell)
py -m venv .venv
.venv\Scripts\pip.exe install -e .
```

> **Note:** `pyee<12` is required (pinned in `pyproject.toml` and `requirements.txt`); newer releases break `pyremoteplay` imports.

## One-Time PS4 Registration

Power on the PS4, connect it to the same network, and enable Remote Play.

1. On the PS4, open **Settings > Remote Play Connection Settings > Add Device**.
2. Run:
   ```sh
   .venv/bin/pyremoteplay 192.168.1.13 --register
   ```
3. Open the printed PSN login URL, sign in, and paste the final redirect URL.
4. Enter the 8-digit PIN shown by the PS4.

Registration is saved in `~/.pyremoteplay/.profile.json`.

## Usage

### Run the server

```sh
# stdio (default, for MCP clients)
.venv/bin/python ps4_mcp.py

# Streamable HTTP or SSE
.venv/bin/python ps4_mcp.py --transport streamable-http
.venv/bin/python ps4_mcp.py --transport sse
```

### MCP Client Configuration

```jsonc
{
  "mcp": {
    "ps4": {
      "type": "local",
      "command": [
        "/Users/mac/Desktop/projects/ps4-mcp/.venv/bin/python",
        "/Users/mac/Desktop/projects/ps4-mcp/ps4_mcp.py"
      ]
    }
  }
}
```

### Environment Variables

- `PS4_HOST` — PS4 IP address (defaults to `192.168.1.13`)
- `PS4_USER` — PSN username (defaults to the first profile registered with the host)

## Typical Flow

1. `ps4_status` — verify the console is reachable
2. `ps4_connect` — start the Remote Play session
3. `ps4_screenshot` — inspect the current screen (the first frame may take a few seconds)
4. `ps4_press` / `ps4_stick` — navigate
5. `ps4_screenshot` — verify the result
6. `ps4_disconnect` — close the session when done

## Development

```sh
ruff check .
.venv/bin/python -m unittest -v test_ps4_mcp
```
