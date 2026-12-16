"""Channel backups. Each job owns a monotone message cursor and a destination."""
import asyncio
import json
import os
import re
import secrets
import shutil
import time
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel,Field
from telethon import types
from rates import down

ROOT=Path("/downloads")
CHUNK=512*1024
ZONE=timezone(timedelta(hours=8))


def readable(entity):
    return (isinstance(entity,types.Channel) and entity.broadcast and
            not any(getattr(entity,k,False) for k in ("left","noforwards","restricted","min","kicked")) and
            not getattr(getattr(entity,"banned_rights",None),"view_messages",False))


def folder(rel,create=False):
    p=Path(rel or ".")
    if p.anchor or ".." in p.parts or "\\" in rel or "\x00" in rel:
        raise ValueError("请选择下载根目录内的路径")
    dest=ROOT/p
    if not ROOT.is_dir() or dest.resolve()!=dest:
        raise ValueError("请挂载独立的 /downloads 读写目录，不能使用符号链接")
    if create:
        dest.mkdir(parents=True,exist_ok=True)
    if not dest.is_dir():
        raise ValueError("下载目录不存在")
    return dest


def clean(text):
    value=re.sub(r'[\x00-\x1f\\/:*?"<>|\u202a-\u202e]',"_",text).strip(" .")
    return value.encode()[:140].decode(errors="ignore").strip(" .") or "file"


class Plan(BaseModel):
    channel:str
    rel:str=""
    kinds:list[Literal["video","photo","audio","file"]]=Field(min_length=1)
    start:date|None=None
    end:date|None=None
    low:int=Field(default=0,ge=0)
    high:int=Field(default=0,ge=0)
    tag:str=Field(default="",max_length=256)
    template:str=Field(default="{id}_{name}",min_length=1,max_length=90)
    organize:Literal["flat","channel","date","both"]="flat"
    caption:bool=False
    watch:bool=False
    future:bool=False


def details(j,m):
    if (getattr(m,"noforwards",False) or getattr(m,"restricted",False) or
        getattr(m,"restriction_reason",None) or getattr(m,"ttl_period",None) or
        getattr(m.media,"ttl_seconds",None) or not m.file):
        return
    f=m.file
    size=f.size
    kind=(f.mime_type or "").split("/")[0]
    kind={"image":"photo","audio":"audio","video":"video"}.get(kind,"file")
    day=m.date.astimezone(ZONE).date().isoformat()
    if not size or kind not in j["kinds"] or size<j["low"]*1048576 or (j["high"] and size>j["high"]*1048576):
        return
    if (j["start"] and day<j["start"]) or (j["end"] and day>j["end"]):
        return
    if j["tag"].strip().casefold() not in (m.raw_text or "").casefold():
        return
    name=Path(f.name or "media")
    ext=name.suffix or f.ext or ".bin"
    if not re.fullmatch(r"\.[a-zA-Z0-9]{1,12}",ext):
        ext=".bin"
    fields={"id":str(m.id),"name":name.stem,"date":day,"channel":j["name"]}
    stem=re.sub(r"\{(id|name|date|channel)\}",lambda x:fields[x[1]],j["template"])
    location=Path(j["rel"])
    if j["organize"] in ("channel","both"):
        location/=clean(j["name"])
    if j["organize"] in ("date","both"):
        location/=day
    return location.as_posix(),clean(stem)+ext,size


class LowSpace(Exception):
    pass


class Downloads:
    def __init__(self,db,engine,demo):
        self.db,self.engine,self.demo=db,engine,demo
        self.tasks={}
        self.jobs={}
        self.slots=asyncio.Semaphore(2)
        self.lock=asyncio.Lock()
        db.execute("CREATE TABLE IF NOT EXISTS downloads(id TEXT PRIMARY KEY,body TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS downloaded(k TEXT PRIMARY KEY,path TEXT,size INTEGER)")
        for key,raw in db.execute("SELECT * FROM downloads"):
            j=self.jobs[key]=json.loads(raw)
            if j["status"] not in ("完成","已暂停","失败","等待更新","待开始"):
                j["status"]="已暂停"
            j["speed"]=0

    def save(self,j):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO downloads VALUES(?,?)",(j["id"],json.dumps(j)))

    def sources(self):
        if self.demo:
            return {"sample":"旅行影集","sample2":"摄影日记"}
        return {k:d.name for k,d in self.engine().sources.items()} if self.engine().client else {}

    def add(self,p):
        name=self.sources().get(p.channel)
        if not name:
            raise ValueError("频道不可用，请刷新")
        if (p.start and p.end and p.start>p.end) or (p.high and p.low>p.high):
            raise ValueError("日期或大小范围有误")
        if p.future and not p.watch:
            raise ValueError("仅新增模式需要开启监控")
        rel=destination(p.rel).relative_to(ROOT).as_posix()
        j=p.model_dump(mode="json")
        key=secrets.token_hex(10)
        j.update(id=key,name=name,rel=rel,status="待开始",cursor=0,done=0,skip=0,speed=0,
                 note="",current=0,total=0,initialized=False)
        self.save(j)
        self.jobs[key]=j
        return key

    async def control(self,key,op):
        j=self.jobs.get(key)
        if not j:
            raise ValueError("任务不存在")
        t=self.tasks.get(key)
        if op=="pause":
            if t:
                t.cancel()
                await asyncio.gather(t,return_exceptions=True)
            j.update(status="已暂停",speed=0)
        elif op=="remove" and not t:
            with self.db:
                self.db.execute("DELETE FROM downloads WHERE id=?",(key,))
            del self.jobs[key]
            return
        elif op=="watch":
            if not j["initialized"] and j["future"]:
                raise ValueError("仅新增任务请先开始，再关闭监控，或移除任务")
            j["watch"]=not j["watch"]
            if j["status"] in ("完成","等待更新"):
                j["status"]="等待更新" if j["watch"] else "完成"
        elif op=="start" and not t:
            if j["channel"] not in self.sources():
                raise ValueError("请连接 Telegram 并确认频道权限")
            j.update(status="排队中",note="")
            self.tasks[key]=asyncio.create_task(self.run(j))
            self.tasks[key].add_done_callback(lambda task:self.tasks.pop(key,None) if self.tasks.get(key) is task else None)
        else:
            raise ValueError("请先暂停正在运行的任务")
        self.save(j)

    async def monitor(self):
        while True:
            await asyncio.sleep(60)
            for key,j in list(self.jobs.items()):
                if j["watch"] and j["status"]=="等待更新" and key not in self.tasks and j["channel"] in self.sources():
                    await self.control(key,"start")

    async def close(self):
        running=list(self.tasks.values())
        for t in running:
            t.cancel()
        await asyncio.gather(*running,return_exceptions=True)

    async def stream(self,j):
        if self.demo:
            if j["future"] and not j["initialized"]:
                j["cursor"]=3
            j["initialized"]=True
            for i in range(j["cursor"]+1,4):
                f=SimpleNamespace(size=4*CHUNK,name=f"sample{i}.mp4",mime_type="video/mp4")
                yield SimpleNamespace(id=i,file=f,date=datetime.now(ZONE),raw_text="#旅行",media=None)
            return
        client=self.engine().client
        entity=await client.get_entity(self.engine().sources[j["channel"]].entity)
        if not readable(entity):
            raise ValueError("频道已受保护或无法读取")
        if not j["initialized"]:
            if j["future"]:
                latest=await client.get_messages(entity,limit=1)
                j["cursor"]=latest[0].id if latest else 0
            j["initialized"]=True
            self.save(j)
        options=dict(reverse=True,min_id=j["cursor"],limit=None)
        if j["start"] and not j["cursor"]:
            options["offset_date"]=datetime.fromisoformat(j["start"]).replace(tzinfo=ZONE)-timedelta(seconds=1)
        async for m in client.iter_messages(entity,**options):
            if j["end"] and m.date.astimezone(ZONE).date().isoformat()>j["end"]:
                break
            if isinstance(getattr(m,"media",None),(types.MessageMediaDocument,types.MessageMediaPhoto)):
                yield m
            else:
                j["cursor"]=m.id

    async def run(self,j):
        try:
            async with self.slots:
                j.update(status="检查中",speed=0,current=0,total=0)
                async for m in self.stream(j):
                    info=details(j,m)
                    if info:
                        await self.fetch(j,m,*info)
                    j["cursor"]=m.id
                    if info or m.id%100==0:
                        self.save(j)
                j.update(status="等待更新" if j["watch"] else "完成",note="")
        except LowSpace:
            j.update(status="已暂停",note="可用空间不足，清理后继续")
        except asyncio.CancelledError:
            j.update(status="已暂停")
            raise
        except Exception as exc:
            j.update(status="失败",note=str(exc) if type(exc) is ValueError else type(exc).__name__)
        finally:
            j["speed"]=0
            self.save(j)

    async def fetch(self,j,m,rel,name,size):
        destination(j["rel"])
        out=destination(rel,True)
        token=json.dumps([j["channel"],m.id,j["rel"]])
        row=self.db.execute("SELECT path,size FROM downloaded WHERE k=?",(token,)).fetchone()
        if row:
            p=ROOT/row[0]
            if p.is_relative_to(ROOT) and p.resolve()==p and p.is_file() and p.stat().st_size==row[1]:
                j["skip"]+=1
                return
        j.update(status="下载中",note=name,total=size,current=0,speed=0)
        doc=getattr(m,"document",None) or getattr(m,"photo",None)
        part=out/f'.tg-{j["id"]}-{m.id}-{getattr(doc,"id",0)}.part'
        if part.is_symlink() or (part.exists() and (not part.is_file() or part.stat().st_nlink!=1)):
            raise ValueError("临时文件不可用")
        offset=part.stat().st_size if part.exists() else 0
        offset=offset//CHUNK*CHUNK if offset<=size else 0
        if shutil.disk_usage(out).free<size-offset+256*1048576:
            raise LowSpace()
        start=time.monotonic()
        async def chunks():
            if self.demo:
                for n in range(offset,size,CHUNK):
                    await asyncio.sleep(.45)
                    yield bytes(min(CHUNK,size-n))
            else:
                it=self.engine().client.iter_download(m.media,offset=offset,request_size=CHUNK,file_size=size)
                try:
                    async for data in it:
                        yield data
                finally:
                    await it.close()
        with part.open("r+b" if part.exists() else "xb") as f:
            f.truncate(offset)
            f.seek(offset)
            if offset<size:
                async for data in chunks():
                    await down.wait(len(data))
                    if not self.demo and j["channel"] not in self.engine().sources:
                        raise ValueError("频道权限已更改")
                    if shutil.disk_usage(out).free<len(data)+256*1048576:
                        raise LowSpace()
                    f.write(data)
                    j.update(current=f.tell(),speed=(f.tell()-offset)/max(.01,time.monotonic()-start))
            if f.tell()!=size:
                raise ValueError("文件大小不符，请继续重试")
        async with self.lock:
            if self.db.execute("SELECT path FROM downloaded WHERE k=?",(token,)).fetchone()!=row:
                part.unlink()
                j["skip"]+=1
                return
            dest=out/name
            i=0
            while dest.exists() or dest.is_symlink() or (j["caption"] and Path(str(dest)+".txt").exists()):
                i+=1
                dest=out/f"{Path(name).stem}_{m.id}_{i}{Path(name).suffix}"
            os.link(part,dest)
            part.unlink()
            if j["caption"]:
                with Path(str(dest)+".txt").open("x",encoding="utf8") as f:
                    f.write(m.raw_text or "")
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO downloaded VALUES(?,?,?)",(token,dest.relative_to(ROOT).as_posix(),size))
            j["done"]+=1
            j["speed"]=0

def mounted_paths():
    """Linux bind mounts, including binds on the same filesystem."""
    if os.name!="posix" or ROOT!=Path("/downloads"):
        return [ROOT]
    mounts=[]
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        raw=line.split()[4]
        if raw.startswith("/downloads"):
            path=Path(re.sub(r"\\([0-7]{3})",lambda m:chr(int(m[1],8)),raw))
            if path==ROOT or path.parent==ROOT:
                mounts.append(path)
    return sorted(set(mounts))


def writable(p):
    return p.is_dir() and not p.is_symlink() and os.access(p,os.W_OK|os.X_OK|os.R_OK)


def volumes():
    result=[]
    for p in mounted_paths():
        try:
            free=shutil.disk_usage(p).free
            ok=writable(p)
        except OSError:
            free,ok=0,False
        result.append(dict(rel="" if p==ROOT else p.name,free=free,write=ok))
    return result


def destination(rel,create=False):
    raw=Path(rel or ".")
    if raw.anchor or ".." in raw.parts or "\\" in rel:
        raise ValueError("无效下载路径")
    dest=ROOT/raw
    paths=mounted_paths()
    mount=next((p for p in reversed(paths) if dest.is_relative_to(p)),None)
    if not mount or not writable(mount):
        raise ValueError("请选择已挂载的可写下载盘，检查 NAS 目录权限")
    target=folder(rel,create)
    if not writable(target):
        raise ValueError("所选文件夹不可写")
    return target
