import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import json,re
from pathlib import Path

def natural(p):
    return ([int(x) if x.isdecimal() else x for x in re.split(r"(\d+)",p.name.casefold())],p.name)

def normalize(raw):
    parts=[x.lstrip("#＃") for x in re.split(r"[\s,，]+",raw.strip()) if x]
    if not parts or any(not re.fullmatch(r"\w+",x) or x.isdecimal() for x in parts):
        raise ValueError("请输入文字标签，多个标签用空格分开。可使用字母、汉字、数字和下划线。")
    return " ".join(dict.fromkeys("#"+x for x in parts))

def choose(prefs,defaults,files):
    values=json.loads(prefs.read_text(encoding="utf8")) if prefs.exists() else defaults
    root=tk.Tk()
    root.title("Telegram  ·  批量上传")
    root.minsize(650,450)
    root.geometry("780x550")
    root.option_add("*Font",("Microsoft YaHei UI",10))
    box=ttk.Frame(root,padding=18)
    box.pack(fill="both",expand=True)
    box.columnconfigure(1,weight=1)
    box.rowconfigure(5,weight=1)
    fields=[tk.StringVar(root,value=x) for x in values]
    for i,title in enumerate(("文件目录","统一标签","目标频道")):
        ttk.Label(box,text=title).grid(row=i,column=0,padx=(0,12),sticky="w")
        ttk.Entry(box,textvariable=fields[i]).grid(row=i,column=1,columnspan=1 if i==0 else 2,sticky="ew",pady=5)
    def browse():
        selected=filedialog.askdirectory(parent=root,mustexist=True,title="选择 MP4 所在目录")
        if selected: fields[0].set(str(Path(selected)))
    ttk.Button(box,text="浏览…",command=browse).grid(row=0,column=2,padx=(8,0))
    ttk.Label(box,text="多个标签用空格分开，自动补 #。更换标签会按新批次重新发送。").grid(row=3,column=0,columnspan=3,sticky="w",pady=4)
    status=tk.StringVar(root)
    ttk.Label(box,textvariable=status,foreground="#145a90").grid(row=4,column=0,columnspan=3,sticky="w",pady=6)
    listing=ttk.Treeview(box,columns=("i","name","size"),show="headings",selectmode="none")
    for col,label,width in (("i","顺序",55),("name","文件名",420),("size","大小 (MiB)",100)):
        listing.heading(col,text=label)
        listing.column(col,width=width,stretch=col=="name")
    listing.grid(row=5,column=0,columnspan=3,sticky="nsew")
    bar=ttk.Scrollbar(box,command=listing.yview)
    bar.grid(row=5,column=3,sticky="ns")
    listing.configure(yscrollcommand=bar.set)
    result=[]
    cache=[]
    def clear(*args):
        cache.clear()
        listing.delete(*listing.get_children())
        proceed.state(["disabled"])
        status.set("仅当前目录的 MP4，按文件名自然升序逐条发送。预览不会连接 Telegram。")
    def preview():
        clear()
        try:
            path,raw,name=[x.get().strip() for x in fields]
            path=path.strip('"')
            if not path or not name: raise ValueError("请选择目录并填写频道名")
            folder=Path(path).absolute()
            tags=normalize(raw)
            fields[1].set(tags)
            batch=[(p,p.stat()) for p in files(folder)]
            if not batch: raise ValueError("该目录没有 MP4 文件")
            for i,(p,st) in enumerate(batch,1):
                listing.insert("","end",values=(i,p.name,f"{st.st_size/1048576:.2f}"))
            cache.append((folder,tags,name,{p:(st.st_size,st.st_mtime_ns) for p,st in batch}))
            status.set(f"共 {len(batch)} 个 MP4，按上表顺序发送。登录后再跳过已完成项。")
            proceed.state(["!disabled"])
        except (OSError,ValueError) as ex:
            messagebox.showerror("无法预览",str(ex),parent=root)
    def accept():
        if not cache: return
        folder,tags,name,_=cache[0]
        prefs.write_text(json.dumps([str(folder),tags,name]),encoding="utf8")
        result.append(cache[0])
        root.destroy()
    actions=ttk.Frame(box)
    actions.grid(row=6,column=0,columnspan=3,sticky="ew",pady=(14,0))
    ttk.Button(actions,text="预览顺序",command=preview).pack(side="left")
    proceed=ttk.Button(actions,text="下一步 · 在命令窗口确认",command=accept)
    proceed.pack(side="right")
    ttk.Button(actions,text="取消",command=root.destroy).pack(side="right",padx=8)
    for x in fields: x.trace_add("write",clear)
    clear()
    root.mainloop()
    return result[0] if result else None
