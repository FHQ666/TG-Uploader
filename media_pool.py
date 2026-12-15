"""Dedicated upload connections for Telethon 1.46.0. Never publish on these sockets."""
import asyncio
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
                    return result
        return await self.sender.send(request)

    async def close(self):
        await self.sender.disconnect()


class UploadPool:
    def __init__(self, client, links):
        self.client = client
        self.links = links

    async def __call__(self, request):
        if not self.links:
            return await self.client(request)
        # Pick before awaiting, allowing several requests per healthy connection.
        link = min(self.links, key=lambda item: item.busy)
        link.busy += 1
        try:
            return await asyncio.wait_for(link(request), timeout=45)
        except (OSError, errors.ServerError, errors.TimedOutError, asyncio.CancelledError,
                errors.ConnectionNotInitedError, errors.FileMigrateError) as exc:
            # A disconnected sender may cancel its Future. Respect caller cancellation.
            if isinstance(exc, asyncio.CancelledError) and asyncio.current_task().cancelling():
                raise
            if not link.failed:
                link.failed = True
                self.links.remove(link)
                print(f"\n媒体连接不可用 ({type(exc).__name__})，剩余 {len(self.links)} 条，"
                      "失败分块改用主连接")
            return await self.client(request)
        finally:
            link.busy -= 1


@asynccontextmanager
async def upload_pool(client, count):
    if count == 1:
        print("上传模式：原版单连接")
        yield client
        return
    if not 2 <= count <= 4:
        raise ValueError("连接数应为 1–4")
    links = []
    try:
        try:
            config = await asyncio.wait_for(client(functions.help.GetConfigRequest()), 15)
            endpoints = [dc for dc in config.dc_options
                         if dc.id == client.session.dc_id and dc.media_only
                         and not dc.cdn and not dc.tcpo_only and not dc.secret
                         and bool(dc.ipv6) == bool(client._use_ipv6)]
        except (OSError, errors.ServerError, errors.TimedOutError):
            endpoints = []
        if endpoints:
            for i in range(count):
                links.append(MediaLink(client, endpoints[i % len(endpoints)]))
            results = await asyncio.gather(
                *(asyncio.wait_for(link.connect(), 12) for link in links),
                return_exceptions=True)
            ready = [link for link, result in zip(links, results) if result is None]
        else:
            ready = []
        if ready:
            print(f"已建立媒体连接 {len(ready)}/{count}，按空闲顺序分配分块")
            yield UploadPool(client, ready)
        else:
            print("无可用专用媒体连接，回退到单连接并发分块")
            yield client
    finally:
        await asyncio.gather(*(link.close() for link in links), return_exceptions=True)
