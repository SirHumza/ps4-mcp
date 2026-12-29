#!/usr/bin/env python3
"""Persistent headless PS4 Remote Play daemon.

Keeps a single Remote Play session open and serves a tiny localhost HTTP API so
every screenshot/button command reuses the existing connection instead of
starting a new Python process and re-pairing on every action.

Endpoints (GET query params, or POST JSON body):
  /health                         local daemon/session state
  /status                         probe PS4 status
  /connect                        force-connect now
  /disconnect[?pause=1]           stop session (pause keeps keeper off)
  /resume                         clear pause and reconnect
  /screenshot?out=/tmp/x.png      save latest frame as PNG
  /input?press=CROSS&press=DOWN&repeat=1&interval=0.15&wait=1.5&out=/tmp/x.png
  /stick?side=left&x=0&y=1&duration=0.3
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import struct
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ps4_mcp import BUTTONS, Ps4Client

BIND = os.environ.get("PS4D_BIND", "127.0.0.1")
PORT = int(os.environ.get("PS4D_PORT", "8899"))
DEFAULT_OUT = "/tmp/ps4.png"

client = Ps4Client()
ops = asyncio.Lock()
state: dict = {
    "started": time.time(),
    "paused": False,
    "last_error": None,
    "last_connect": 0.0,
    "connect_count": 0,
}


def log(*parts) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *parts, flush=True)


def session_running() -> bool:
    return bool(client._session and client._session.is_running)


def summary() -> dict:
    session = client._session
    return {
        "connected": session_running(),
        "state": session.state.name if session else "DISCONNECTED",
        "error": (session.error if session else None) or state["last_error"],
        "paused": state["paused"],
        "connect_count": state["connect_count"],
        "last_connect": state["last_connect"],
        "uptime": round(time.time() - state["started"], 1),
    }


async def ensure_connected() -> None:
    if state["paused"]:
        raise RuntimeError("Daemon is paused; call /resume first.")
    if session_running():
        return
    try:
        result = await client.connect()
    except Exception as error:
        state["last_error"] = str(error) or repr(error)
        log("connect failed:", repr(error))
        raise
    state["last_error"] = None
    state["last_connect"] = time.time()
    state["connect_count"] += 1
    log("connected:", result)


async def keeper() -> None:
    backoff = 2.0
    while True:
        if not state["paused"] and not session_running():
            try:
                async with ops:
                    if not state["paused"] and not session_running():
                        await ensure_connected()
                backoff = 2.0
            except Exception:
                backoff = min(backoff * 1.5, 20.0)
            await asyncio.sleep(backoff if not session_running() else 1.0)
        else:
            await asyncio.sleep(1.0)


def png_info(data: bytes) -> dict:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", data[16:24])
        return {"width": width, "height": height}
    return {}


async def take_screenshot(params: dict) -> dict:
    out = Path(str(params.get("out") or DEFAULT_OUT)).expanduser()
    timeout = float(params.get("timeout") or 12.0)
    png = await client.screenshot(timeout)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_bytes(png)
    tmp.replace(out)
    info = {"ok": True, "out": str(out), "bytes": len(png)}
    info.update(png_info(png))
    return info


async def do_input(params: dict) -> dict:
    presses = params.get("press") or []
    if isinstance(presses, str):
        presses = [presses]
    presses = [str(p).upper() for p in presses]
    for button in presses:
        if button not in BUTTONS:
            raise ValueError(f"Invalid button {button!r}")
    repeat = max(1, int(params.get("repeat") or 1))
    interval = max(0.0, float(params.get("interval") or 0.15))
    wait = max(0.0, float(params.get("wait") or 0.0))
    for _ in range(repeat):
        for button in presses:
            await client.press(button, "tap", delay=0.08)
            await asyncio.sleep(interval)
    if wait:
        await asyncio.sleep(wait)
    result: dict = {"ok": True, "pressed": presses, "repeat": repeat}
    if params.get("out"):
        result["screenshot"] = await take_screenshot(params)
    return result


async def dispatch(path: str, params: dict) -> tuple[int, str, bytes]:
    if path in ("/health", "/"):
        return 200, "application/json", json.dumps(summary()).encode()
    if path == "/status":
        async with ops:
            info = await client.status()
        return 200, "application/json", json.dumps(info).encode()
    if path == "/connect":
        async with ops:
            state["paused"] = False
            await ensure_connected()
        return 200, "application/json", json.dumps(summary()).encode()
    if path == "/disconnect":
        async with ops:
            if str(params.get("pause", "1")) not in ("0", "false", "False"):
                state["paused"] = True
            await client.disconnect()
        return 200, "application/json", json.dumps(summary()).encode()
    if path == "/resume":
        async with ops:
            state["paused"] = False
            await ensure_connected()
        return 200, "application/json", json.dumps(summary()).encode()
    if path in ("/screenshot", "/shot"):
        async with ops:
            await ensure_connected()
            result = await take_screenshot(params)
            result.update(summary())
        return 200, "application/json", json.dumps(result).encode()
    if path in ("/input", "/press"):
        async with ops:
            await ensure_connected()
            result = await do_input(params)
            result.update(summary())
        return 200, "application/json", json.dumps(result).encode()
    if path == "/stick":
        async with ops:
            await ensure_connected()
            result = await client.stick(
                str(params.get("side") or "left"),
                float(params.get("x") or 0),
                float(params.get("y") or 0),
                float(params.get("duration") or 0.2),
            )
        return 200, "application/json", json.dumps(result).encode()
    if path == "/raw":  # latest raw PNG for ad-hoc consumers
        async with ops:
            await ensure_connected()
            png = await client.screenshot(float(params.get("timeout") or 12.0))
        return 200, "image/png", png
    return 404, "application/json", json.dumps({"ok": False, "error": "not found"}).encode()


async def http_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    try:
        request_line = await asyncio.wait_for(reader.readline(), 10)
        if not request_line:
            return
        try:
            _method, target, _ = request_line.decode("latin1").split(" ", 2)
        except ValueError:
            raise ValueError("Bad request line")
        headers: dict[str, str] = {}
        while True:
            line = await asyncio.wait_for(reader.readline(), 10)
            if line in (b"\r\n", b"\n", b""):
                break
            key, _, value = line.decode("latin1").partition(":")
            headers[key.strip().lower()] = value.strip()
        length = int(headers.get("content-length") or 0)
        body = await asyncio.wait_for(reader.readexactly(length), 10) if length else b""
        parts = urlsplit(target)
        params: dict = {}
        for key, values in parse_qs(parts.query, keep_blank_values=True).items():
            params[key] = values if len(values) > 1 else values[0]
        if body:
            try:
                payload = json.loads(body.decode("utf-8"))
                if isinstance(payload, dict):
                    params.update(payload)
            except Exception:
                pass
        try:
            code, ctype, data = await dispatch(parts.path, params)
        except Exception as error:
            code, ctype = 500, "application/json"
            data = json.dumps({"ok": False, "error": str(error), **summary()}).encode()
        reason = {200: "OK", 404: "Not Found", 500: "Internal Server Error"}.get(code, "Error")
        writer.write(
            f"HTTP/1.1 {code} {reason}\r\nContent-Type: {ctype}\r\n"
            f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode()
            + data
        )
        await writer.drain()
    except Exception as error:
        log("http error:", repr(error))
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def main() -> None:
    server = await asyncio.start_server(http_client, BIND, PORT)
    log(f"ps4d listening on http://{BIND}:{PORT}")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    keeper_task = asyncio.create_task(keeper(), name="keeper")
    try:
        await stop.wait()
    finally:
        keeper_task.cancel()
        server.close()
        await server.wait_closed()
        try:
            await asyncio.wait_for(client.disconnect(), 5)
        except Exception as error:
            log("shutdown disconnect error:", repr(error))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
