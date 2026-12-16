import json
import os
import re
from pathlib import Path

DATA = Path(os.getenv("DATA_DIR","/data")).resolve()
MEDIA = Path(os.getenv("MEDIA_DIR","/media")).resolve()


def check_file(p):
    if not p.is_relative_to(MEDIA) or p.resolve() != p or not p.is_file():
        raise ValueError("源文件已移动或不是挂载目录内的普通文件")


def directory(rel):
    raw = Path(rel or ".")
    if raw.anchor or ".." in raw.parts or "\x00" in rel:
        raise ValueError("目录超出挂载范围")
    p = MEDIA / raw
    if not p.is_relative_to(MEDIA) or p.resolve()!=p or not p.is_dir():
        raise ValueError("目录不可用，请检查只读挂载")
    return p


def natural(p):
    return ([int(x) if x.isdecimal() else x for x in re.split(r"(\d+)",p.name.casefold())],p.name)


def scan(folder, allow_empty=False):
    rows=[]
    for p in sorted(folder.iterdir(),key=natural):
        if p.is_symlink() or p.suffix.lower()!=".mp4" or not p.is_file():
            continue
        st=p.stat()
        if not st.st_size:
            if allow_empty:
                continue
            raise ValueError(f"{p.name} 是空文件")
        rows.append([p.name,st.st_size,st.st_mtime_ns])
    if not rows and not allow_empty:
        raise ValueError("当前目录没有 MP4 文件")
    return rows


def identity(channel,p,caption):
    check_file(p)
    st=p.stat()
    return json.dumps([channel,str(p.absolute()),st.st_size,st.st_mtime_ns,caption])


def mark(db,key,value):
    with db:
        db.execute("INSERT OR REPLACE INTO uploads VALUES (?,?)",(key,str(value)))
