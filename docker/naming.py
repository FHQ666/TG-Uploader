"""Shared rules for Telegram filenames, captions and older history entries."""
import json
from telethon import types, utils

SUFFIX = ""


import re
from pathlib import Path

from pydantic import BaseModel,Field,model_validator


class Naming(BaseModel):
    enabled:bool=False
    suffix:str=Field(default=SUFFIX.strip(),max_length=80)
    clean:bool=False
    remove:str=Field(default="",max_length=1024)
    links:bool=False
    number:bool=False

    @model_validator(mode="after")
    def validate_suffix(self):
        self.suffix=self.suffix.strip()
        if self.enabled and not self.suffix:
            raise ValueError("填写后缀或关闭追加")
        if re.search(r'[\x00-\x1f\\/:*?"<>|]',self.suffix):
            raise ValueError("后缀包含非法字符")
        return self


def policy(job):
    return job.get("naming") or Naming().model_dump()


def cleaned(path,opts):
    stem=path.stem
    if not opts.get("clean"):
        return stem
    for token in opts.get("remove","").splitlines():
        if token.strip():
            stem=stem.replace(token.strip(),"")
    if opts.get("links"):
        stem=re.sub(r'(?:https?://|www\.|t\.me/|t\.me\\)[^\s【】（）()\[\]]+|@[A-Za-z0-9_]+',' ',stem,flags=re.I)
    stem=" ".join(stem.split()).strip(" ._-")
    if opts.get("number"):
        m=re.match(r'^\d+',stem) or re.search(r'[（(](\d+)[）)]',stem)
        if m:
            stem=m.group(0)
    if not stem:
        raise ValueError(f"清理后文件名为空，请调整规则：{path.name}")
    return stem


def remote_name(path,opts=None):
    opts=opts or policy({})
    stem=cleaned(path,opts)
    tail=" "+opts["suffix"] if opts["enabled"] else ""
    if tail and not stem.endswith(tail) and stem!=tail.strip():
        stem+=tail
    return stem+path.suffix


def validate_names(rows,opts):
    used=set()
    for name,_,_ in rows:
        result=remote_name(Path(name),opts).casefold()
        if result in used:
            raise ValueError(f"处理后出现同名文件，请调整清理规则：{name}")
        used.add(result)


def attributes_for(path,opts=None):
    filename = types.DocumentAttributeFilename(remote_name(path,opts))
    return utils.get_attributes(str(path), attributes=[filename], supports_streaming=True)


def joined(path, prefix):
    separator = " " if prefix and not prefix[-1].isspace() else ""
    return prefix + separator + path.stem


def caption_for(path, prefix, append,opts=None):
    if not append or path.stem.casefold().startswith("video"):
        return prefix
    stem=cleaned(path,opts or {})
    if stem.casefold().startswith("video"):
        return prefix
    return prefix+(" " if prefix and not prefix[-1].isspace() else "")+stem


def history_row(db, key, path, prefix, append):
    lookup = "SELECT status FROM uploads WHERE k=?"
    row = db.execute(lookup, (key,)).fetchone()
    # Resuming an existing batch must also recognize its old auto-generated caption.
    if row is None and append and path.stem.casefold().startswith("video"):
        previous = json.loads(key)
        previous[-1] = joined(path, prefix)
        row = db.execute(lookup, (json.dumps(previous),)).fetchone()
    return row
