"""Headless PS4 Remote Play MCP server."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import socket as _socket
import time

import pyremoteplay.device as _rp_device
import pyremoteplay.session as _rp_session
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pyremoteplay.controller import Controller
from pyremoteplay.device import RPDevice
from pyremoteplay.receiver import QueueReceiver

_ORIG_ASYNC_GET_STATUS = _rp_device.async_get_status
_SYNTH_STATUS_HOSTS = {}


def _saved_host_ids() -> list[tuple[str, str]]:
    """Return (host_id, host_type) pairs from saved pyremoteplay registrations."""
    out = []
    try:
        profiles = RPDevice.get_profiles()
        for user in profiles.users:
            for host in user.hosts:
                out.append((host.name, host.type))
    except Exception:
        pass
    return out


def _tcp_reachable(host: str, port: int = 9295, timeout: float = 2.0) -> bool:
    try:
        with _socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


async def _async_get_status_with_fallback(host: str, *args, **kwargs) -> dict:
    """DDP status lookup with a TCP fallback.

    PS4 DDP is UDP-only and some paths (notably Tailscale / routed links) do not
    carry its broadcast replies. Remote Play itself uses TCP 9295, so when the
    console answers there and a registration is saved, synthesize the minimal
    status Remote Play needs to connect.
    """
    status = await _ORIG_ASYNC_GET_STATUS(host, *args, **kwargs)
    if status:
        return status
    host_type = kwargs.get("host_type", "")
    for host_id, saved_type in _saved_host_ids():
        if host_type and saved_type != host_type:
            continue
        if not _tcp_reachable(host):
            return status
        return {
            "host-id": host_id,
            "host-type": saved_type,
            "host-name": host_id,
            "host-ip": host,
            "status-code": 200,
            "running-app-titleid": "",
        }
    return status


_rp_device.async_get_status = _async_get_status_with_fallback
_rp_session.async_get_status = _async_get_status_with_fallback

DEFAULT_HOST = "192.168.1.13"
BUTTONS = tuple(Controller.buttons())
ACTIONS = ("press", "release", "tap")
STICKS = ("left", "right")


class Ps4Client:
    """Own one Remote Play session and expose synchronous-safe helpers."""

    def __init__(self, host: str | None = None, user: str | None = None):
        self.host = host or os.environ.get("PS4_HOST", DEFAULT_HOST)
        self.user = user or os.environ.get("PS4_USER") or None
        self._device: RPDevice | None = None
        self._receiver: QueueReceiver | None = None
        self._session = None
        self._lock = asyncio.Lock()

    @property
    def device(self) -> RPDevice:
        if self._device is None:
            self._device = RPDevice(self.host)
        return self._device

    def _summary(self) -> dict:
        session = self._session
        return {
            "host": self.host,
            "user": self.user,
            "connected": bool(session and session.is_running),
            "state": session.state.name if session else "DISCONNECTED",
        }

    async def status(self) -> dict:
        async with self._lock:
            device = self.device
            try:
                raw = await device.async_get_status()
            except (OSError, RuntimeError, asyncio.TimeoutError) as error:
                return {"host": self.host, "reachable": False, "error": str(error)}
            if raw and not device.mac_address:
                device._mac_address = raw.get("host-id")
            users = device.get_users() if raw else []
            return {
                "host": self.host,
                "reachable": bool(raw),
                "status": raw,
                "registered_users": users,
                "connected": bool(self._session and self._session.is_running),
                "user": self.user,
            }

    async def profiles(self) -> dict:
        profiles = RPDevice.get_profiles()
        async with self._lock:
            device = self.device
            try:
                raw = await device.async_get_status()
                if raw and not device.mac_address:
                    device._mac_address = raw.get("host-id")
                host_users = device.get_users()
            except (OSError, RuntimeError, asyncio.TimeoutError):
                host_users = []
        return {
            "oauth_users": profiles.usernames,
            "registered_users": host_users,
            "selected_user": self.user,
        }

    async def connect(self) -> dict:
        async with self._lock:
            if self._session and self._session.is_running:
                return self._summary()
            if self._session and self._session.is_stopped:
                self._disconnect_locked()

            device = self.device
            raw = await device.async_get_status()
            if not raw:
                raise RuntimeError(
                    f"PS4 unreachable at {self.host}. Power it on, enable Remote Play, "
                    "and put it on the same network."
                )
            if raw and not device.mac_address:
                device._mac_address = raw.get("host-id")
            users = device.get_users()
            if not users:
                raise RuntimeError(
                    f"No profile is registered with {self.host}. Run: "
                    f".venv/bin/pyremoteplay {self.host} --register"
                )
            user = self.user or users[0]
            if user not in users:
                raise RuntimeError(
                    f"User {user!r} is not registered with {self.host}. "
                    f"Registered users: {', '.join(users)}"
                )

            receiver = QueueReceiver(max_video_frames=2)
            session = device.create_session(
                user,
                loop=asyncio.get_running_loop(),
                receiver=receiver,
                resolution="720p",
                fps="low",
                quality="default",
                codec="h264",
            )
            if session is None:
                receiver.close()
                raise RuntimeError(f"Could not create a session for {user!r}.")
            self.user = user
            self._receiver = receiver
            self._session = session

            try:
                connected = await device.connect()
            except Exception:
                self._disconnect_locked()
                raise
            if not connected:
                error = session.error or "Remote Play connection failed."
                self._disconnect_locked()
                raise RuntimeError(error)
            return self._summary()

    def _disconnect_locked(self) -> None:
        session = self._session
        if session is not None:
            # pyremoteplay keeps the authenticated socket (from the requests
            # response) open even when the session never reached READY or was
            # partially stopped. Close it explicitly so the console does not
            # keep reporting "Remote Play session in use".
            try:
                sock = getattr(session, "_sock", None)
                if sock is not None:
                    sock.close()
            except Exception:
                pass
            try:
                if not session.is_stopped:
                    session.stop()
            except Exception:
                pass
            try:
                protocol = getattr(session, "_protocol", None)
                if protocol is not None and protocol.transport is not None:
                    protocol.transport.close()
            except Exception:
                pass
        if self._device is not None:
            try:
                self._device.disconnect()
            except Exception:
                pass
        if self._receiver is not None:
            try:
                self._receiver.close()
            except Exception:
                pass
        self._receiver = None
        self._session = None
        self._device = None

    async def disconnect(self) -> None:
        async with self._lock:
            self._disconnect_locked()

    async def screenshot(self, timeout: float = 5.0) -> bytes:
        async with self._lock:
            if not (self._session and self._session.is_running):
                raise RuntimeError("PS4 is not connected. Call ps4_connect first.")
            deadline = time.monotonic() + max(0.1, timeout)
            while time.monotonic() < deadline:
                frame = (
                    self._receiver.get_latest_video_frame() if self._receiver else None
                )
                if frame is not None:
                    return frame_png(frame)
                await asyncio.sleep(0.1)
            raise RuntimeError(
                f"No video frame received within {timeout:.1f}s. "
                "Check that the PS4 stream started and the console is not in a menu that blocks Remote Play."
            )

    async def press(self, button: str, action: str = "tap", delay: float = 0.1) -> dict:
        button = button.upper()
        if button not in BUTTONS:
            raise ValueError(
                f"Invalid button {button!r}. Valid buttons: {', '.join(BUTTONS)}"
            )
        action = action.lower()
        if action not in ACTIONS:
            raise ValueError(
                f"Invalid action {action!r}. Use one of: {', '.join(ACTIONS)}"
            )
        async with self._lock:
            await self._ensure_connected()
            await self.device.controller.async_button(
                button, action, delay=max(0.0, delay)
            )
        return {"button": button, "action": action}

    async def stick(
        self,
        side: str = "left",
        x: float = 0.0,
        y: float = 0.0,
        duration: float = 0.2,
    ) -> dict:
        side = side.lower()
        if side not in STICKS:
            raise ValueError(f"Invalid stick {side!r}. Use 'left' or 'right'.")
        if not -1.0 <= x <= 1.0 or not -1.0 <= y <= 1.0:
            raise ValueError("Stick x and y must be between -1.0 and 1.0.")
        duration = min(max(duration, 0.0), 5.0)
        async with self._lock:
            await self._ensure_connected()
            controller = self.device.controller
            controller.stick(side, point=(x, y))
            controller.update_sticks()
            await asyncio.sleep(duration)
            controller.stick(side, point=(0.0, 0.0))
            controller.update_sticks()
        return {"stick": side, "x": x, "y": y, "duration": duration}

    async def _ensure_connected(self) -> None:
        if not (self._session and self._session.is_running):
            raise RuntimeError("PS4 is not connected. Call ps4_connect first.")


def frame_png(frame) -> bytes:
    """Encode a decoded PyAV frame as PNG."""
    output = io.BytesIO()
    frame.to_image().save(output, format="PNG")
    return output.getvalue()


client = Ps4Client()
server = MCPServer("ps4", instructions="Headless PS4 Remote Play control.")


async def _tool(call):
    try:
        return await call
    except (OSError, RuntimeError, ValueError) as error:
        raise ToolError(str(error)) from error


@server.tool(
    description="Check whether the PS4 is reachable and show Remote Play status.",
    annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
)
async def ps4_status() -> dict:
    return await _tool(client.status())


@server.tool(
    description="List saved PSN profiles and profiles registered with this PS4.",
    annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
)
async def ps4_profiles() -> dict:
    return await _tool(client.profiles())


@server.tool(
    description="Connect to the PS4 and start a headless Remote Play session.",
    annotations=ToolAnnotations(readOnlyHint=False, idempotentHint=True),
)
async def ps4_connect() -> dict:
    return await _tool(client.connect())


@server.tool(
    description="Disconnect the current Remote Play session.",
    annotations=ToolAnnotations(readOnlyHint=False, idempotentHint=True),
)
async def ps4_disconnect() -> dict:
    await _tool(client.disconnect())
    return {"connected": False}


@server.tool(
    description="Return the latest PS4 video frame as a PNG image.",
    annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=False),
)
async def ps4_screenshot(timeout: float = 5.0) -> Image:
    return Image(data=await _tool(client.screenshot(timeout)), format="png")


@server.tool(
    description="Press, release, or tap a PS4 button.",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
)
async def ps4_press(button: str, action: str = "tap", delay: float = 0.1) -> dict:
    return await _tool(client.press(button, action, delay))


@server.tool(
    description=(
        "Move a PS4 analog stick for a short duration, then return it to center. "
        "Coordinates range from -1.0 to 1.0."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
)
async def ps4_stick(
    side: str = "left",
    x: float = 0.0,
    y: float = 0.0,
    duration: float = 0.2,
) -> dict:
    return await _tool(client.stick(side, x, y, duration))


@server.resource(
    "ps4://status",
    name="ps4_status_resource",
    description="Current PS4 reachability and Remote Play session status.",
    mime_type="application/json",
)
async def ps4_status_resource() -> str:
    return json.dumps(await _tool(client.status()), indent=2)


@server.resource(
    "ps4://profiles",
    name="ps4_profiles_resource",
    description="Saved PSN profiles and profiles registered with the PS4.",
    mime_type="application/json",
)
async def ps4_profiles_resource() -> str:
    return json.dumps(await _tool(client.profiles()), indent=2)


@server.prompt(
    name="ps4_navigate",
    description="Step-by-step workflow for inspecting and navigating the PS4 over MCP.",
)
def ps4_navigate(goal: str = "inspect the current screen") -> str:
    return (
        f"Goal: {goal}\n"
        "1. Call `ps4_status` to verify the console is reachable.\n"
        "2. Call `ps4_connect` to start a headless Remote Play session.\n"
        "3. Call `ps4_screenshot` to see the current screen.\n"
        "4. Use `ps4_press` or `ps4_stick` to navigate, then `ps4_screenshot` to verify.\n"
        "5. Call `ps4_disconnect` when finished."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Headless PS4 Remote Play MCP server")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http", "sse"),
        default="stdio",
        help="MCP transport to run (default: stdio)",
    )
    args = parser.parse_args()
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
