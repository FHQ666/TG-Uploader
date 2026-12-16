import unittest,sqlite3,tempfile,asyncio
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace as NS
import downloads as d
from telethon import types

class DownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(dir='.')
        self.addCleanup(t.cleanup)
        root=Path(t.name).resolve()
        self.root=root
        p=patch.object(d,'ROOT',root)
        p.start()
        self.addCleanup(p.stop)
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.manager=d.Downloads(self.db,lambda:None,True)
        self.plan=d.Plan(channel="sample",kinds=["video"],caption=True)

    def test_channels(self):
        c=types.Channel(id=1,title="x",photo=types.ChatPhotoEmpty(),date=None,broadcast=True)
        self.assertTrue(d.readable(c))
        for field in ['left','restricted','noforwards']:
            setattr(c,field,True)
            self.assertFalse(d.readable(c))
            setattr(c,field,False)
        c.broadcast=False
        self.assertFalse(d.readable(c))

    def test_paths(self):
        for path in ['../data','/etc','d/../abc']:
            with self.assertRaises(ValueError):d.folder(path)
        self.assertNotIn('/',d.clean('../../abc'))

    async def test_filters(self):
        self.plan.tag="absent"
        key=self.manager.add(self.plan)
        j=self.manager.jobs[key]
        await self.manager.run(j)
        self.assertEqual(j['done'],0)
        self.assertEqual(j['cursor'],3)
        self.plan.future=self.plan.watch=True
        j=self.manager.jobs[self.manager.add(self.plan)]
        await self.manager.run(j)
        self.assertEqual((j['status'],j['cursor']),('等待更新',3))

    async def test_resume(self):
        key=self.manager.add(self.plan)
        await self.manager.control(key,'start')
        await asyncio.sleep(.72)
        await self.manager.control(key,'pause')
        self.assertEqual(next(self.root.glob('*.part')).stat().st_size,d.CHUNK)
        again=d.Downloads(self.db,lambda:None,True)
        j=again.jobs[key]
        self.assertEqual(j['status'],'已暂停')
        async def fast(*a):pass
        with patch.object(d.asyncio,'sleep',fast):
            await again.run(j)
            self.assertEqual(j['done'],3,j)
            self.assertEqual(len(list(self.root.glob('*.txt'))),3)
            self.assertFalse(list(self.root.glob('*.part')))
            j2=again.jobs[again.add(self.plan)]
            await again.run(j2)
            self.assertEqual(j2['skip'],3)
            self.assertEqual(len(list(self.root.glob('*.mp4'))),3)

    async def test_telegram_iterator(self):
        m=NS(id=6,document=NS(id=123),media=object(),raw_text="abc")
        class It:
            async def __aiter__(self):
                yield b"abc"
            async def close(self):pass
        key=self.manager.add(self.plan)
        j=self.manager.jobs[key]
        self.manager.demo=False
        self.manager.engine=lambda:NS(sources={"sample":1},client=NS(iter_download=lambda *a,**k:It()))
        await self.manager.fetch(j,m,'.','foo.mp4',3)
        self.assertEqual((self.root/'foo.mp4').read_bytes(),b'abc')

    async def test_space(self):
        j=self.manager.jobs[self.manager.add(self.plan)]
        with patch.object(d.shutil,"disk_usage",return_value=NS(free=1)):
            await self.manager.run(j)
        self.assertEqual(j['status'],'已暂停')
        self.assertEqual(j['cursor'],0)

    async def test_protected_message(self):
        j=self.manager.jobs[self.manager.add(self.plan)]
        self.assertIsNone(d.details(j,NS(noforwards=True)))

    async def test_dual_mounts(self):
        a,b=self.root/'DiskA',self.root/'DiskB'
        a.mkdir()
        b.mkdir()
        with patch.object(d,'mounted_paths',return_value=[a,b]):
            with self.assertRaises(ValueError):
                d.destination('.')
            self.assertEqual(d.destination('DiskB/trips',True),b/'trips')
            self.assertEqual(d.destination('DiskA'),a)
            with self.assertRaises(ValueError):
                d.destination('other',True)
            self.assertEqual(len(d.volumes()),2)

