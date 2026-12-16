import asyncio
import json
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from pathlib import Path
from uuid import uuid4

from queue_engine import Engine, PRIVATE, items
from transfer import MIB
from upload import files
from naming import remote_name, Naming, policy, validate_names
from telethon.crypto import aes

BG, WHITE, INK, MUTED = "#f0f4f9", "#ffffff", "#162843", "#526986"
BLUE, DARK, TEAL = "#1761d8", "#112642", "#097868"
FONT = "Microsoft YaHei UI"
STORE = PRIVATE / "queue.json"


def label(parent,text,size=10,color=INK,bold=False,**kw):
    return tk.Label(parent,text=text,bg=parent["bg"],fg=color,
                    font=(FONT,size,"bold" if bold else "normal"),anchor="w",**kw)


def btn(parent,text,command,primary=False):
    return ttk.Button(parent,text=text,command=command,
                      style="Accent.TButton" if primary else "TButton")


def table(parent,columns):
    box = tk.Frame(parent,bg=WHITE)
    box.pack(fill="both",expand=True)
    tree=ttk.Treeview(box,columns=[x[0] for x in columns],show="headings",selectmode="browse")
    for key,title,width,stretch in columns:
        tree.heading(key,text=title,anchor="w")
        tree.column(key,width=width,stretch=stretch,minwidth=60,anchor="w")
    bar=ttk.Scrollbar(box,command=tree.yview)
    scroll=ttk.Scrollbar(box,orient="horizontal",command=tree.xview)
    tree.configure(yscrollcommand=bar.set,xscrollcommand=scroll.set)
    bar.pack(side="right",fill="y")
    scroll.pack(side="bottom",fill="x")
    tree.pack(fill="both",expand=True)
    return tree


def scan(folder):
    entries=[]
    for p in files(folder):
        st=p.stat()
        entries.append([p.name,st.st_size,st.st_mtime_ns])
    if not entries:
        raise ValueError("该目录没有 MP4 文件")
    if any(size==0 for _,size,_ in entries):
        raise ValueError("存在空文件，请先检查目录")
    return entries


class Editor:
    def __init__(self,app,uid=None):
        self.app,self.uid=app,uid
        job=app.jobs.get(uid,{})
        win=self.win=tk.Toplevel(app.root,bg=WHITE)
        win.title("编辑任务" if uid else "添加目录")
        win.geometry("880x710")
        win.minsize(690,490)
        win.transient(app.root)
        win.grab_set()
        body=tk.Frame(win,bg=WHITE)
        body.pack(fill="both",expand=True,padx=22,pady=16)
        label(body,"编辑任务" if uid else "添加上传目录",15,bold=True).pack(fill="x")
        form=tk.Frame(body,bg=WHITE)
        form.pack(fill="x",pady=10)
        form.columnconfigure(1,weight=1)
        self.options={f"{name}  ·  {key}":key for key,name in app.channels.items()}
        name=next((text for text,key in self.options.items() if key==job.get("channel")),job.get("name",""))
        self.path=tk.StringVar(value=job.get("folder",""))
        self.target=tk.StringVar(value=name)
        self.prefix=tk.StringVar(value=job.get("prefix",""))
        self.append=tk.BooleanVar(value=job.get("append",False))
        self.dedup=tk.BooleanVar(value=job.get("dedup",True))
        for i,(title,var) in enumerate([("文件目录",self.path),("目标频道",self.target),("前缀 / 标签",self.prefix)]):
            label(form,title).grid(row=i,column=0,sticky="w",padx=(0,14))
            field=ttk.Combobox(form,textvariable=var,values=list(self.options)) if i==1 else ttk.Entry(form,textvariable=var)
            field.grid(row=i,column=1,columnspan=1 if not i else 2,sticky="ew",pady=4,ipady=3)
        btn(form,"浏览…",self.browse).grid(row=0,column=2,padx=(8,0))
        ttk.Checkbutton(form,text="说明追加文件名（跳过 video 开头，保留前缀）",variable=self.append).grid(row=3,column=1,sticky="w",pady=5)
        ttk.Checkbutton(form,text="频道宽松查重（同名且字节数相同则跳过，忽略推广后缀）",variable=self.dedup).grid(row=4,column=1,columnspan=2,sticky="w",pady=3)
        opts=policy(job)
        self.rules={k:(tk.BooleanVar if isinstance(v,bool) else tk.StringVar)(value=v) for k,v in opts.items()}
        rules=ttk.LabelFrame(body,text="本目录上传命名 · 不修改源文件",padding=5)
        rules.pack(fill="x")
        rules.columnconfigure(1,weight=1)
        for i,(key,title) in enumerate([("enabled","追加后缀"),("clean","清理文件名")]):
            ttk.Checkbutton(rules,text=title,variable=self.rules[key]).grid(row=i,column=0,sticky="w")
        ttk.Entry(rules,textvariable=self.rules["suffix"]).grid(row=0,column=1,columnspan=3,sticky="ew")
        ttk.Checkbutton(rules,text="去链接和 @账号",variable=self.rules["links"]).grid(row=1,column=1,sticky="w")
        ttk.Checkbutton(rules,text="只留开头或括号序号",variable=self.rules["number"]).grid(row=1,column=2,sticky="w")
        ttk.Label(rules,text="删除文字（每行一项）").grid(row=2,column=0)
        self.remove=tk.Text(rules,height=2,width=40,undo=True)
        self.remove.grid(row=2,column=1,columnspan=3,sticky="ew")
        self.remove.insert("1.0",opts["remove"])
        self.remove.edit_modified(False)
        def changed(event):
            if self.remove.edit_modified():
                self.rules["remove"].set(self.remove.get("1.0","end-1c"))
                self.remove.edit_modified(False)
        self.remove.bind("<<Modified>>",changed)
        self.note=label(body,"输入频道名称或数字 ID，然后预览文件。",10,BLUE)
        self.note.pack(fill="x",pady=(5,9))
        foot=tk.Frame(body,bg=WHITE)
        foot.pack(side="bottom",fill="x",pady=(12,0))
        btn(foot,"预览文件",self.preview).pack(side="left")
        self.ok=btn(foot,"保存修改" if uid else "加入队列",self.accept,True)
        self.ok.pack(side="right")
        btn(foot,"取消",win.destroy).pack(side="right",padx=8)
        self.tree=table(body,[("n","序号",60,False),("file","上传文件名",215,True),("size","MiB",80,False),("cap","实际说明",305,True)])
        self.version=0
        for v in (self.path,self.target,self.prefix,self.append,self.dedup,*self.rules.values()):
            v.trace_add("write",self.reset)
        self.reset()

    def reset(self,*_):
        self.version+=1
        self.ok.state(["disabled"])
        self.tree.delete(*self.tree.get_children())
        self.note.config(text="选择或输入频道，点击预览后再加入队列。")

    def browse(self):
        path=filedialog.askdirectory(parent=self.win,mustexist=True)
        if path:
            self.path.set(str(Path(path)))

    def preview(self):
        self.reset()
        raw=self.path.get().strip().strip('"')
        target=self.target.get().strip()
        if not raw or not target:
            self.note.config(text="请填写目录和目标频道")
            return
        key=self.options.get(target,"")
        self.job=dict(folder=str(Path(raw).absolute()),name=self.app.channels.get(key,target),
                      channel=key,prefix=self.prefix.get(),append=self.append.get(),dedup=self.dedup.get())
        try:
            values={k:v.get() for k,v in self.rules.items()}
            values["remove"]=self.remove.get("1.0","end-1c")
            self.job["naming"]=Naming(**values).model_dump()
        except ValueError as exc:
            self.note.config(text=exc.errors()[0]["msg"][:75])
            return
        self.note.config(text="正在读取文件列表…")
        version=self.version
        path=Path(self.job["folder"])
        def read():
            try:
                result=scan(path)
            except Exception as exc:
                result=str(exc)
            self.app.post("scan",self,version,result)
        threading.Thread(target=read,daemon=True).start()

    def show(self,version,result):
        if not self.win.winfo_exists() or version!=self.version:
            return
        if isinstance(result,str):
            self.note.config(text=result[:75])
            return
        opts=policy(self.job)
        try:
            validate_names(result,opts)
        except ValueError as exc:
            self.note.config(text=str(exc)[:75])
            return
        self.job["files"]=result
        from tkinter.font import Font
        font=Font(family=FONT,size=10)
        widths={"file":215,"cap":305}
        for i,(p,size,_,caption) in enumerate(items(self.job),1):
            widths["file"]=max(widths["file"],font.measure(remote_name(p,opts))+24)
            widths["cap"]=max(widths["cap"],font.measure(caption)+24)
            self.tree.insert("","end",values=(i,remote_name(p,opts),f"{size/MIB:.1f}",caption))
        for k,width in widths.items():
            self.tree.column(k,minwidth=width,width=width)
        self.note.config(text=f"共 {len(result)} 个视频   ·   {sum(x[1] for x in result)/MIB:.1f} MiB   ·   按上表顺序发送")
        self.ok.state(["!disabled"])

    def accept(self):
        self.app.put(self.uid or uuid4().hex,self.job)
        self.win.destroy()


class App:
    def __init__(self,root):
        self.root=root
        root.title("TG Uploader  ·  上传队列")
        root.geometry("1100x700")
        root.minsize(940,590)
        root.configure(bg=BG)
        root.option_add("*Font",(FONT,10))
        style=ttk.Style()
        style.theme_use("clam")
        style.configure(".",font=(FONT,10))
        style.configure("TButton",padding=(12,7),background=WHITE,foreground=INK,bordercolor="#d5deeb",focuscolor=WHITE)
        style.map("TButton",background=[("active","#e6eefc")])
        style.configure("Accent.TButton",foreground=WHITE,background=BLUE,bordercolor=BLUE,focuscolor=BLUE)
        style.map("Accent.TButton",background=[("disabled","#a0b5d4"),("active","#1051be")])
        style.configure("TCheckbutton",background=WHITE)
        style.configure("Treeview",rowheight=38,background=WHITE,fieldbackground=WHITE,foreground=INK,borderwidth=0)
        style.configure("Treeview.Heading",padding=7,background="#eaf0f7",foreground=MUTED,relief="flat")
        style.map("Treeview",background=[("selected","#d9eaff")],foreground=[("selected",INK)])
        style.configure("Horizontal.TProgressbar",background=BLUE,troughcolor="#e0e8f2",borderwidth=0)
        self.jobs={}
        self.state={}
        self.active=set()
        self.channels={}
        self.online=False
        self.closing=False
        self.events=queue.Queue()
        self.loop=asyncio.new_event_loop()
        self.engine=Engine(self.post,self.ask)
        threading.Thread(target=self.loop.run_forever,daemon=True).start()
        header=tk.Frame(root,bg=DARK)
        header.pack(fill="x")
        label(header,"TG Uploader",17,WHITE,True).pack(side="left",padx=(24,10),pady=15)
        label(header,"/   上传队列",11,"#adc4e8").pack(side="left")
        self.link=btn(header,"连接 Telegram",self.connect,True)
        self.link.pack(side="right",padx=(10,24))
        self.indicator=label(header,"●   离线预览",10,"#b8cfea")
        self.indicator.pack(side="right")
        body=tk.Frame(root,bg=BG)
        body.pack(fill="both",expand=True,padx=22,pady=18)
        cards=tk.Frame(body,bg=BG)
        cards.pack(fill="x")
        self.stats=[]
        for i,title in enumerate(["目录任务","正在上传","已完成","总上传速度"]):
            cards.columnconfigure(i,weight=1,uniform="card")
            card=tk.Frame(cards,bg=WHITE)
            card.grid(row=0,column=i,sticky="ew",padx=(0 if not i else 6,0 if i==3 else 6))
            label(card,title,9,MUTED).pack(fill="x",padx=16,pady=(10,0))
            value=label(card,"0",16,[INK,BLUE,TEAL,INK][i],True)
            value.pack(fill="x",padx=16,pady=(0,9))
            self.stats.append(value)
        tools=tk.Frame(body,bg=BG)
        tools.pack(fill="x",pady=14)
        btn(tools,"＋ 添加目录",lambda:Editor(self),True).pack(side="left")
        btn(tools,"开始全部待传",lambda:self.start([k for k in self.jobs if self.state[k]["status"]=="待上传"])).pack(side="left",padx=8)
        self.settings=[]
        for title,maximum,default in [("同时上传目录",4,2),("每目录分块",8,4),("共享连接",4,3)]:
            label(tools,title,9,MUTED).pack(side="left",padx=(12,5))
            v=ttk.Combobox(tools,values=list(range(1,maximum+1)),width=3,state="readonly")
            v.set(str(default))
            v.pack(side="left")
            self.settings.append(v)
        self.settings[0].bind("<<ComboboxSelected>>",lambda _:self.loop.call_soon_threadsafe(setattr,self.engine,"limit",int(self.settings[0].get())))
        backend = "cryptg" if aes.cryptg else ("OpenSSL" if aes.libssl.encrypt_ige and aes.libssl.decrypt_ige else "纯 Python（运行 setup.cmd 安装加速）")
        diag=tk.Frame(body,bg=BG)
        diag.pack(fill="x",pady=(0,10))
        label(diag,"加密  "+backend,9,TEAL if aes.cryptg else MUTED,True).pack(side="left")
        self.network=label(diag,"尚未连接",9,MUTED)
        self.network.pack(side="left",padx=18)
        bottom=tk.Frame(body,bg=WHITE)
        bottom.pack(side="bottom",fill="x",pady=(12,0))
        controls=tk.Frame(bottom,bg=WHITE)
        controls.pack(side="bottom",fill="x",padx=14,pady=(0,12))
        for title,action in [("开始 / 重试","start"),("暂停","pause"),("继续","resume"),("取消任务","cancel"),("编辑","edit"),("移除","remove")]:
            btn(controls,title,lambda a=action:self.action(a),action=="start").pack(side="left",padx=(0,7))
        self.detail=label(bottom,"",10,INK)
        self.detail.pack(fill="x",padx=14,pady=(10,0))
        self.info=label(bottom,"",9,MUTED)
        self.info.pack(fill="x",padx=14,pady=4)
        self.bar=ttk.Progressbar(bottom,maximum=100)
        self.bar.pack(fill="x",padx=14,pady=(1,12))
        self.tree=table(body,[("folder","目录",170,True),("target","频道",110,True),("tags","前缀 / 标签",135,True),
            ("status","状态",90,False),("count","文件",78,False),("pct","进度",80,False),
            ("rate","MiB/s",78,False),("eta","剩余时间",98,False)])
        self.tree.tag_configure("已完成",foreground=TEAL)
        self.tree.tag_configure("上传中",foreground=BLUE)
        self.tree.tag_configure("失败",foreground="#b53236")
        self.tree.bind("<<TreeviewSelect>>",lambda _:self.refresh())
        self.tree.bind("<Double-1>",lambda _:self.action("edit"))
        self.empty=label(self.tree.master,"添加第一个目录，每个任务可单独设置频道和标签",11,MUTED)
        if STORE.exists():
            for uid,job in json.loads(STORE.read_text(encoding="utf8")).items():
                self.put(uid,job,False)
        self.refresh()
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(100,self.poll)

    def post(self,*event):
        self.events.put(event)

    async def ask(self,kind,prompt):
        answer=self.loop.create_future()
        self.post("ask",kind,prompt,answer)
        result=await answer
        if result is None:
            raise asyncio.CancelledError
        return result

    def save(self):
        temp=STORE.with_suffix(".tmp")
        snapshot={k:dict(j,saved_status=self.state[k]["status"]) for k,j in self.jobs.items()}
        temp.write_text(json.dumps(snapshot,ensure_ascii=False),encoding="utf8")
        temp.replace(STORE)

    def put(self,uid,job,save=True):
        previous=job.pop("saved_status","待上传")
        initial=previous if not save and previous in ("已完成","已取消","失败") else "待上传"
        self.jobs[uid]=job
        self.state[uid]=dict(status=initial,count=f"0/{len(job['files'])}",percent=0,
                             speed=0,eta="—",note="等待手动开始",read=0,updated=0)
        if initial=="已完成":
            self.state[uid].update(count=f"{len(job['files'])}/{len(job['files'])}",percent=100,note="上次已完成")
        if not self.tree.exists(uid):
            self.tree.insert("","end",iid=uid)
        self.tree.selection_set(uid)
        self.tree.see(uid)
        if save:
            self.save()
            self.refresh()

    def connect(self):
        self.link.state(["disabled"])
        self.indicator.config(text="正在连接…")
        for v in self.settings[1:]:
            v.state(["disabled"])
        asyncio.run_coroutine_threadsafe(self.engine.connect(*[int(v.get()) for v in self.settings[1:]]),self.loop)

    def start(self,ids):
        if self.closing:
            return
        ids=[uid for uid in ids if uid not in self.active and
             (len(ids)==1 or self.state[uid]["status"]=="待上传")]
        if not ids:
            return
        if not self.online:
            messagebox.showinfo("离线预览","请先点击右上角连接 Telegram。连接不会自动开始上传。")
            return
        lines=[]
        for uid in ids:
            j=self.jobs[uid]
            key=j["channel"]
            if not key:
                matches=[k for k,n in self.channels.items() if j["name"] in (n,k)]
                if len(matches)==1:
                    key=matches[0]
                    j["channel"],j["name"]=key,self.channels[key]
            if self.channels.get(key)!=j["name"]:
                messagebox.showerror("请核对频道",f"未找到唯一匹配的自建私有频道「{j['name']}」。请编辑任务并从列表选择。")
                return
            lines.append(f"{j['folder']}\n→ {j['name']} ({key})   ·   {len(j['files'])} 个文件  ·  {'频道宽松查重' if j.get('dedup',True) else '仅本地记录'}\n"
                         f"{j['prefix']} {'＋文件名' if j['append'] else ''}")
        if not messagebox.askyesno("确认上传", "\n\n".join(lines)+"\n\n按各目录的命名规则上传。已完成的文件将跳过。开始发送？",default="no"):
            return
        self.save()
        for uid in ids:
            self.active.add(uid)
            self.state[uid].update(status="排队中",speed=0,percent=0,note="等待上传位置",eta="—",read=0)
            self.loop.call_soon_threadsafe(self.engine.submit,uid,self.jobs[uid])
        self.save()
        self.refresh()

    def action(self,action):
        if self.closing or not self.tree.selection():
            return
        uid=self.tree.selection()[0]
        if action=="start":
            self.start([uid])
        elif action in ("edit","remove"):
            if uid in self.active:
                messagebox.showinfo("任务正在运行","如需修改，请先取消这个任务。")
                return
            if action=="edit":
                Editor(self,uid)
            else:
                self.tree.delete(uid)
                del self.jobs[uid],self.state[uid]
                self.save()
        elif uid in self.active:
            if action=="cancel" and not messagebox.askyesno("取消任务","停止此任务？本地文件和已发消息都会保留。"):
                return
            if action=="resume" and self.state[uid]["status"] not in ("已暂停","暂停中"):
                return
            self.loop.call_soon_threadsafe(self.engine.control,uid,action)
        self.refresh()

    def refresh(self):
        if self.jobs:
            self.empty.place_forget()
        else:
            self.empty.place(relx=.5,rely=.52,anchor="center")
        speed=running=done=0
        for uid,j in self.jobs.items():
            s=self.state[uid]
            status=s["status"]
            running+=status=="上传中"
            done+=status=="已完成"
            rate=s["speed"] if status=="上传中" and time.monotonic()-s["updated"]<10 else 0
            speed+=rate
            self.tree.item(uid,values=(Path(j["folder"]).name,j["name"],j["prefix"] or "—",status,
              s["count"],f"{s['percent']:.1f}%",f"{rate/MIB:.2f}" if rate else "—",s["eta"] if rate else "—"),tags=(status,))
        for widget,value in zip(self.stats,[len(self.jobs),running,done,f"{speed/MIB:.2f} MiB/s"]):
            widget.config(text=value)
        if self.tree.selection():
            uid=self.tree.selection()[0]
            j,s=self.jobs[uid],self.state[uid]
            self.detail.config(text=f"{j['folder']}   →   {j['name']}     ·     {'追加文件名' if j['append'] else '仅前缀'}")
            self.info.config(text=f"{s['note']}     ·     读取 {s['read']/MIB:.1f} MiB/s" if s["read"] else s["note"])
            self.bar["value"]=s["percent"]
        else:
            self.detail.config(text="离线也可以添加目录、预览文件和编辑标签")
            self.info.config(text="确认目标后再开始。目录之间并行，同一目录按文件名自然顺序逐条发送。")
            self.bar["value"]=0

    def poll(self):
        try:
            while not self.events.empty():
                event,*args=self.events.get()
                if event=="scan":
                    args[0].show(*args[1:])
                elif event=="network":
                    self.network.config(text=args[0])
                elif event=="online":
                    self.online=True
                    self.channels=args[0]
                    self.indicator.config(text=f"●   已连接   ·   {len(self.channels)} 个私有频道",fg="#75e0c4")
                    self.link.config(text="已连接")
                elif event=="offline":
                    self.network.config(text="尚未连接")
                    self.indicator.config(text="●   离线预览")
                    self.link.state(["!disabled"])
                    for v in self.settings[1:]:
                        v.state(["!disabled"])
                    if not self.closing:
                        messagebox.showwarning("连接未完成",args[0])
                elif event=="ask":
                    kind,prompt,future=args
                    if future.done() or self.closing:
                        continue
                    if kind=="check":
                        value=messagebox.askyesnocancel("确认历史记录",prompt)
                    else:
                        value=simpledialog.askstring("Telegram",prompt,parent=self.root,show="*" if kind=="secret" else "")
                    self.loop.call_soon_threadsafe(lambda f=future,v=value:None if f.done() else f.set_result(v))
                elif event=="closed":
                    self.loop.call_soon_threadsafe(self.loop.stop)
                    self.destroyed=True
                    self.root.destroy()
                    return
                else:
                    uid,*data=args
                    s=self.state[uid]
                    if event=="status":
                        s["status"]=data[0]
                    elif event=="file":
                        i,n,filename=data
                        s.update(count=f"{i}/{n}",note=filename)
                    elif event=="note":
                        s["note"]=data[0]
                    elif event=="progress":
                        done,total,rate,read=data
                        seconds=int((total-done)/max(rate,1))
                        s.update(percent=100*done/total,speed=rate,read=read,updated=time.monotonic(),
                                 eta=f"{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}")
                    elif event=="end":
                        self.active.discard(uid)
                        s.update(status=data[0],note=data[1],speed=0)
                        if data[0]=="已完成":
                            n=len(self.jobs[uid]["files"])
                            s.update(percent=100,count=f"{n}/{n}")
                        self.save()
            self.refresh()
        finally:
            if not getattr(self,"destroyed",False):
                try:
                    self.root.after(250,self.poll)
                except tk.TclError:
                    pass

    def close(self):
        if self.closing:
            return
        if self.active and not messagebox.askyesno("退出","停止所有任务并退出？下次打开需手动开始，未完成的视频从头传。"):
            return
        self.closing=True
        self.indicator.config(text="正在关闭…")
        fut=asyncio.run_coroutine_threadsafe(self.engine.shutdown(),self.loop)
        fut.add_done_callback(lambda _:self.post("closed"))


if __name__=="__main__":
    import sys
    if "--self-test" in sys.argv:
        import cryptg
        from types import SimpleNamespace
        root=tk.Tk()
        root.withdraw()
        editor=Editor(SimpleNamespace(root=root,channels={},jobs={}))
        root.update()
        root.destroy()
        sys.exit(0)
    import msvcrt
    with (PRIVATE/"gui.lock").open("a+b") as fp:
        fp.seek(0)
        try:
            msvcrt.locking(fp.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            messagebox.showinfo("上传队列","队列窗口已打开，请在同一窗口添加目录。")
        else:
            root=tk.Tk()
            App(root)
            root.mainloop()

