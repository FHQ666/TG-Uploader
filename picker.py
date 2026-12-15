import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import json,re
from pathlib import Path

def natural(p):
    return ([int(x) if x.isdecimal() else x for x in re.split(r"(\d+)",p.name.casefold())],p.name)

def caption_for(p, prefix, append_name):
    if not append_name:
        return prefix
    separator = " " if prefix and not prefix[-1].isspace() else ""
    return prefix + separator + p.stem

def choose(prefs,defaults,files):
    values=json.loads(prefs.read_text(encoding="utf8")) if prefs.exists() else defaults
    root=tk.Tk()
    root.title("Telegram  ·  批量上传")
    root.minsize(650,450)
    root.geometry("940x550")
    root.option_add("*Font",("Microsoft YaHei UI",10))
    box=ttk.Frame(root,padding=18)
    box.pack(fill="both",expand=True)
    box.columnconfigure(1,weight=1)
    box.rowconfigure(5,weight=1)
    fields=[tk.StringVar(root,value=x) for x in values[:3]]
    append=tk.BooleanVar(root,value=values[3] if len(values)>3 else False)
    for i,title in enumerate(("文件目录","前缀 / 标签","目标频道")):
        ttk.Label(box,text=title).grid(row=i,column=0,padx=(0,12),sticky="w")
        ttk.Entry(box,textvariable=fields[i]).grid(row=i,column=1,columnspan=1 if i==0 else 2,sticky="ew",pady=5)
    def browse():
        selected=filedialog.askdirectory(parent=root,mustexist=True,title="选择 MP4 所在目录")
        if selected: fields[0].set(str(Path(selected)))
    ttk.Button(box,text="浏览…",command=browse).grid(row=0,column=2,padx=(8,0))
    options=ttk.Frame(box)
    options.grid(row=3,column=0,columnspan=3,sticky="w",pady=4)
    ttk.Checkbutton(options,text="追加文件名（不含扩展名）",variable=append).pack(side="left")
    ttk.Label(options,text="前缀可留空，# 请手动输入。更改说明可能重复发送。").pack(side="left",padx=10)
    workers=tk.StringVar(root,value=str(values[4]) if len(values)>4 and values[4] in range(1,9) else "4")
    limits=ttk.Frame(box)
    limits.grid(row=4,column=0,columnspan=3,sticky="ew")
    ttk.Label(limits,text="并发分块").pack(side="left")
    ttk.Combobox(limits,textvariable=workers,values=list(range(1,9)),state="readonly",width=3).pack(side="left",padx=8)
    connections=tk.StringVar(root,value=str(values[5]) if len(values)>5 and values[5] in range(1,5) else "3")
    ttk.Label(limits,text="上传连接").pack(side="left")
    ttk.Combobox(limits,textvariable=connections,values=(1,2,3,4),state="readonly",width=3).pack(side="left",padx=8)
    status=tk.StringVar(root)
    ttk.Label(limits,textvariable=status,foreground="#145a90").pack(side="left",pady=6)
    listing=ttk.Treeview(box,columns=("i","name","size","caption"),show="headings",selectmode="none")
    for col,label,width in (("i","顺序",55),("name","文件名",240),("size","大小 (MiB)",95),("caption","发送说明预览",420)):
        listing.heading(col,text=label)
        listing.column(col,width=width,stretch=col in ("name","caption"))
    listing.grid(row=5,column=0,columnspan=3,sticky="nsew")
    bar=ttk.Scrollbar(box,command=listing.yview)
    bar.grid(row=5,column=3,sticky="ns")
    horizontal=ttk.Scrollbar(box,orient="horizontal",command=listing.xview)
    horizontal.grid(row=6,column=0,columnspan=3,sticky="ew")
    listing.configure(yscrollcommand=bar.set,xscrollcommand=horizontal.set)
    result=[]
    cache=[]
    def clear(*args):
        cache.clear()
        listing.delete(*listing.get_children())
        proceed.state(["disabled"])
        status.set("按文件名自然排序。实际连接数不超过并发分块数。")
    def preview():
        clear()
        try:
            path,tags,name=[x.get() for x in fields]
            name=name.strip()
            path=path.strip().strip('"')
            if not path or not name: raise ValueError("请选择目录并填写频道名")
            folder=Path(path).absolute()
            batch=[(p,p.stat()) for p in files(folder)]
            if not batch: raise ValueError("该目录没有 MP4 文件")
            listing.column("caption",minwidth=250,width=420)
            from tkinter.font import nametofont
            font=nametofont("TkDefaultFont")
            for i,(p,st) in enumerate(batch,1):
                caption=caption_for(p,tags,append.get())
                for col,text in (("name",p.name),("caption",caption)):
                    needed=font.measure(text)+24
                    if needed>listing.column(col,"minwidth"):
                        listing.column(col,minwidth=needed,width=max(needed,listing.column(col,"width")))
                listing.insert("","end",values=(i,p.name,f"{st.st_size/1048576:.2f}",caption))
            cache.append((folder,tags,name,{p:(st.st_size,st.st_mtime_ns) for p,st in batch},append.get()))
            status.set(f"共 {len(batch)} 个 MP4，按上表顺序发送。登录后再跳过已完成项。")
            proceed.state(["!disabled"])
        except (OSError,ValueError) as ex:
            messagebox.showerror("无法预览",str(ex),parent=root)
    def accept():
        if not cache: return
        folder,tags,name,_,use_name=cache[0]
        prefs.write_text(json.dumps([str(folder),tags,name,use_name,int(workers.get()),int(connections.get())]),encoding="utf8")
        result.append((*cache[0],int(workers.get()),int(connections.get())))
        root.destroy()
    actions=ttk.Frame(box)
    actions.grid(row=7,column=0,columnspan=3,sticky="ew",pady=(14,0))
    ttk.Button(actions,text="预览顺序",command=preview).pack(side="left")
    proceed=ttk.Button(actions,text="下一步 · 在命令窗口确认",command=accept)
    proceed.pack(side="right")
    ttk.Button(actions,text="取消",command=root.destroy).pack(side="right",padx=8)
    for x in fields+[append]: x.trace_add("write",clear)
    clear()
    root.mainloop()
    return result[0] if result else None
