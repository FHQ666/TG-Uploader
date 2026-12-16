"""Bounded concurrent part uploads over one or more upload connections."""
import asyncio
import hashlib
from naming import remote_name
import time
from collections import deque

from telethon import errors, functions, helpers, types

PART = 512 * 1024
MIB = 1024 * 1024


class Progress:
    def __init__(self, total):
        self.total = total
        self.done = 0
        self.started = self.last = time.monotonic()

        self.samples = deque([(self.started, 0)])
        self.read_seconds = self.read_bytes = 0

    def update(self, current, size, count):
        self.done += count
        now = time.monotonic()
        elapsed = max(now - self.last, 0.001)
        if elapsed < 0.5 and current != size:
            return
        self.samples.append((now, self.done))
        while len(self.samples) > 2 and self.samples[1][0] <= now - 10:
            self.samples.popleft()
        start, previous = self.samples[0]
        speed = (self.done - previous) / max(0.001, now - start)
        read_speed = self.read_bytes / max(self.read_seconds, 0.000001)
        eta = int((self.total - self.done) * (now - self.started) / self.done)
        print(f"\r本文件 {current/size:6.1%}  上传 {speed/MIB:.2f} MiB/s  读取 {read_speed/MIB:.1f} MiB/s  "
              f"总计 {self.done/MIB:.1f}/{self.total/MIB:.1f} MiB  "
              f"预计剩余 {eta//3600:02}:{eta//60%60:02}:{eta%60:02}    ",
              end="", flush=True)
        self.last = now


async def upload_parts(client, path, size, concurrency, progress, checkpoint=None, naming=None):
    if not 1 <= concurrency <= 8 or size <= 0:
        raise ValueError("并发数应为 1–8，文件不能为空")
    file_id = helpers.generate_random_long()
    parts = (size + PART - 1) // PART
    big = size > 10 * MIB
    digest = None if big else hashlib.md5(usedforsecurity=False)
    confirmed = 0
    pause_until = 0.0

    from rates import up
    async def send(index, data):
        nonlocal confirmed, pause_until
        await up.wait(len(data))
        if big:
            req = functions.upload.SaveBigFilePartRequest(file_id, index, parts, data)
        else:
            req = functions.upload.SaveFilePartRequest(file_id, index, data)
        failures = 0
        while True:
            if checkpoint:
                await checkpoint()
            while pause_until > time.monotonic():
                await asyncio.sleep(pause_until - time.monotonic())
            try:
                if not await asyncio.wait_for(client(req), timeout=120):
                    raise ConnectionError("分块未确认")
                break
            except errors.FloodWaitError as ex:
                pause_until = max(pause_until, time.monotonic() + ex.seconds + 1)
                print("\nTelegram 要求暂停，秒数", ex.seconds + 1)
            except (OSError, errors.ServerError, errors.TimedOutError):
                if failures >= 3:
                    raise
                failures += 1
                print(f"\n分块 {index+1}/{parts} 重试 {failures}/3")
                await asyncio.sleep(2 ** (failures - 1))
        confirmed += len(data)
        progress.update(confirmed, size, len(data))

    # Read in file order for MD5, but allow acknowledgments in any order.
    pending = set()
    block = b""
    try:
        with path.open("rb") as stream:
            for index in range(parts):
                if len(pending) >= concurrency:
                    done, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                        pending.remove(task)
                length = min(PART, size - index * PART)
                # Read sequentially in 2 MiB runs to amortize SMB latency.
                offset = (index % 4) * PART
                if offset == 0:
                    started = time.monotonic()
                    block = await asyncio.to_thread(stream.read, min(4 * PART, size - index * PART))
                    progress.read_seconds += time.monotonic() - started
                    progress.read_bytes += len(block)
                data = block[offset:offset+length]
                if len(data) != length:
                    raise ValueError("读取长度异常，请检查源文件")
                if digest is not None:
                    digest.update(data)
                pending.add(asyncio.create_task(send(index, data)))
        await asyncio.gather(*pending)
    finally:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    if big:
        return types.InputFileBig(file_id, parts, remote_name(path,naming))
    return types.InputFile(file_id, parts, remote_name(path,naming), digest.hexdigest())
