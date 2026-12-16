from picker import choose,natural
from naming import caption_for, attributes_for, history_row
from pathlib import Path
import asyncio, json, sqlite3, sys, getpass, msvcrt
from telethon import TelegramClient, errors, types
from media_pool import upload_pool
from transfer import Progress, upload_parts

ROOT = Path(sys.executable if getattr(sys,'frozen',False) else __file__).resolve().parent
pointer = ROOT / "private" / "data-dir.txt"
PRIVATE = Path(pointer.read_text(encoding="utf8").strip()) if pointer.exists() else ROOT / "private"
PRIVATE.mkdir(exist_ok=True)
local = PRIVATE / "defaults.json"
defaults = json.loads(local.read_text(encoding="utf8")) if local.exists() else {}
DEFAULT = Path(defaults.get("DEFAULT") or Path.home())
FIRST = defaults.get("FIRST")
TAGS = defaults.get("TAGS", "")
CHANNEL = defaults.get("channel", "")

def files(folder):
    return sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower()==".mp4"), key=natural)

def identity(channel, p, tags):
    st=p.stat()
    return json.dumps([channel,str(p.absolute()).casefold(),st.st_size,st.st_mtime_ns,tags])

def mark(db,k,v):
    with db:
        db.execute("INSERT OR REPLACE INTO uploads VALUES (?,?)",(k,str(v)))

def plan(db,channel,folder,tags,snapshot=None,append_name=False):
    jobs=[]
    for p in (files(folder) if snapshot is None else snapshot):
        k=identity(channel,p,caption_for(p,tags,append_name))
        if snapshot is not None and tuple(json.loads(k)[2:4])!=snapshot[p]: raise RuntimeError("文件变化，请重新预览")
        row=history_row(db,k,p,tags,append_name)
        if not row or row[0]=="pending":
            jobs.append((p,k,bool(row)))
    return jobs

async def main():
    if "--preview" in sys.argv:
        items=files(Path(sys.argv[2]) if len(sys.argv)>2 else DEFAULT)
        print(len(items),sum(p.stat().st_size for p in items),sum(p.name==FIRST for p in items))
        return
    selection=choose(PRIVATE/"last.json",[str(DEFAULT),TAGS,CHANNEL],files)
    if not selection: return
    folder,tags,name,snapshot,append_name,workers,connections=selection
    connections=min(workers,connections)
    cfg=PRIVATE/"api.json"
    if not cfg.exists():
        print("首次运行请从 https://my.telegram.org 的 API development tools 获取参数。仅在本机输入。")
        aid=int(input("API ID > "))
        secret=getpass.getpass("API Hash（隐藏输入）> ").strip()
        if len(secret)!=32 or not all(c in "0123456789abcdefABCDEF" for c in secret):
            raise ValueError("API Hash 格式不正确")
        cfg.write_text(json.dumps([aid,secret]))
    aid,secret=json.loads(cfg.read_text())
    client=TelegramClient(str(PRIVATE/"account"),aid,secret,raise_last_call_error=True)
    await client.start()
    try:
        choices={}
        async for d in client.iter_dialogs():
            e=d.entity
            if isinstance(e,types.Channel) and e.broadcast and d.name==name and e.creator:
                print("本人创建的频道",d.name,d.id,"公开" if e.username else "私有")
                choices[str(d.id)]=d
        if not choices:
            print("未找到本人创建的同名频道，请检查账号和频道名称")
            return
        d=next(iter(choices.values())) if len(choices)==1 else choices[input("请输入目标数字 ID > ").strip()]
        if d.entity.username:
            print("目标为公开频道，私人备份已停止")
            return
        db=sqlite3.connect(PRIVATE/"history.db")
        db.execute("CREATE TABLE IF NOT EXISTS uploads(k TEXT PRIMARY KEY,status TEXT NOT NULL)")
        jobs=[]
        for p,k,uncertain in plan(db,d.id,folder,tags,snapshot,append_name):
            if uncertain or (folder==DEFAULT and p.name==FIRST and name==CHANNEL):
                ans=input(f"请先在频道核对 {p.name}，已发输入 Y，需发输入 N，其他退出 > ").strip().upper()
                if ans=="Y":
                    mark(db,k,"verified")
                    continue
                if ans!="N": return
            jobs.append((p,k))
        print(f"目标 {d.name} ({d.id})，待发送 {len(jobs)} 个 MP4，每个单独一条，前缀 {tags}，追加文件名 {append_name}，并发分块 {workers}，目标连接 {connections}")
        if not jobs or input("确认发送请输入 SEND > ").strip()!="SEND": return
        async with upload_pool(client,connections) as uploader:
            progress=Progress(sum(snapshot[p][0] for p,_ in jobs))
            for i,(p,k) in enumerate(jobs,1):
                caption=caption_for(p,tags,append_name)
                if identity(d.id,p,caption)!=k: raise RuntimeError("文件变化，已停止")
                print(f"[{i}/{len(jobs)}] {p.name}")
                attrs,mime=attributes_for(p)
                handle=await upload_parts(uploader,p,snapshot[p][0],workers,progress)
                if identity(d.id,p,caption)!=k:
                    raise RuntimeError("上传期间文件发生变化，未发送")
                # Only publication can leave an ambiguous channel message.
                mark(db,k,"pending")
                while True:
                    try:
                        msg=await client.send_file(d.entity,handle,caption=caption,parse_mode=None,
                            attributes=attrs,mime_type=mime,supports_streaming=True)
                        break
                    except errors.FloodWaitError as ex:
                        print("等待 Telegram 限速结束，秒数",ex.seconds)
                        await asyncio.sleep(ex.seconds+1)
                if not msg or msg.chat_id!=d.id or not msg.document or msg.document.size!=p.stat().st_size:
                    raise RuntimeError("发送结果待核对")
                mark(db,k,msg.id)
                print(" 已发送，消息编号",msg.id)
                if i<len(jobs): await asyncio.sleep(0.5)
        print("本批完成")
    finally:
        await client.disconnect()

if __name__=="__main__":
    try:
        with open(PRIVATE/"lock","a+b") as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            asyncio.run(main())
    except KeyboardInterrupt:
        print("已停止，下次运行继续")
    except Exception as e:
        print("已停止",type(e).__name__,str(e)[:180],"请勿同时启动多个窗口。已确认的进度会保留。")
        sys.exit(1)
