"""Dedicated upload connections for Telethon 1.46.0. Never publish on these sockets."""
import asyncio
import time
from contextlib import asynccontextmanager
from copy import copy

from telethon import errors, functions
from telethon.network import MTProtoSender
from telethon.tl.alltlobjects import LAYER


class MediaLink:
    def __init__(self, client, endpoint):
        self.client = client
        self.endpoint = endpoint
        self.sender = MTProtoSender(
            client._sender.auth_key, loggers=client._log, retries=1,
            connect_timeout=8, auto_reconnect=False, updates_queue=asyncio.Queue())
        self.acknowledged = False
        self.first = True
        self.failed = False
        self.busy = 0
        self.start_lock = asyncio.Lock()

    async def connect(self):
        dc = self.endpoint
        transport = self.client._connection(
            dc.ip_address, dc.port, dc.id, loggers=self.client._log,
            proxy=self.client._proxy, local_addr=self.client._local_addr)
        await self.sender.connect(transport)

    async def __call__(self, request):
        if not isinstance(request, (functions.upload.SaveFilePartRequest,
                                    functions.upload.SaveBigFilePartRequest)):
            raise ValueError("媒体连接仅接受上传分块")
        if self.first:
            async with self.start_lock:
                if self.failed:
                    raise ConnectionError("媒体连接已关闭")
                if self.first:
                    init = copy(self.client._init_request)
                    init.query = request
                    result = await self.sender.send(functions.InvokeWithLayerRequest(LAYER, init))
                    self.first = False
                    self.acknowledged = bool(result)
                    return result
        return await self.sender.send(request)

    async def close(self):
        await self.sender.disconnect()


class UploadPool:
    def __init__(self, client, links, target, report):
        self.client = client
        self.links = links
        self.target = target
        self.report = report
        self.recovering = None
        self.endpoints = []
        self.next_try = 0
        self.failures = 0
        self.closed = False
        self.repair = None
        self.cursor = 0

    def status(self, detail=""):
        confirmed = sum(s.acknowledged for s in self.links)
        mode = f"媒体连接 {len(self.links)}/{self.target} · 已确认传输 {confirmed}"
        if not self.links:
            mode = f"主连接上传 · 媒体连接 0/{self.target}"
        self.report(mode + (" · " + detail if detail else ""))

    def backoff(self, detail):
        self.failures += 1
        self.next_try = time.monotonic() + min(120, 3 * 2**min(self.failures-1, 4))
        self.status(detail + f"，约 {round(self.next_try-time.monotonic())} 秒后重试")

    async def open_links(self):
        if not self.endpoints:
            try:
                config = await asyncio.wait_for(self.client(functions.help.GetConfigRequest()), 15)
            except (OSError, errors.ServerError, errors.TimedOutError, errors.FloodWaitError) as exc:
                self.backoff("获取节点配置失败 " + type(exc).__name__)
                if isinstance(exc, errors.FloodWaitError):
                    self.next_try = max(self.next_try, time.monotonic()+exc.seconds+1)
                return
            media = [dc for dc in config.dc_options if dc.id == self.client.session.dc_id
                     and dc.media_only and not dc.cdn]
            self.endpoints = [dc for dc in media if not dc.tcpo_only and not dc.secret
                              and bool(dc.ipv6)==bool(self.client._use_ipv6)]
            if not self.endpoints:
                self.next_try = time.monotonic() + 600
                self.status("当前数据中心未提供媒体地址" if not media else "媒体地址与当前传输方式不兼容")
                return

        pending = []
        try:
            for i in range(self.target - len(self.links)):
                dc = self.endpoints[self.cursor % len(self.endpoints)]
                self.cursor += 1
                pending.append(MediaLink(self.client, dc))
            outcomes = await asyncio.gather(
                *(asyncio.wait_for(link.connect(), 12) for link in pending),
                return_exceptions=True)
            self.links.extend(link for link, result in zip(pending, outcomes) if result is None)
            errors_seen = sorted({type(result).__name__ for result in outcomes if result is not None})
            if errors_seen:
                self.backoff("建连失败 " + ", ".join(errors_seen))
            else:
                self.status()
        finally:
            await asyncio.gather(*(link.close() for link in pending if link not in self.links),
                                 return_exceptions=True)

    async def repair_during_upload(self):
        while not self.closed and len(self.links)<self.target:
            await asyncio.sleep(max(1,self.next_try-time.monotonic()))
            if self.closed or len(self.links)>=self.target:
                return
            if time.monotonic()>=self.next_try and (not self.recovering or self.recovering.done()):
                self.recovering=asyncio.create_task(self.recover())
                await self.recovering

    async def close(self):
        self.closed = True
        if self.repair:
            self.repair.cancel()
            await asyncio.gather(self.repair,return_exceptions=True)
        if self.recovering:
            self.recovering.cancel()
            await asyncio.gather(self.recovering, return_exceptions=True)
        await asyncio.gather(*(link.close() for link in self.links), return_exceptions=True)

    async def recover(self):
        try:
            await self.open_links()
        except Exception as exc:
            self.backoff("重连失败 " + type(exc).__name__)

    async def __call__(self, request, retry=True):
        if (not self.closed and len(self.links)<self.target
                and time.monotonic() >= self.next_try
                and (not self.recovering or self.recovering.done())):
            self.recovering = asyncio.create_task(self.recover())
        if not self.links:
            if self.recovering and not self.recovering.done():
                await asyncio.wait({self.recovering},timeout=2)
            if not self.links:
                return await self.client(request)
        # Pick before awaiting, allowing several requests per healthy connection.
        link = min(self.links, key=lambda item: item.busy)
        link.busy += 1
        try:
            first = not link.acknowledged
            result = await asyncio.wait_for(link(request), timeout=20 if first else 45)
            if first and link.acknowledged and not link.failed:
                self.status()
            if len(self.links)==self.target and all(x.acknowledged for x in self.links):
                self.failures = 0
            return result
        except (OSError, errors.ServerError, errors.TimedOutError, asyncio.CancelledError,
                errors.ConnectionNotInitedError, errors.FileMigrateError) as exc:
            # A disconnected sender may cancel its Future. Respect caller cancellation.
            if isinstance(exc, asyncio.CancelledError) and asyncio.current_task().cancelling():
                raise
            if not link.failed:
                link.failed = True
                self.links.remove(link)
                if time.monotonic() >= self.next_try:
                    self.backoff("连接中断 " + type(exc).__name__)
                else:
                    self.status("连接中断 " + type(exc).__name__)
                if not self.closed and (not self.repair or self.repair.done()):
                    self.repair=asyncio.create_task(self.repair_during_upload())
                await asyncio.gather(link.close(), return_exceptions=True)
            if retry and self.links and not self.closed:
                return await self(request,False)
            return await self.client(request)
        finally:
            link.busy -= 1


@asynccontextmanager
async def upload_pool(client, count, report=print):
    if count == 1:
        report("主连接上传 · 选择了单连接或并发分块数为 1")
        yield client
        return
    if not 2 <= count <= 4:
        raise ValueError("连接数应为 1–4")
    pool = UploadPool(client, [], count, report)
    try:
        await pool.open_links()
        yield pool
    finally:
        await pool.close()
