import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from telethon import TelegramClient, types
from naming import attributes_for, caption_for, remote_name
from transfer import upload_parts, Progress, MIB
from upload import mark, plan, identity


class NamingTest(unittest.IsolatedAsyncioTestCase):
    def test_prefix(self):
        for name in ("Video_1.mp4","VIDEO2.MP4","video abc.mp4"):
            p=Path(name)
            self.assertEqual(caption_for(p,"#旅行",True),"#旅行")
            self.assertEqual(caption_for(p,"",True),"")
        self.assertEqual(caption_for(Path("A.2.mp4"),"#旅行",True),"#旅行 A.2")
        self.assertEqual(caption_for(Path("A.2.mp4"),"",False),"")
        self.assertEqual(remote_name(Path("A.mp4")),"A.mp4")

    def test_resume(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            p=Path(tmp)/"video_2.mp4"
            p.write_bytes(b"same")
            db=sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            db.execute("CREATE TABLE uploads(k TEXT PRIMARY KEY,status TEXT NOT NULL)")
            key=identity(1,p,"#a video_2")
            mark(db,key,"pending")
            self.assertTrue(plan(db,1,p.parent,"#a",None,True)[0][2])
            mark(db,key,567)
            self.assertFalse(plan(db,1,p.parent,"#a",None,True))
            self.assertEqual(len(plan(db,1,p.parent,"#b",None,True)),1)

    async def test_final_telegram_metadata(self):
        c=TelegramClient(None,1,"offline")
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            p=Path(tmp)/"video_test.MP4"
            for size in (123,10*MIB+1):
                p.write_bytes(bytes(size))
                st=p.stat()
                async def part(request):
                    self.assertTrue(p.exists())
                    return True
                handle=await upload_parts(part,p,size,4,Progress(size))
                attrs,mime=attributes_for(p)
                _,media,_=await c._file_to_media(handle,attributes=attrs,mime_type=mime,
                                                supports_streaming=True)
                self.assertEqual(handle.name,"video_test.MP4")
                self.assertEqual([a.file_name for a in media.attributes
                                  if isinstance(a,types.DocumentAttributeFilename)],[handle.name])
                self.assertEqual(list(p.parent.iterdir()),[p])
                self.assertEqual(p.stat().st_mtime_ns,st.st_mtime_ns)

class DirectoryRules(unittest.TestCase):
    def test_isolation(self):
        from naming import Naming, validate_names
        p=Path('012 ads @old.mp4')
        a=Naming(enabled=True,suffix='Archive',clean=True,remove='ads',links=True).model_dump()
        b=Naming(enabled=False).model_dump()
        self.assertEqual(remote_name(p,a),'012 Archive.mp4')
        self.assertEqual(caption_for(p,'#tag',True,a),'#tag 012')
        self.assertEqual(remote_name(p,b),p.name)
        with self.assertRaises(ValueError):
            validate_names([(p.name,2,1),('012.mp4',3,2)],a)
