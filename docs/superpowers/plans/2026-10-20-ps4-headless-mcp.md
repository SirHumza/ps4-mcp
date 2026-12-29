# PS4 Headless MCP Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Expose a headless PS4 Remote Play session to MCP clients with status, screenshot, button, and stick tools.

**Architecture:** One Python process owns one `RPDevice`/`Session`/`QueueReceiver` for its lifetime. MCP tools lazily connect, serialize all device access with an `asyncio.Lock`, and return decoded frames as PNG image content. No window, no macOS UI automation.

**Tech Stack:** Python 3.14, `pyremoteplay 0.7.6`, `mcp 2.3.0`, `av 19.0.1`, Pillow, stdlib `unittest`.

**Spec:** User requirements in the 2026-10-20 session: drive PS4 directly over Remote Play, headless, MCP tools for screenshot/press/stick, one-time registration via CLI.

## Global Constraints

- Host defaults to `192.168.1.13`; override with `PS4_HOST`.
- User defaults to the first profile registered to the host; override with `PS4_USER`.
- Registration stays out of MCP: `pyremoteplay <host> --register`.
- Pin `pyee<12`; newer pyee breaks pyremoteplay import.
- Never add a visible stream window or macOS Accessibility/Screen Recording dependency.
- Tools must fail with actionable text, not tracebacks.

## Review Focus

- Console unreachable or in standby: connect returns a clear error, server stays usable.
- No registered profile: connect explains registration instead of crashing.
- No video frame yet: screenshot waits briefly, then reports no frame.
- Invalid button/stick input: rejected before reaching the wire.
- Concurrent tool calls: serialized so session/controller state cannot interleave.

---

### Task 1: PS4 client core

**Files:**
- Create: `ps4_mcp.py`
- Test: `test_ps4_mcp.py`

**Interfaces:**
- Produces: `Ps4Client(host, user=None)`, `status() -> dict`, `connect() -> dict`, `disconnect() -> None`, `screenshot(timeout=5.0) -> bytes`, `press(button, action="tap", delay=0.1) -> dict`, `stick(side, x, y, duration=0.2) -> dict`, `frame_png(frame) -> bytes`.
- Produces: `BUTTONS` tuple of valid pyremoteplay button names.

- [x] **Step 1: Write failing tests** for PNG conversion, button dispatch, stick centers after duration, invalid button, and status with a fake device.
- [x] **Step 2: Run `python -m unittest -v test_ps4_mcp`** and confirm failures.
- [x] **Step 3: Implement `Ps4Client`** with lazy `RPDevice`, `QueueReceiver(max_video_frames=2)`, profile selection, lock, and `frame.to_image()` PNG encoding.
- [x] **Step 4: Run tests** and confirm pass.

### Task 2: MCP surface

**Files:**
- Modify: `ps4_mcp.py`
- Test: `test_ps4_mcp.py`

**Interfaces:**
- Produces: `server` (`MCPServer`) with tools `ps4_status`, `ps4_profiles`, `ps4_connect`, `ps4_disconnect`, `ps4_screenshot`, `ps4_press`, `ps4_stick`.

- [x] **Step 1: Add a failing test** that `server.list_tools()` contains all seven names.
- [x] **Step 2: Implement thin async tools** returning text dictionaries or `Image` content; `main()` runs stdio.
- [x] **Step 3: Run tests** and a stdio import smoke test.

### Task 3: Wiring and use

**Files:**
- Create: `requirements.txt`, `README.md`
- Modify: `~/.config/opencode/opencode.jsonc`

- [x] **Step 1: Document registration and run commands.**
- [x] **Step 2: Add the `ps4` local MCP entry.**
- [ ] **Step 3: On hardware, register, then verify status, screenshot, and a harmless button press.** Blocked until the console is awake and reachable.
