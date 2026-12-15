import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from telethon import TelegramClient, errors, functions, types

from media_pool import upload_pool


class PoolTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.main = TelegramClient(None, 1, "offline")
        self.main.session.set_dc(2, "127.0.0.1", 443)
        self.dc = types.DcOption(id=2, ip_address="127.0.0.1", port=443, media_only=True)
        self.config = SimpleNamespace(dc_options=[self.dc])

    def part(self, i):
        return functions.upload.SaveFilePartRequest(100, i, b"x")

    async def test_separate_connections_and_cleanup(self):
        class Wire:
            def __init__(wire, *args, **kwargs):
                wire.connect = AsyncMock()
                wire.disconnect = AsyncMock()
                wire.calls = []

            async def send(wire, req):
                wire.calls.append(req)
                bytes(req)
                await asyncio.sleep(0.005)
                return True

        with patch.object(TelegramClient, "__call__", AsyncMock(return_value=self.config)), \
                patch("media_pool.MTProtoSender", Wire):
            async with upload_pool(self.main, 3) as pool:
                wires = [link.sender for link in pool.links]
                self.assertEqual(len(wires), 3)
                self.assertTrue(all(await asyncio.gather(*(pool(self.part(i)) for i in range(6)))))
                for wire in wires:
                    wire.connect.assert_awaited_once()
                    self.assertEqual(len(wire.calls), 2)
                    self.assertIsInstance(wire.calls[0], functions.InvokeWithLayerRequest)
                    self.assertIsInstance(wire.calls[1], functions.upload.SaveFilePartRequest)
            for wire in wires:
                wire.disconnect.assert_awaited_once()

    async def test_no_media_endpoint(self):
        self.dc.media_only = False
        with patch.object(TelegramClient, "__call__", AsyncMock(return_value=self.config)):
            async with upload_pool(self.main, 3) as pool:
                self.assertIs(pool, self.main)

    async def test_drop_and_fallback(self):
        main = AsyncMock(side_effect=[self.config, True, True, True])
        with patch.object(TelegramClient, "__call__", main), \
                patch("media_pool.MTProtoSender") as sender:
            sender.return_value.connect = AsyncMock()
            sender.return_value.disconnect = AsyncMock()
            sender.return_value.send = AsyncMock(side_effect=ConnectionError())
            async with upload_pool(self.main, 2) as pool:
                for i in range(3):
                    self.assertTrue(await pool(self.part(i)))
                self.assertFalse(pool.links)
                self.assertEqual(main.await_count, 4)

    async def test_server_wait_is_not_retried_on_another_link(self):
        main = AsyncMock(return_value=self.config)
        with patch.object(TelegramClient, "__call__", main), \
                patch("media_pool.MTProtoSender") as sender:
            sender.return_value.connect = AsyncMock()
            sender.return_value.disconnect = AsyncMock()
            sender.return_value.send = AsyncMock(side_effect=errors.FloodWaitError(None, capture=3))
            async with upload_pool(self.main, 2) as pool:
                with self.assertRaises(errors.FloodWaitError):
                    await pool(self.part(0))
                self.assertEqual(main.await_count, 1)
