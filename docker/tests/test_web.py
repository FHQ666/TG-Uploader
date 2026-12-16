import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import app
import storage


class WebTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name).resolve()
        self.media=base/"media"
        self.media.mkdir()
        self.data=base/"data"
        self.password="local-unit-test-only"
        for target, attr, value in [(storage,"MEDIA",self.media),(app,"MEDIA",self.media),
                                    (app,"DATA",self.data),(app,"DEMO",False)]:
            patcher=patch.object(target,attr,value)
            patcher.start()
            self.addCleanup(patcher.stop)
        env=patch.dict("os.environ",{"ADMIN_PASSWORD":self.password})
        env.start()
        self.addCleanup(env.stop)
        for title in ["2.mp4","10.mp4","VIDEO001.mp4"]:
            (self.media/title).write_bytes(b"file")
        self.payload=dict(rel="",channel="1",prefix="#weekend",append=True)
        self.headers={"X-Queue":"web"}

    def login(self,c):
        self.assertEqual(c.post("/api/login",headers=self.headers,json={"password":self.password}).status_code,200)

    def test_admin(self):
        with TestClient(app.app) as c:
            self.assertEqual(c.get("/api/state").status_code,401)
            self.login(c)
            self.assertEqual(c.get("/api/state").status_code,200)
            self.assertEqual(c.get("/api/folders",params={"rel":"../data"}).status_code,400)
            self.assertEqual(c.post("/api/logout").status_code,403)
            c.post("/api/logout",headers=self.headers)
            self.assertEqual(c.get("/api/state").status_code,401)

    def test_persist(self):
        with TestClient(app.app) as c:
            self.login(c)
            app.channels.update({"1":"模拟频道"})
            r=c.post("/api/preview",headers=self.headers,json=self.payload).json()
            self.assertEqual(r["files"][0][0],"2.mp4")
            self.assertEqual(r["files"][-1][-1],"#weekend")
            self.payload["revision"]=r["revision"]
            self.assertEqual(c.post("/api/jobs",headers=self.headers,json=self.payload).status_code,200)
            (self.media/"new.mp4").write_bytes(b"new")
            self.assertEqual(c.post("/api/jobs",headers=self.headers,json=self.payload).status_code,400)
        with TestClient(app.app) as c:
            self.login(c)
            row=c.get("/api/state").json()["jobs"][0]
            self.assertEqual((row["status"],row["count"]),("待上传",3))

    def test_watch_and_categories(self):
        with TestClient(app.app) as c:
            self.login(c)
            app.channels["1"]="私人"
            def send(path,body):
                return c.post("/api/"+path,headers=self.headers,json=body).raise_for_status().json()
            group=send("groups",dict(name="试验"))
            send("groups",dict(key=group,name="新版"))
            sub=self.media/"sub"
            sub.mkdir()
            for rel in ("","sub"):
                send("rules",dict(self.payload,rel=rel,group=group,enabled=True))
            send("rules",dict(channel="",rel="sub",enabled=False))
            def tick():
                for k,v in app.library["rules"].items():
                    c.portal.call(app.poll_rule,k,v)
            tick()
            (sub/"skip.mp4").write_bytes(b"x")
            (self.media/"empty.mp4").touch()
            video=self.media/"new.mp4"
            video.write_bytes(b"a")
            tick()
            video.write_bytes(b"ab")
            tick()
            self.assertFalse(app.jobs)
            tick()
            tick()
            self.assertEqual(len(app.jobs),1)
            j=next(iter(app.jobs.values()))
            self.assertEqual((j["files"][0][0],len(j["files"]),j["group"]),("new.mp4",1,group))
            self.assertFalse(app.engine.running)
            send("groups",dict(key=group,remove=True))
            self.assertEqual(j["group"],"")
        with TestClient(app.app) as c:
            self.login(c)
            app.channels["1"]="私人"
            tick()
            tick()
            self.assertEqual(len(app.jobs),1)
            self.assertTrue(app.library["rules"]["."]["enabled"])
            self.assertFalse(app.library["rules"]["sub"]["enabled"])

    def test_proxy_default_and_switch(self):
        with patch.dict("os.environ",{"TG_SOCKS_HOST":"192.0.2.1","TG_SOCKS_PORT":"1080"}),TestClient(app.app) as c:
            self.login(c)
            s=c.get("/api/state").json()
            self.assertTrue(s['proxyAvailable'])
            self.assertFalse(s['config']['viaProxy'])
            base=s['config']
            base['viaProxy']=True
            self.assertEqual(c.post('/api/settings',headers=self.headers,json=base).status_code,200)
            self.assertEqual(app.egress.client_proxy(True),('socks5','192.0.2.1',1080,True))
            base["viaProxy"]=False
            with patch.dict(app.connection,{"phase":"已连接"}):
                self.assertEqual(c.post('/api/settings',headers=self.headers,json=base).status_code,400)
            self.assertEqual(c.post('/api/settings',headers=self.headers,json=base).status_code,200)
            self.assertIsNone(app.egress.client_proxy(False))

