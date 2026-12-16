import asyncio
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from telethon import types
from transfer import MIB, PART, Progress, upload_parts


class PartsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "2.mp4"

    async def test_order_size_and_limit(self):
        for size, workers in [(1, 1), (10*MIB, 4), (10*MIB+1, 8)]:
            data = bytes(i % 256 for i in range(257)) * (size//257+1)
            self.path.write_bytes(data[:size])
            received = {}
            active = peak = 0

            async def client(req):
                nonlocal active, peak
                active += 1
                peak = max(active, peak)
                await asyncio.sleep(0.03 if req.file_part == 0 else 0.01)
                received[req.file_part] = req.bytes
                active -= 1
                return True

            meter = Progress(size)
            handle = await upload_parts(client, self.path, size, workers, meter)
            self.assertEqual(meter.done, size)
            self.assertLessEqual(peak, workers)
            if workers > 1:
                self.assertGreater(peak, 1)
            self.assertEqual(b"".join(received[i] for i in range(handle.parts)), data[:size])
            self.assertLessEqual(max(map(len, received.values())), PART)
            if size <= 10*MIB:
                self.assertEqual(handle.md5_checksum, hashlib.md5(data[:size]).hexdigest())
            else:
                self.assertIsInstance(handle, types.InputFileBig)

    async def test_retry(self):
        self.path.write_bytes(b"a")
        client = AsyncMock(side_effect=[ConnectionError(), True])
        meter = Progress(1)
        with patch("transfer.asyncio.sleep", new_callable=AsyncMock):
            await upload_parts(client, self.path, 1, 4, meter)
            self.assertEqual(meter.done, 1)
            self.assertEqual(client.await_count, 2)
            self.assertIs(client.call_args_list[0].args[0],client.call_args_list[1].args[0])
            client = AsyncMock(side_effect=TimeoutError())
            with self.assertRaises(TimeoutError):
                await upload_parts(client,self.path,1,4,Progress(1))
            self.assertEqual(client.await_count, 4)

    async def test_short_read(self):
        self.path.write_bytes(b"x")
        with self.assertRaises(ValueError):
            await upload_parts(AsyncMock(),self.path,2,4,Progress(2))
