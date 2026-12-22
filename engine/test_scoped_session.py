import tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
from developer_mode import Workshop,register
import developer_mode as dm
class Registry:
    def __init__(self): self.tools={}
    def tool(self):
        def add(fn):
            self.tools[fn.__name__]=fn
            return fn
        return add
class SessionTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(d.cleanup)
        root=Path(d.name)
        for n in ("config","development","workshop-private/jobs","workshop-private/backups","logs"):
            (root/n).mkdir(parents=True)
        (root/"config/developer.disabled").touch()
        lock=threading.RLock()
        self.w=Workshop(root,lock_factory=lambda:lock)
        self.w.local_enable("develop")
        self.w.write("alpha/a.py","x = 1\n","NEW")
        self.w.write("alpha2/b.py","x = 2\n","NEW")
    def test_duration(self):
        with self.assertRaises(RuntimeError): self.w.local_enable("develop","",120)
        with self.assertRaises(RuntimeError): self.w.local_enable("develop","missing",60)
        g=self.w.local_enable("develop","alpha",120)
        with patch.object(dm.time,"time",return_value=g["issued"]+7199):
            self.assertTrue(self.w.status()["enabled"])
        with patch.object(dm.time,"time",return_value=g["expires"]):
            self.assertFalse(self.w.status()["enabled"])
    def test_scope(self):
        self.w.local_enable("develop","alpha",60)
        for op in (lambda:self.w.read("alpha2/b.py"),lambda:self.w.write("other/c.py","x","NEW"),
                   lambda:self.w.list("alpha2"),lambda:self.w.preflight_python("alpha2/b.py",[])):
            with self.assertRaises(RuntimeError): op()
        self.assertEqual([e["path"] for e in self.w.list()["entries"]],["alpha/a.py"])
        r=Registry();register(r,self.w)
        m=r.tools["developer_project_manifest"]()
        self.assertEqual(m["root"],"alpha")
        self.assertEqual(r.tools["developer_project_compare"]("",m["files"])["unchanged"],1)
    def test_revocation(self):
        old=self.w.queue("alpha2/b.py",[])
        self.w.local_enable("develop","alpha",30)
        with self.assertRaises(RuntimeError): self.w.job_status(old["job_id"])
        self.assertFalse(any(e.get("path")=="alpha2/b.py" for e in self.w.recent()["events"]))
        q=self.w.queue("alpha/a.py",[])
        self.assertEqual(self.w.job_status(q["job_id"])["status"],"PENDING_LOCAL_REVIEW")
        self.w.local_enable("observe","alpha",60)
        with self.assertRaises(RuntimeError): self.w.queue("alpha/a.py",[])
        self.w.local_stop()
        with self.assertRaises(RuntimeError): self.w.read("alpha/a.py")
if __name__=="__main__": unittest.main(verbosity=2)
