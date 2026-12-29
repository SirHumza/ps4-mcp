import asyncio
import unittest
from types import SimpleNamespace

import av
from mcp.server.mcpserver.exceptions import UnexpectedToolError

import ps4_mcp


class FakeController:
    def __init__(self):
        self.events = []
        self.sticks = []
        self.updates = 0

    async def async_button(self, button, action, delay=0.1):
        self.events.append((button, action, delay))

    def stick(self, side, point=None):
        self.sticks.append((side, point))

    def update_sticks(self):
        self.updates += 1


class FakeSession:
    def __init__(self, running=False):
        self.is_running = running
        self.is_stopped = not running
        self.state = SimpleNamespace(name="RUNNING" if running else "STOP")
        self.error = None
        self.stopped = False

    def stop(self):
        self.stopped = True
        self.is_running = False
        self.is_stopped = True


class FakeDevice:
    def __init__(self):
        self.controller = FakeController()
        self.session = None
        self.created = None
        self.disconnected = False
        self.mac_address = "aa:bb"

    async def async_get_status(self):
        return {"status-code": 200, "host-name": "PS4", "host-id": "aa:bb"}

    def get_users(self):
        return ["me"]

    def create_session(self, user, **kwargs):
        self.created = (user, kwargs)
        self.session = FakeSession()
        return self.session

    async def connect(self):
        self.session.is_running = True
        self.session.is_stopped = False
        return True

    def disconnect(self):
        self.disconnected = True


class NoUsersDevice(FakeDevice):
    def get_users(self):
        return []


class FakeReceiver:
    def __init__(self, frame=None):
        self.frame = frame
        self.closed = False

    def get_latest_video_frame(self):
        return self.frame

    def close(self):
        self.closed = True


class Ps4ClientTests(unittest.TestCase):
    def test_frame_png(self):
        frame = av.VideoFrame(8, 8, "rgb24")
        data = ps4_mcp.frame_png(frame)
        self.assertTrue(data.startswith(b"\x89PNG"))
        self.assertGreater(len(data), 50)

    def test_status(self):
        client = ps4_mcp.Ps4Client("127.0.0.1")
        client._device = FakeDevice()
        result = asyncio.run(client.status())
        self.assertTrue(result["reachable"])
        self.assertEqual(result["registered_users"], ["me"])
        self.assertEqual(result["status"]["host-name"], "PS4")

    def test_connect_selects_first_user(self):
        client = ps4_mcp.Ps4Client("127.0.0.1")
        device = FakeDevice()
        client._device = device
        result = asyncio.run(client.connect())
        self.assertTrue(result["connected"])
        self.assertEqual(device.created[0], "me")
        self.assertEqual(device.created[1]["resolution"], "720p")

    def test_press_dispatches(self):
        client = ps4_mcp.Ps4Client("127.0.0.1")
        client._device = FakeDevice()
        client._session = FakeSession(running=True)
        asyncio.run(client.press("cross", "tap", 0.01))
        self.assertEqual(client.device.controller.events, [("CROSS", "tap", 0.01)])

    def test_invalid_button(self):
        client = ps4_mcp.Ps4Client("127.0.0.1")
        with self.assertRaises(ValueError):
            asyncio.run(client.press("NOT_A_BUTTON"))

    def test_stick_centers(self):
        client = ps4_mcp.Ps4Client("127.0.0.1")
        client._device = FakeDevice()
        client._session = FakeSession(running=True)
        asyncio.run(client.stick("left", 1.0, -1.0, 0.0))
        self.assertEqual(
            client.device.controller.sticks,
            [("left", (1.0, -1.0)), ("left", (0.0, 0.0))],
        )
        self.assertEqual(client.device.controller.updates, 2)

    def test_stick_rejects_out_of_range(self):
        client = ps4_mcp.Ps4Client("127.0.0.1")
        with self.assertRaises(ValueError):
            asyncio.run(client.stick("left", 2.0, 0.0))

    def test_disconnect_closes_session_and_receiver(self):
        client = ps4_mcp.Ps4Client("127.0.0.1")
        client._device = FakeDevice()
        client._session = FakeSession(running=True)
        client._receiver = FakeReceiver()
        asyncio.run(client.disconnect())
        self.assertTrue(client._session is None)
        self.assertTrue(client._receiver is None)

    def test_screenshot(self):
        client = ps4_mcp.Ps4Client("127.0.0.1")
        client._session = FakeSession(running=True)
        client._receiver = FakeReceiver(av.VideoFrame(8, 8, "rgb24"))
        data = asyncio.run(client.screenshot(0.1))
        self.assertTrue(data.startswith(b"\x89PNG"))

    def test_screenshot_timeout(self):
        client = ps4_mcp.Ps4Client("127.0.0.1")
        client._session = FakeSession(running=True)
        client._receiver = FakeReceiver()
        with self.assertRaises(RuntimeError):
            asyncio.run(client.screenshot(0.1))

    def test_tool_reports_connect_error(self):
        old_device = ps4_mcp.client._device
        old_session = ps4_mcp.client._session
        ps4_mcp.client._device = NoUsersDevice()
        ps4_mcp.client._session = None
        try:
            with self.assertRaises(ps4_mcp.ToolError) as caught:
                asyncio.run(ps4_mcp.server.call_tool("ps4_connect", {}))
            self.assertIn("No profile", str(caught.exception))
            self.assertNotIsInstance(caught.exception, UnexpectedToolError)
        finally:
            ps4_mcp.client._device = old_device
            ps4_mcp.client._session = old_session

    def test_mcp_tools_registered(self):
        tools = asyncio.run(ps4_mcp.server.list_tools())
        names = {tool.name for tool in tools}
        self.assertEqual(
            names,
            {
                "ps4_status",
                "ps4_profiles",
                "ps4_connect",
                "ps4_disconnect",
                "ps4_screenshot",
                "ps4_press",
                "ps4_stick",
            },
        )
        by_name = {tool.name: tool for tool in tools}
        self.assertTrue(by_name["ps4_status"].annotations.read_only_hint)
        self.assertTrue(by_name["ps4_screenshot"].annotations.read_only_hint)

    def test_mcp_resources_and_prompts_registered(self):
        resources = asyncio.run(ps4_mcp.server.list_resources())
        uris = {str(res.uri) for res in resources}
        self.assertEqual(uris, {"ps4://status", "ps4://profiles"})

        prompts = asyncio.run(ps4_mcp.server.list_prompts())
        prompt_names = {p.name for p in prompts}
        self.assertEqual(prompt_names, {"ps4_navigate"})


if __name__ == "__main__":
    unittest.main()
