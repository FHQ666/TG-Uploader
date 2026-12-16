import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Record

from storage import scan
import storage
from queue_engine import Engine


class QueueTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(setattr,storage,'MEDIA',storage.MEDIA)
        storage.MEDIA=Path(self.temp.name).resolve()
        self.events, self.sent = [], []
        self.release = asyncio.Event()
        self.busy = 0
        self.peak = 0
        self.e = Engine(lambda *args:self.events.append(args),None)
        self.e.db = sqlite3.connect(":memory:")
        self.addCleanup(self.e.db.close)
        self.e.db.execute("CREATE TABLE uploads(k TEXT PRIMARY KEY,status TEXT NOT NULL)")
        self.e.defaults = {}
        self.e.workers = 2
        self.e.client = self
        self.e.uploader = self.part
        self.e.channels = {str(i):Record(name=f"test{i}",id=i,entity=i) for i in range(3)}

    async def iter_messages(self,entity,limit):
        for channel,name,size in getattr(self,"history",[]):
            if channel==entity:
                from telethon import types
                yield Record(document=Record(size=size,attributes=[types.DocumentAttributeFilename(name)]))

    async def part(self,req):
        self.busy += 1
        self.peak=max(self.peak,self.busy)
        try:
            await self.release.wait()
            return True
        finally:
            self.busy -= 1

    async def send_file(self,entity,handle,caption,**kwargs):
        self.sent.append((entity,handle.name,caption))
        return Record(id=len(self.sent),chat_id=entity,document=Record(size=4))

    def job(self,i,filenames=("10.mp4","2.mp4")):
        folder=Path(self.temp.name).absolute()/str(i)
        folder.mkdir()
        for name in filenames:
            (folder/name).write_bytes(b"test")
        return dict(folder=str(folder),name=f"test{i}",channel=str(i),prefix=f"#{i}",
                    append=True,files=scan(folder))

    async def until(self,condition):
        async with asyncio.timeout(5):
            while not condition():
                await asyncio.sleep(.01)

    async def test_parallel_and_order(self):
        for i in range(3):
            self.e.submit(i,self.job(i))
        await self.until(lambda:self.busy==2)
        self.release.set()
        await self.until(lambda:not self.e.running)
        self.assertEqual(self.peak,2)
        for i in range(3):
            self.assertEqual([m for m in self.sent if m[0]==i],
                [(i,"2.mp4",f"#{i} 2"),(i,"10.mp4",f"#{i} 10")])

    async def test_pause_resume_cancel(self):
        self.e.limit=1
        self.e.submit(0,self.job(0))
        self.e.submit(1,self.job(1))
        await self.until(lambda:self.busy==1)
        self.e.control(0,"pause")
        await self.until(lambda:1 in self.e.slots)
        self.e.control(1,"cancel")
        self.release.set()
        await asyncio.sleep(.3)
        self.assertEqual(self.sent,[])
        self.e.control(0,"resume")
        await self.until(lambda:not self.e.running)
        self.assertEqual([m[0] for m in self.sent],[0,0])

    async def test_duplicate_and_history(self):
        job=self.job(1,["x.mp4"])
        self.e.submit(0,job)
        self.e.submit(1,job)
        await self.until(lambda:1 not in self.e.running)
        self.assertTrue(any(e[:3]==("end",1,"失败") for e in self.events))
        self.release.set()
        await self.until(lambda:not self.e.running)
        self.e.submit(2,job)
        await self.until(lambda:not self.e.running)
        self.assertEqual(len(self.sent),1)

    async def test_change_after_preview(self):
        job=self.job(2)
        (Path(job["folder"])/"2.mp4").write_bytes(b"changed")
        self.e.submit(0,job)
        await self.until(lambda:not self.e.running)
        self.assertTrue(any(e[:3]==("end",0,"失败") for e in self.events))
        self.assertFalse(self.sent)

    async def test_remote_matches(self):
        job=self.job(1)
        self.history=[(1,"2.MP4",4),(1,"10.mp4",5),(2,"10.mp4",4)]
        self.release.set()
        result=await self.e.run(1,job)
        self.assertIn("频道 1",result)
        self.assertEqual(self.sent,[(1,"10.mp4","#1 10")])
        self.assertEqual(self.e.db.execute("select count(*) from uploads").fetchone()[0],1)
        job["dedup"]=False
        await self.e.run(1,job)
        self.assertEqual(len(self.sent),2)

    async def test_scan_failure(self):
        job=self.job(1)
        self.history=[("invalid",)]
        with self.assertRaisesRegex(ValueError,"频道查重未完成"):
            await self.e.run(1,job)
        self.assertFalse(self.sent)
        self.assertFalse(self.e.claims)

    async def test_folder_names(self):
        from naming import Naming
        for i in (0,1):
            j=self.job(i,("广告 007 旅行 @abc.mp4",))
            j["naming"]=Naming(enabled=bool(i),suffix="TEST",clean=True,remove="广告",links=True,number=bool(i)).model_dump()
            self.e.submit(i,j)
        self.release.set()
        await self.until(lambda:not self.e.running)
        self.assertEqual(sorted(self.sent),[(0,"007 旅行.mp4","#0 007 旅行"),(1,"007 TEST.mp4","#1 007")])
        self.assertTrue((storage.MEDIA/'0'/'广告 007 旅行 @abc.mp4').exists())

    async def test_name_validation(self):
        from naming import Naming,remote_name,caption_for,attributes_for,validate_names
        opts=Naming(enabled=True,suffix="Hello",clean=True,number=True).model_dump()
        p=Path('video（30）.mp4')
        self.assertEqual(remote_name(p,opts),'（30） Hello.mp4')
        self.assertEqual(caption_for(p,'#test',True,opts),'#test')
        self.assertEqual(attributes_for(p,opts)[0][0].file_name,'（30） Hello.mp4')
        with self.assertRaises(ValueError):
            validate_names([['1 a.mp4',1,1],['1 b.mp4',2,2]],opts)
        with self.assertRaises(ValueError):
            remote_name(Path('abc.mp4'),dict(opts,remove='abc'))

