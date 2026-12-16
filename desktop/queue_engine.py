"""Queue worker. All Telegram and database operations use one event loop."""
import asyncio
import json
import msvcrt
import sqlite3
import time
from contextlib import AsyncExitStack
from pathlib import Path

from telethon import TelegramClient, errors, types
from media_pool import upload_pool
from naming import policy,remote_name,validate_names,SUFFIX, caption_for, attributes_for, history_row
from transfer import Progress, upload_parts
from upload import PRIVATE, identity, mark


def profile_dir():
    pointer = PRIVATE / "profile.txt"
    return Path(pointer.read_text(encoding="utf8").strip()) if pointer.exists() else PRIVATE


def signature(name, size,opts=None):
    stem = Path(name).stem.casefold()
    if opts and opts["enabled"]:
        stem=stem.removesuffix(" "+opts["suffix"].casefold())
    stem=stem.removesuffix(SUFFIX.casefold())
    return stem, size


def items(job):
    for name, size, stamp in job["files"]:
        p = Path(job["folder"]) / name
        yield p, size, stamp, caption_for(p, job["prefix"], job["append"],policy(job))


class Meter(Progress):
    def __init__(self, total, report):
        super().__init__(total)
        self.report = report
        self.last_report = 0

    def update(self, current, size, count):
        self.done += count
        now = time.monotonic()
        if now - self.last_report < .35 and current != size:
            return
        self.last_report = now
        self.samples.append((now, self.done))
        while len(self.samples) > 2 and self.samples[1][0] < now - 10:
            self.samples.popleft()
        start, prev = self.samples[0]
        rate = (self.done - prev) / max(.01, now - start)
        self.report(self.done, self.total, rate, self.read_bytes/max(.001,self.read_seconds))


class Engine:
    def __init__(self, post, ask):
        self.post, self.ask = post, ask
        self.stack = AsyncExitStack()
        self.channels = {}
        self.running = {}
        self.claims = set()
        self.pause = set()
        self.publishing = set()
        self.stopping = set()
        self.cooldown = 0
        self.limit = 2
        self.slots = set()
        self.client = None
        self.connecting = None

    async def connect(self, workers, links):
        if self.client or self.connecting:
            return
        self.connecting = asyncio.current_task()
        try:
            base = profile_dir()
            if not base.is_dir():
                raise ValueError("找不到本机登录配置目录")
            lock = self.stack.enter_context((base/"lock").open("a+b"))
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise ValueError("旧版正在使用此账号，请先等该批次结束。仍可离线编辑队列。") from None
            config = base/"api.json"
            if config.exists():
                aid, secret = json.loads(config.read_text(encoding="utf8"))
            else:
                aid = int(await self.ask("input","API ID"))
                secret = await self.ask("secret","API Hash")
                if len(secret)!=32 or not all(x in "abcdefABCDEF0123456789" for x in secret):
                    raise ValueError("API Hash 格式错误")
            client = TelegramClient(str(base/"account"), aid, secret, raise_last_call_error=True)
            self.stack.push_async_callback(client.disconnect)
            await client.start(phone=lambda: self.ask("input","手机号（含国际区号）"),
                               code_callback=lambda: self.ask("secret","Telegram 登录验证码"),
                               password=lambda: self.ask("secret","两步验证密码"))
            if not config.exists():
                config.write_text(json.dumps([aid,secret]),encoding="utf8")
            async for d in client.iter_dialogs():
                e = d.entity
                if isinstance(e,types.Channel) and e.broadcast and e.creator and not e.username:
                    self.channels[str(d.id)] = d
            self.db = sqlite3.connect(base/"history.db")
            self.stack.callback(self.db.close)
            self.db.execute("CREATE TABLE IF NOT EXISTS uploads(k TEXT PRIMARY KEY,status TEXT NOT NULL)")
            self.defaults = json.loads((base/"defaults.json").read_text(encoding="utf8")) if (base/"defaults.json").exists() else {}
            self.workers = workers
            self.uploader = await self.stack.enter_async_context(upload_pool(client,min(workers,links),lambda detail:self.post("network",detail)))
            self.client = client
            self.post("online", {key:d.name for key,d in self.channels.items()})
        except (Exception, asyncio.CancelledError) as exc:
            await self.stack.aclose()
            self.channels.clear()
            self.post("offline", str(exc) if isinstance(exc,ValueError) else type(exc).__name__)
        finally:
            self.connecting = None

    async def shutdown(self):
        if self.connecting:
            self.connecting.cancel()
            await asyncio.gather(self.connecting,return_exceptions=True)
        for uid in list(self.running):
            self.control(uid,"cancel")
        await asyncio.gather(*list(self.running.values()), return_exceptions=True)
        await self.stack.aclose()

    def control(self, uid, action):
        if uid not in self.running:
            return
        if action=="cancel":
            self.stopping.add(uid)
            if uid not in self.publishing:
                self.running[uid].cancel()
        elif action=="pause":
            self.pause.add(uid)
            self.slots.discard(uid)
            self.post("status",uid,"暂停中" if uid in self.publishing else "已暂停")
        else:
            self.pause.discard(uid)
            self.post("status",uid,"排队中")

    def submit(self, uid, job):
        if uid not in self.running:
            task = asyncio.create_task(self.run(uid,job))
            self.running[uid] = task
            task.add_done_callback(lambda t:self.finish(uid,t))

    def finish(self, uid, task):
        self.running.pop(uid,None)
        for group in (self.slots,self.pause,self.publishing,self.stopping):
            group.discard(uid)
        if task.cancelled():
            self.post("end",uid,"已取消","已停止，已发送的消息保留")
        elif task.exception():
            exc = task.exception()
            reason = str(exc) if isinstance(exc,(ValueError,OSError)) else type(exc).__name__
            self.post("end",uid,"失败",reason)
        else:
            self.post("end",uid,"已完成",task.result())

    async def gate(self, uid):
        while True:
            if uid in self.stopping:
                raise asyncio.CancelledError
            if uid not in self.pause and (uid in self.slots or len(self.slots)<self.limit):
                if uid not in self.slots:
                    self.slots.add(uid)
                    self.post("status",uid,"上传中")
                if time.monotonic() >= self.cooldown:
                    return
            await asyncio.sleep(.2)

    async def channel_matches(self, uid, entity, wanted,opts=None):
        # Retain only matching signatures for this run, never cache channel history.
        hits = set()
        self.post("note",uid,"正在核对目标频道的历史消息…")
        try:
            count = 0
            async for msg in self.client.iter_messages(entity, limit=None):
                await self.gate(uid)
                count += 1
                if count % 100 == 0:
                    self.post("note",uid,f"已查 {count} 条消息，匹配 {len(hits)} 项")
                doc = msg.document
                if not doc:
                    continue
                for attr in doc.attributes:
                    if isinstance(attr,types.DocumentAttributeFilename) and attr.file_name.lower().endswith(".mp4"):
                        sig = signature(attr.file_name,doc.size,opts)
                        if sig in wanted:
                            hits.add(sig)
                if hits == wanted:
                    break
        except Exception as exc:
            raise ValueError(f"频道查重未完成（{type(exc).__name__}），已停止。可重试或关闭频道查重。") from exc
        return hits

    async def run(self, uid, job):
        await self.gate(uid)
        d = self.channels[job["channel"]]
        if d.name != job["name"]:
            raise ValueError("频道名称已变化，请重新确认")
        todo, reserved = [], set()
        opts=policy(job)
        validate_names(job['files'],opts)
        candidates = []
        dedup = job.get("dedup",True)
        try:
            for p,size,stamp,caption in items(job):
                key = json.dumps([d.id,str(p.absolute()).casefold(),size,stamp,caption])
                if key in self.claims:
                    raise ValueError("相同文件和说明正在发往同一频道，请勿重复排队")
                row = history_row(self.db,key,p,job["prefix"],job["append"])
                if row and row[0]!="pending":
                    continue
                sig = signature(remote_name(p,opts),size,opts)
                if dedup:
                    claim = (d.id,sig)
                    if claim in self.claims:
                        raise ValueError("同频道有正在处理的同名同大小文件，请稍后重试")
                    self.claims.add(claim)
                    reserved.add(claim)
                self.claims.add(key)
                reserved.add(key)
                candidates.append((p,size,caption,key,row,sig))
            local_count = len(job["files"])-len(candidates)
            hits = set()
            if candidates and dedup:
                hits = await self.channel_matches(uid,d.entity,{c[-1] for c in candidates},opts)
            for p,size,caption,key,row,sig in candidates:
                if sig in hits:
                    continue
                first = (self.defaults.get("FIRST")==p.name and self.defaults.get("channel")==d.name
                         and Path(self.defaults.get("DEFAULT",""))==p.parent)
                if row or first:
                    if await self.ask("check",f"请核对「{d.name}」中的 {p.name}\n已发送选“是”跳过，未发送选“否”重发。"):
                        mark(self.db,key,"verified")
                        continue
                todo.append((p,size,caption,key))
            skipped = len(job["files"])-len(todo)
            self.post("note",uid,f"本地跳过 {local_count}，频道匹配 {len(hits)}，待传 {len(todo)}")
            meter = Meter(sum(t[1] for t in todo),lambda *v:self.post("progress",uid,*v))
            for idx,(p,size,caption,key) in enumerate(todo,1):
                await self.gate(uid)
                self.post("file",uid,idx,len(todo),p.name)
                if await asyncio.to_thread(identity,d.id,p,caption)!=key:
                    raise ValueError("文件发生变化，请重新预览")
                attrs,mime = await asyncio.to_thread(attributes_for,p,opts)
                handle = await upload_parts(self.uploader,p,size,self.workers,meter,lambda:self.gate(uid),naming=opts)
                if await asyncio.to_thread(identity,d.id,p,caption)!=key:
                    raise ValueError("上传期间文件变化，未发布")
                while True:
                    await self.gate(uid)
                    self.publishing.add(uid)
                    try:
                        mark(self.db,key,"pending")
                        msg = await self.client.send_file(d.entity,handle,caption=caption,
                            parse_mode=None,attributes=attrs,mime_type=mime,supports_streaming=True)
                        if not msg or msg.chat_id!=d.id or not msg.document or msg.document.size!=size:
                            raise ValueError("发布结果待核对")
                        mark(self.db,key,msg.id)
                        break
                    except errors.FloodWaitError as ex:
                        self.cooldown=max(self.cooldown,time.monotonic()+ex.seconds+1)
                        self.post("note",uid,f"Telegram 要求等待 {ex.seconds+1} 秒")
                    finally:
                        self.publishing.discard(uid)
                        if uid in self.pause:
                            self.post("status",uid,"已暂停")
                if uid in self.stopping:
                    raise asyncio.CancelledError
                if idx<len(todo):
                    await asyncio.sleep(.5)
            return f"已发送 {len(todo)} 个，跳过 {skipped} 个（本地 {local_count}，频道 {len(hits)}）"
        finally:
            self.claims.difference_update(reserved)
