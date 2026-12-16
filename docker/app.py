"""Single-process ASGI service. One queue and one authorized Telegram account."""
import asyncio
import hashlib
import io
import json
import os
import secrets
import sqlite3
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

import downloads
import egress
from rates import up, down
import qrcode
from qrcode.image.svg import SvgPathImage
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from telethon.crypto import aes

from storage import DATA, MEDIA, directory, natural, scan
from queue_engine import Engine
from naming import caption_for, remote_name, Naming, policy, validate_names

STATIC = Path(__file__).parent/"static"
DEMO = os.getenv("DEMO_MODE")=="1"
sessions={}
attempts=deque()
config={"viaProxy":False,"upRate":0,"downRate":0,"limit":2,"workers":4,"links":3}
jobs={}
states={}
questions={}
channels={}
connection={"phase":"离线","network":"尚未连接","qr":False}
qr_svg=b""
db=None
engine=None
password=None
runner=None


def init_state(job):
    return dict(status=job.get("saved","待上传"),speed=0,read=0,index=0,count=len(job["files"]),
                done=0,total=sum(x[1] for x in job["files"]),note=job.get("note",""),updated=0)


def save(uid):
    with db:
        db.execute("INSERT OR REPLACE INTO jobs VALUES(?,?)",(uid,json.dumps(jobs[uid])))


def post(kind,*args):
    global qr_svg
    if kind=="qr":
        qr_svg=b""
        if args[0]:
            buf=io.BytesIO()
            qrcode.make(args[0],image_factory=SvgPathImage).save(buf)
            qr_svg=buf.getvalue()
        connection["qr"]=bool(qr_svg)
    elif kind=="online":
        channels.clear()
        channels.update(args[0])
        connection["phase"]="已连接"
    elif kind=="offline":
        connection.update(phase="离线",network="登录未完成："+args[0]+"，请重新连接")
        channels.clear()
    elif kind=="network":
        connection["network"]=args[0]
    else:
        uid,*data=args
        s=states[uid]
        if kind=="status":
            s["status"]=data[0]
        elif kind=="file":
            s.update(index=data[0],count=data[1],note=data[2])
        elif kind=="note":
            s["note"]=data[0]
        elif kind=="progress":
            s.update(done=data[0],total=data[1],speed=data[2],read=data[3],updated=time.monotonic())
        elif kind=="end":
            s.update(status=data[0],note=data[1],speed=0)
            if data[0]=="已完成":
                s.update(done=s["total"],index=s["count"])
            jobs[uid].update(saved=data[0],note=data[1])
            save(uid)


async def ask(kind,prompt):
    token=secrets.token_hex(12)
    future=asyncio.get_running_loop().create_future()
    questions[token]=(kind,prompt,future)
    try:
        return await asyncio.wait_for(future,timeout=600)
    finally:
        questions.pop(token,None)


async def stop_connection():
    global engine
    await engine.shutdown()
    engine=Engine(post,ask)
    engine.limit=config["limit"]
    channels.clear()
    connection.update(phase="离线",network="尚未连接",qr=False)


@asynccontextmanager
async def lifespan(app):
    global db,engine,password,backups
    os.umask(0o077)
    DATA.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not MEDIA.is_dir() or MEDIA==DATA or MEDIA in DATA.parents or DATA in MEDIA.parents:
        raise RuntimeError("Mount separate media and data directories")
    if os.name=="posix":
        import fcntl
        lock=(DATA/"web.lock").open("a+")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    password=os.getenv("ADMIN_PASSWORD","")
    if not DEMO and len(password)<12:
        raise RuntimeError("Set ADMIN_PASSWORD to at least 12 characters")
    db=sqlite3.connect(DATA/"web.db")
    db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, data TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, data TEXT)")
    row=db.execute("SELECT data FROM settings WHERE id=1").fetchone()
    if row:
        config.update(json.loads(row[0]))
    global library
    row=db.execute("SELECT data FROM settings WHERE id=2").fetchone()
    library=json.loads(row[0]) if row else {"groups":{},"rules":{}}
    candidates.clear()
    notices.clear()
    channels.clear()
    jobs.clear()
    states.clear()
    sessions.clear()
    for uid, raw in db.execute("SELECT * FROM jobs ORDER BY rowid"):
        j=jobs[uid]=json.loads(raw)
        states[uid]=init_state(j)
    engine=Engine(post,ask)
    engine.limit=config["limit"]
    if DEMO:
        channels.update({"demo1":"旅行影集","demo2":"家庭备份"})
        connection.update(phase="演示模式",network="离线模拟 · 不会连接 Telegram")
    backups=downloads.Downloads(db,lambda:engine,DEMO)
    up.rate,down.rate=config["upRate"],config["downRate"]
    global refresh_event
    refresh_event=asyncio.Event()
    background=[asyncio.create_task(backups.monitor()),asyncio.create_task(watch_loop()),asyncio.create_task(channel_loop())]
    try:
        yield
    finally:
        for task in background:
            task.cancel()
        await asyncio.gather(*background,return_exceptions=True)
        await backups.close()
        await engine.shutdown()
        db.close()
        if os.name=="posix":
            lock.close()


app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)


@app.middleware("http")
async def access(request,call_next):
    path=request.url.path
    sid=request.cookies.get("tgu","")
    if request.method!="GET" and (request.headers.get("X-Queue")!="web" or
                                  request.headers.get("sec-fetch-site")=="cross-site"):
        return JSONResponse({"detail":"请从管理页面操作"},403)
    if path.startswith("/api/") and path!="/api/login" and not DEMO and sessions.get(sid,0)<time.monotonic():
        return JSONResponse({"detail":"请登录"},401)
    response=await call_next(request)
    response.headers.update({"Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
        "Referrer-Policy":"no-referrer","Content-Security-Policy":"default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'"})
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request,exc):
    return JSONResponse({"detail":"参数格式有误，请检查输入"},422)


@app.exception_handler(ValueError)
async def bad(request,exc):
    return JSONResponse({"detail":str(exc)},400)


@app.exception_handler(OSError)
async def disk_error(request,exc):
    return JSONResponse({"detail":"无法读写目录，请检查挂载和访问权限"},400)


@app.get("/")
def page():
    return FileResponse(STATIC/"index.html")


app.mount("/static",StaticFiles(directory=STATIC),name="static")


@app.post("/api/login")
async def login(request:Request):
    now=time.monotonic()
    while attempts and attempts[0]<now-60:
        attempts.popleft()
    if len(attempts)>=8:
        raise HTTPException(429,"请稍后再试")
    supplied=(await request.json()).get("password","")
    if not secrets.compare_digest(str(supplied).encode(),password.encode()):
        attempts.append(now)
        raise HTTPException(401,"管理密码不正确")
    sid=secrets.token_urlsafe(32)
    for k in list(sessions):
        if sessions[k]<now:
            sessions.pop(k)
    sessions[sid]=now+43200
    r=JSONResponse(True)
    r.set_cookie("tgu",sid,httponly=True,samesite="strict",secure=request.url.scheme=="https",max_age=43200)
    return r


@app.post("/api/logout")
async def logout(request:Request):
    sessions.pop(request.cookies.get("tgu",""),None)
    r=JSONResponse(True)
    r.delete_cookie("tgu")
    return r


@app.get("/api/state")
async def state():
    rows=[]
    for uid,j in jobs.items():
        s=states[uid].copy()
        if s["status"]!="上传中" or time.monotonic()-s["updated"]>12:
            s["speed"]=0
        if s["status"]=="已完成":
            s.update(index=s["count"],done=s["total"])
        rows.append(dict(id=uid,naming=policy(j),group=j.get("group",""),auto=j.get("auto",False),**{k:j[k] for k in ("name","channel","prefix","append","dedup","rel")},**s))
    volumes=await asyncio.to_thread(downloads.volumes)
    return dict(proxyAvailable=bool(egress.endpoint()),volumes=volumes,sources=backups.sources(),downloads=list(backups.jobs.values()),mounted=any(v["write"] for v in volumes),groups=library["groups"],rules=[{k:v for k,v in r.items() if k!="seen"} | {"notice":notices.get(key,"")} for key,r in library["rules"].items()],config=config,connection=connection,channels=channels,jobs=rows,demo=DEMO,
                backend="cryptg" if aes.cryptg else "其他",
                prompts=[dict(id=k,kind=v[0],text=v[1]) for k,v in questions.items() if not v[2].done()])


@app.get("/api/qr")
async def qr():
    if not qr_svg:
        raise HTTPException(404)
    return Response(qr_svg,media_type="image/svg+xml")


@app.post("/api/answer/{token}")
async def answer(token:str, request:Request):
    q=questions.get(token)
    if not q or q[2].done():
        raise ValueError("此请求已过期")
    value=(await request.json()).get("value")
    if value is None:
        q[2].cancel()
    elif (q[0]=="check" and isinstance(value,bool)) or (q[0]!="check" and isinstance(value,str) and value):
        q[2].set_result(value)
    else:
        raise ValueError("请填写必需内容")
    return True


@app.post("/api/connect")
async def connect():
    global runner
    if DEMO or connection["phase"]!="离线":
        raise ValueError("当前状态无法连接")
    proxy=egress.client_proxy(config["viaProxy"])
    connection.update(phase="连接中",network="等待账号授权或正在读取频道")
    runner=asyncio.create_task(engine.connect(config["workers"],config["links"],proxy=proxy))
    return True


@app.post("/api/disconnect")
async def disconnect():
    if DEMO or engine.running or backups.tasks or connection["phase"]=="断开中":
        raise ValueError("请先结束正在执行的任务")
    connection["phase"]="断开中"
    await stop_connection()
    return True


class Settings(BaseModel):
    viaProxy:bool|None=None
    upRate:float=Field(default=0,ge=0,le=10240)
    downRate:float=Field(default=0,ge=0,le=10240)
    limit:int=Field(ge=1,le=4)
    workers:int=Field(ge=1,le=8)
    links:int=Field(ge=1,le=4)


@app.post("/api/settings")
async def settings(body:Settings):
    if body.viaProxy is None:
        body.viaProxy=config["viaProxy"]
    if body.viaProxy!=config["viaProxy"]:
        if connection["phase"]!="离线" or engine.running or backups.tasks:
            raise ValueError("请先结束传输并断开 Telegram，再切换出口")
        egress.client_proxy(body.viaProxy)
    if not DEMO and connection["phase"]!="离线" and (body.workers!=config["workers"] or body.links!=config["links"]):
        raise ValueError("请先断开连接再修改分块和连接数")
    up.rate,down.rate=body.upRate,body.downRate
    config.update(body.model_dump())
    engine.limit=body.limit
    with db:
        db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)",(json.dumps(config),))
    return True


@app.get("/api/folders")
def folders(rel:str=""):
    folder=directory(rel)
    return sorted([x.name for x in folder.iterdir() if not x.is_symlink() and x.is_dir()],key=str.casefold)


class Job(BaseModel):
    naming:Naming=Field(default_factory=Naming)
    rel:str=""
    prefix:str=Field(default="",max_length=1024)
    channel:str
    append:bool=False
    dedup:bool=True
    group:str=""
    revision:str=""
    uid:str=""


def snapshot(body):
    folder=directory(body.rel)
    rows=scan(folder)
    old=jobs.get(body.uid,{})
    if old.get("auto"):
        if old["folder"]!=str(folder) or any(x not in rows for x in old["files"]):
            raise ValueError("监控任务的目录或文件已变动，请重新添加")
        rows=old["files"]
    validate_names(rows,body.naming.model_dump())
    revision=hashlib.sha256(json.dumps([str(folder),rows,body.naming.model_dump()]).encode()).hexdigest()
    return folder,rows,revision


@app.post("/api/preview")
def preview(body:Job):
    folder,rows,revision=snapshot(body)
    return dict(revision=revision,originals=[r[0] for r in rows],files=[
        [remote_name(folder/name,body.naming.model_dump()),size,caption_for(folder/name,body.prefix,body.append,body.naming.model_dump())]
        for name,size,_ in rows])


@app.post("/api/jobs")
async def add(body:Job):
    folder,rows,rev=await asyncio.to_thread(snapshot,body)
    if rev!=body.revision:
        raise ValueError("文件有变化，请重新预览")
    if body.channel not in channels:
        raise ValueError("请先连接并选择频道")
    if body.uid and (body.uid not in jobs or body.uid in engine.running):
        raise ValueError("只能修改未运行的任务")
    uid=body.uid or secrets.token_hex(10)
    job=dict(rel=folder.relative_to(MEDIA).as_posix(),folder=str(folder),files=rows,
             name=channels[body.channel],channel=body.channel,prefix=body.prefix,
             append=body.append,dedup=body.dedup)
    validate_group(body.group)
    job.update(naming=body.naming.model_dump(),group=body.group,auto=jobs.get(uid,{}).get("auto",False))
    key=job["rel"]
    rule=library["rules"].get(key)
    if not job["auto"] and not (rule and rule["enabled"]):
        library["rules"][key]=make_rule(body,key,False,[])
    elif rule and rule["enabled"] and rule["channel"]==job["channel"]:
        rule["seen"].update(fingerprints(rows))
    persist()
    jobs[uid]=job
    states[uid]=init_state(job)
    save(uid)
    return True


async def simulate(uid,job):
    await engine.gate(uid)
    total=states[uid]["total"]
    done=0
    for i,(name,size,_) in enumerate(job["files"],1):
        post("file",uid,i,len(job["files"]),name)
        for n in range(1,31):
            await engine.gate(uid)
            await asyncio.sleep(.2)
            post("progress",uid,done+size*n//30,total,size/6,0)
        done+=size
    return "模拟完成，未发送任何文件"


@app.post("/api/action/{action}")
async def action(action:str,request:Request):
    body=await request.json()
    ids=body.get("ids",[])
    if not ids or any(i not in jobs for i in ids):
        raise ValueError("请选择现有任务")
    if action=="start":
        if not DEMO and connection["phase"]!="已连接":
            raise ValueError("请先连接 Telegram")
        for i in ids:
            j=jobs[i]
            if i in engine.running or channels.get(j["channel"])!=j["name"]:
                raise ValueError("任务已运行或频道已变化，请核对")
        for i in ids:
            j=jobs[i]
            j.update(saved="待上传",note="")
            save(i)
            states[i]=init_state(j)
            states[i]["status"]="排队中"
            if DEMO:
                engine.run=simulate
            engine.submit(i,j)
    elif action=="remove":
        if any(i in engine.running for i in ids):
            raise ValueError("请先取消任务")
        for i in ids:
            with db:
                db.execute("DELETE FROM jobs WHERE id=?",(i,))
            del jobs[i],states[i]
    elif action in ("pause","resume","cancel"):
        for i in ids:
            if i in engine.running:
                engine.control(i,action)
    else:
        raise ValueError("未知操作")
    return True

library={"groups":{},"rules":{}}
candidates={}
notices={}


def persist():
    with db:
        db.execute("INSERT OR REPLACE INTO settings VALUES(2,?)",(json.dumps(library),))


def validate_group(group):
    if group and group not in library["groups"]:
        raise ValueError("分类已变动，请重新选择")


class Group(BaseModel):
    key:str=""
    name:str=Field(default="",max_length=32)
    remove:bool=False


@app.post("/api/groups")
async def change_group(body:Group):
    groups=library["groups"]
    key=body.key or secrets.token_hex(8)
    if body.key:
        validate_group(key)
    if body.remove:
        validate_group(key)
        del groups[key]
        for uid,j in jobs.items():
            if j.get("group")==key:
                j["group"]=""
                save(uid)
        for rule in library["rules"].values():
            if rule["group"]==key:
                rule["group"]=""
    else:
        name=body.name.strip()
        if not name or any(k!=key and v==name for k,v in groups.items()):
            raise ValueError("请填写不重复的分类名称")
        groups[key]=name
    persist()
    return key


def fingerprints(rows):
    return {name:[size,mtime] for name,size,mtime in rows}


def make_rule(body,key,enabled,rows):
    return dict(naming=body.naming.model_dump(),rel=key,channel=body.channel,name=channels[body.channel],prefix=body.prefix,
                append=body.append,dedup=body.dedup,group=body.group,enabled=enabled,seen=fingerprints(rows))


class Rule(Job):
    enabled:bool=False
    remove:bool=False


@app.post("/api/rules")
async def update_rule(body:Rule):
    key=Path(body.rel or ".").as_posix()
    rules=library["rules"]
    old=rules.get(key)
    if body.remove:
        rules.pop(key,None)
    elif not body.enabled and old and not body.channel:
        old.update(enabled=False,seen={})
    else:
        folder=directory(key)
        keep=old and old["enabled"] and body.enabled and old["channel"]==body.channel
        rows=await asyncio.to_thread(scan,folder,True) if body.enabled and not keep else []
        if rules.get(key) is not old:
            raise ValueError("目录配置已变化，请重试")
        if body.channel not in channels:
            raise ValueError("请选择可用频道")
        validate_group(body.group)
        new=make_rule(body,key,body.enabled,rows)
        if keep:
            new["seen"]=old["seen"]
        rules[key]=new
    candidates.pop(key,None)
    notices.pop(key,None)
    persist()
    return True


async def poll_rule(key,rule):
    if not rule["enabled"]:
        return
    if rule["channel"] not in channels:
        notices[key]="等待频道连接"
        return
    folder=directory(key)
    rows=await asyncio.to_thread(scan,folder,True)
    if library["rules"].get(key) is not rule or not rule["enabled"] or rule["channel"] not in channels:
        return
    seen=rule["seen"]
    fresh=[r for r in rows if seen.get(r[0])!=r[1:]]
    previous=candidates.get(key,{})
    ready=[r for r in fresh if previous.get(r[0])==r[1:]]
    candidates[key]=fingerprints(fresh)
    notices[key]="等待文件稳定" if len(fresh)>len(ready) else "监控中"
    if not ready:
        return
    uid=secrets.token_hex(10)
    job={k:rule[k] for k in ("rel","channel","prefix","append","dedup","group")}
    job.update(naming=policy(rule),name=channels[rule["channel"]],folder=str(folder),files=ready,auto=True)
    before=seen.copy()
    seen.update(fingerprints(ready))
    try:
        with db:
            db.execute("INSERT INTO jobs VALUES(?,?)",(uid,json.dumps(job)))
            db.execute("INSERT OR REPLACE INTO settings VALUES(2,?)",(json.dumps(library),))
    except Exception:
        rule["seen"]=before
        raise
    jobs[uid]=job
    states[uid]=init_state(job)


async def watch_loop():
    while True:
        await asyncio.sleep(5 if DEMO else 30)
        for key,rule in list(library["rules"].items()):
            try:
                await poll_rule(key,rule)
            except Exception:
                notices[key]="读取失败，请检查目录、空文件和权限"


@app.post("/api/refresh-channels")
async def request_refresh():
    if not DEMO and connection["phase"]!="已连接":
        raise ValueError("请先连接 Telegram")
    if not DEMO:
        refresh_event.set()
    return True


async def channel_loop():
    from telethon import types
    while True:
        try:
            await asyncio.wait_for(refresh_event.wait(),180)
        except TimeoutError:
            pass
        refresh_event.clear()
        client=engine.client
        if not client or connection["phase"]!="已连接":
            continue
        try:
            current={}
            sources={}
            async for d in client.iter_dialogs():
                e=d.entity
                if downloads.readable(e):
                    sources[str(d.id)]=d
                if isinstance(e,types.Channel) and e.broadcast and e.creator and not e.username:
                    current[str(d.id)]=d
            if client is engine.client and connection["phase"]=="已连接":
                connection["refreshed"]=int(time.time())
                engine.sources=sources
                engine.channels=current
                post("online",{key:d.name for key,d in current.items()})
        except Exception:
            connection["network"]="频道刷新失败，稍后自动重试"
        await asyncio.sleep(15)

@app.get("/api/download-folders")
def download_folders(rel:str=""):
    root=downloads.folder(rel)
    if root==downloads.ROOT and root not in downloads.mounted_paths():
        return [p.name for p in downloads.mounted_paths()]
    return sorted((p.name for p in root.iterdir() if not p.is_symlink() and p.is_dir()),key=str.casefold)


@app.post("/api/download-folder")
async def make_download_folder(request:Request):
    body=await request.json()
    root=downloads.destination(body["rel"])
    name=body["name"].strip()
    if not name or downloads.clean(name)!=name:
        raise ValueError("请输入合法的单层目录名")
    (root/name).mkdir()
    return (root/name).relative_to(downloads.ROOT).as_posix()


@app.post("/api/downloads")
async def add_download(body:downloads.Plan):
    return backups.add(body)


@app.post("/api/downloads/{key}/{op}")
async def download_action(key:str,op:str):
    await backups.control(key,op)
    return True

@app.post("/api/probe/{kind}")
async def proxy_probe(kind:str):
    if DEMO or not egress.endpoint() or kind not in ("telegram","ip"):
        raise ValueError("代理测试不可用")
    try:
        return await egress.probe(kind=="ip")
    except Exception as exc:
        raise ValueError("测试失败，请检查 NAS 到代理的网络及服务状态 · "+type(exc).__name__) from None
