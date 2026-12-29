#!/usr/bin/env python3
"""Headless PS4 Remote Play helper: press buttons, wait, save a screenshot.

Usage:
  ps4_headless.py [--host 192.168.1.13] [--wait 1.5] [--out /tmp/ps4.png]
                  [--press BTN ...] [--repeat N] [--stick left:x,y:secs] [--no-shot]
No GUI window is opened; video frames are decoded in-process for the screenshot.
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ps4_mcp import Ps4Client


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=None)
    ap.add_argument("--user", default=None)
    ap.add_argument("--press", action="append", default=[])
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--interval", type=float, default=0.15)
    ap.add_argument("--wait", type=float, default=1.5)
    ap.add_argument("--out", default="/tmp/ps4.png")
    ap.add_argument("--no-shot", action="store_true")
    a = ap.parse_args()

    c = Ps4Client(host=a.host, user=a.user)
    await c.connect()
    try:
        # Give the input channel and video stream a moment to become ready.
        await c.screenshot(12)
        await asyncio.sleep(1.0)
        for _ in range(a.repeat):
            for btn in a.press:
                await c.press(btn, "tap", delay=0.08)
                await asyncio.sleep(a.interval)
        if a.wait:
            await asyncio.sleep(a.wait)
        if not a.no_shot:
            png = await c.screenshot(12)
            Path(a.out).write_bytes(png)
            print(f"screenshot {a.out} {len(png)} bytes")
    finally:
        await c.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
