"""Bounded concurrent part uploads on a single existing Telethon connection."""
import asyncio
import hashlib
import time

from telethon import errors, functions, helpers, types

PART = 512 * 1024
MIB = 1024 * 1024


class Progress:
    def __init__(self, total):
        self.total = total
        self.done = self.last_bytes = 0
        self.started = self.last = time.monotonic()

    def update(self, current, size, count):
        self.done += count
        now = time.monotonic()
        elapsed = max(now - self.last, 0.001)
        if elapsed < 0.5 and current != size:
            return
        speed = (self.done - self.last_bytes) / elapsed
        eta = int((self.total - self.done) * (now - self.started) / self.done)
        print(f"\r本文件 {current/size:6.1%}  {speed/MIB:.2f} MiB/s  "
              f"总计 {self.done/MIB:.1f}/{self.total/MIB:.1f} MiB  "
              f"预计剩余 {eta//3600:02}:{eta//60%60:02}:{eta%60:02}    ",
              end="", flush=True)
        self.last, self.last_bytes = now, self.done


async def upload_parts(client, path, size, concurrency, progress):
    if not 1 <= concurrency <= 8 or size <= 0:
        raise ValueError("并发数应为 1–8，文件不能为空")
    file_id = helpers.generate_random_long()
    parts = (size + PART - 1) // PART
    big = size > 10 * MIB
    digest = None if big else hashlib.md5(usedforsecurity=False)
    confirmed = 0
    pause_until = 0.0

    async def send(index, data):
        nonlocal confirmed, pause_until
        if big:
            req = functions.upload.SaveBigFilePartRequest(file_id, index, parts, data)
        else:
            req = functions.upload.SaveFilePartRequest(file_id, index, data)
        failures = 0
        while True:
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
    try:
        with path.open("rb") as stream:
            for index in range(parts):
                if len(pending) >= concurrency:
                    done, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                        pending.remove(task)
                length = min(PART, size - index * PART)
                data = await asyncio.to_thread(stream.read, length)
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
        return types.InputFileBig(file_id, parts, path.name)
    return types.InputFile(file_id, parts, path.name, digest.hexdigest())
