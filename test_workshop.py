"""Offline pure-Python unit tests; no live tunnel, no real local grant, no Windows GUI."""
import contextlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent/"engine"))
import developer_mode as dm


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        for name in ("config","development","workshop-private/jobs","workshop-private/backups","logs"):
            (self.root/name).mkdir(parents=True)
        (self.root/"config/developer.disabled").touch()
        self.mutex=threading.RLock()
        self.w=dm.Workshop(self.root,lock_factory=lambda:self.mutex)

    def enable(self, mode="develop"):
        return self.w.local_enable(mode)

    def write(self,path="hello.py",text="print('Hello Jay')\n"):
        return self.w.write(path,text,"NEW")

    def test_default_stop(self):
        self.assertFalse(self.w.status()["enabled"])
        with self.assertRaisesRegex(RuntimeError,"Developer Mode disabled"):
            self.w.write("hello.py","x","NEW")
        self.assertFalse((self.w.workspace/"hello.py").exists())

    def test_observe_and_stop(self):
        self.enable()
        self.write()
        self.enable("observe")
        self.assertIn("Hello Jay",self.w.read("hello.py")["text"])
        with self.assertRaises(RuntimeError): self.w.write("b.py","x","NEW")
        self.w.local_stop()
        with self.assertRaises(RuntimeError): self.w.list()

    def test_expiry_and_revocation(self):
        g=self.enable()
        self.enable()
        with self.assertRaisesRegex(RuntimeError,"changed"):
            self.w.require("develop",g["epoch"])
        with patch.object(dm.time,"time",return_value=time.time()+901):
            self.assertFalse(self.w.status()["enabled"])

    def test_nested_write_and_exact_readback(self):
        self.enable()
        r=self.write("demo/main.py","héllo = 'Jay'\r\n")
        self.assertTrue(r["verified"])
        self.assertEqual(r["sha256"],self.w.read("demo/main.py")["sha256"])
        self.assertEqual(self.w.read("demo/main.py")["text"],"héllo = 'Jay'\r\n")
        self.assertIn("demo/main.py",[e["path"] for e in self.w.list(recursive=True)["entries"]])

    def test_hash_conflict_patch_restore(self):
        self.enable()
        a=self.write(text="x = 1\n")
        with self.assertRaisesRegex(RuntimeError,"changed"):
            self.w.write("hello.py","x = 2","NEW")
        with self.assertRaisesRegex(RuntimeError,"exactly once"):
            self.w.patch("hello.py","missing","2",a["sha256"])
        b=self.w.patch("hello.py","1","2",a["sha256"])
        self.assertEqual("x = 2\n",self.w.read("hello.py")["text"])
        self.assertIsNotNone(b["backup_id"])
        with self.assertRaisesRegex(RuntimeError,"changed"):
            self.w.restore("hello.py",b["backup_id"],a["sha256"])
        c=self.w.restore("hello.py",b["backup_id"],b["sha256"])
        self.assertEqual(c["sha256"],a["sha256"])
        self.assertEqual("x = 1\n",self.w.read("hello.py")["text"])

    def test_path_rejections(self):
        self.enable()
        for path in ("../escape.py","/abs.py","C:/abs.py","foo\\bar.py","foo//bar.py",
                     "CON.py","COM1 .py","LPT9.txt","foo.py:stream","secret.py",".env",
                     "foo.exe","a/../b.py","a./b.py","a /b.py","credentials/data.py"):
            with self.subTest(path=path):
                with self.assertRaises(RuntimeError): self.write(path)

    def test_links(self):
        self.enable()
        outside=self.root/"outside.py"
        outside.write_text("outside")
        hard=self.w.workspace/"hard.py"
        try: os.link(outside,hard)
        except OSError: self.skipTest("Filesystem does not support hard links")
        with self.assertRaises(RuntimeError): self.w.read("hard.py")
        try: (self.w.workspace/"symbol.py").symlink_to(outside)
        except (OSError,NotImplementedError): return
        with self.assertRaises(RuntimeError): self.w.read("symbol.py")
        self.assertNotIn("hard.py",[e["path"] for e in self.w.list()["entries"]])

    def test_symlink_directory(self):
        self.enable()
        outside=self.root/"outside"
        outside.mkdir()
        try: (self.w.workspace/"alias").symlink_to(outside,target_is_directory=True)
        except (OSError,NotImplementedError): self.skipTest("Symlink privilege not available")
        with self.assertRaises(RuntimeError): self.write("alias/escape.py")
        self.assertFalse((outside/"escape.py").exists())

    def test_size_and_control_limits(self):
        self.enable()
        with self.assertRaises(RuntimeError): self.write(text="x"*(dm.MAX_FILE+1))
        with self.assertRaises(RuntimeError): self.write(text="x\x00y")

    def test_search_and_nonexecuting_syntax(self):
        self.enable()
        r=self.write(text="raise Exception('never run during compile')\n")
        self.assertTrue(self.w.syntax("hello.py")["ok"])
        self.assertEqual(self.w.search("never run")["matches"][0]["line"],1)
        self.w.write("hello.py","def missing(\n",r["sha256"])
        self.assertFalse(self.w.syntax("hello.py")["ok"])

    def test_delay_validation(self):
        self.assertEqual(self.w.delay(),5)
        self.w.local_delay(0)
        self.assertEqual(self.w.delay(),0)
        with self.assertRaises(RuntimeError): self.w.local_delay(31)
        with self.assertRaises(RuntimeError): self.w.local_delay(True)

    def test_queued_source_immutable(self):
        self.enable()
        r=self.write()
        q=self.w.queue("hello.py",[])
        self.w.write("hello.py","print('new')\n",r["sha256"])
        record=self.w._load_job(q["job_id"])
        self.assertIn("Hello Jay",record["snapshot"]["sources"]["hello.py"])
        self.assertNotIn("new",record["snapshot"]["sources"]["hello.py"])
        self.assertEqual(self.w.job_status(q["job_id"])["status"],"PENDING_LOCAL_REVIEW")
        self.enable()
        self.assertEqual(self.w.job_status(q["job_id"])["status"],"EXPIRED")

    def test_job_tamper_and_invalid_files(self):
        self.enable()
        self.write()
        with self.assertRaises(RuntimeError): self.w.queue("hello.py",["HELLO.py"])
        with self.assertRaises(RuntimeError): self.w.queue("hello.py",["no.txt"])
        q=self.w.queue("hello.py",[])
        p=self.w._job_path(q["job_id"])
        job=json.loads(p.read_bytes())
        job["snapshot"]["sources"]["hello.py"]="print('tampered')"
        p.write_bytes(dm.dump(job))
        with self.assertRaisesRegex(RuntimeError,"integrity"):
            self.w.job_status(q["job_id"])

    def test_review_reject_and_single_use_mock(self):
        self.enable()
        self.w.local_delay(0)
        self.write()
        denied=self.w.queue("hello.py",[])
        with patch("builtins.input",return_value="no"),patch.object(dm,"run_reviewed") as runner:
            self.w.review(denied["job_id"])
            runner.assert_not_called()
        self.assertEqual(self.w.job_status(denied["job_id"])["status"],"REJECTED")
        approved=self.w.queue("hello.py",[])
        with patch("builtins.input",return_value="RUN "+approved["sha256"][:12]),patch.object(dm,"run_reviewed",return_value={"exit_code":0,"stopped":False,"output":"mocked"}) as runner:
            self.w.review(approved["job_id"])
            runner.assert_called_once()
            with self.assertRaises(RuntimeError): self.w.review(approved["job_id"])
        self.assertEqual(self.w.job_status(approved["job_id"])["status"],"COMPLETED")

    def test_job_delay_revoked(self):
        self.enable()
        self.w.local_delay(1)
        self.write()
        approved=self.w.queue("hello.py",[])
        real_require=self.w.require
        def mock_require(mode="observe",epoch=None):
            if epoch and self.w._load_job(approved["job_id"])["status"]=="RUNNING":
                raise RuntimeError("revoked")
            return real_require(mode,epoch)
        with patch("builtins.input",return_value="RUN "+approved["sha256"][:12]),patch.object(self.w,"require",side_effect=mock_require),patch.object(dm,"run_reviewed") as runner:
            self.w.review(approved["job_id"])
            runner.assert_not_called()

    def test_worker_gate(self):
        # Synthetic program, no Windows job/remote subprocess tested here.
        p=self.w.workspace/"gate_test.py"
        p.write_text("print('HS024_GATE_OK')\n",encoding="utf-8")
        worker=Path(dm.__file__).with_name("review_worker.py")
        cmd=[sys.executable,"-I","-B",str(worker),str(self.w.workspace),str(p)]
        result=subprocess.run(cmd,input=b"DENY\n",stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=10)
        self.assertNotIn(b"HS024_GATE_OK", result.stdout)
        result=subprocess.run(cmd,input=b"RUN\n",stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=10)
        self.assertEqual(result.returncode,0)
        self.assertIn(b"HS024_GATE_OK",result.stdout)

    @unittest.skipUnless(os.name=="nt","Windows job-object verification runs on target PC")
    def test_windows_job_runner(self):
        self.enable()
        self.write(text="print('HS024_WINDOWS_RUNNER_OK')\n")
        queued=self.w.queue("hello.py",[])
        record=self.w._load_job(queued["job_id"])
        # This is a fixed synthetic test in the offline test workspace.
        result=dm.run_reviewed(self.w,record)
        self.assertEqual(result["exit_code"],0,result)
        self.assertFalse(result["stopped"])
        self.assertIn("HS024_WINDOWS_RUNNER_OK",result["output"])
        r=self.w.read("hello.py")
        self.w.write("hello.py","import time\ntime.sleep(15)\n",r["sha256"])
        queued=self.w.queue("hello.py",[])
        record=self.w._load_job(queued["job_id"])
        timer=threading.Timer(2,self.w.local_stop)
        timer.start()
        try:
            stopped=dm.run_reviewed(self.w,record)
            self.assertTrue(stopped["stopped"],stopped)
        finally:
            timer.cancel()
            timer.join()

    def test_tool_registration(self):
        registered={}
        class Dummy:
            def tool(self):
                def decorator(fn):
                    registered[fn.__name__]=fn
                    return fn
                return decorator
        dm.register(Dummy(),self.w)
        self.assertEqual(len(registered),15)
        self.assertFalse(registered["developer_status"]()["enabled"])
        with self.assertRaises(RuntimeError): registered["developer_list"]()
        self.enable()
        self.assertTrue(registered["developer_write"]("hello.py","print(42)","NEW")["verified"])
        audit=registered["developer_audit"]()["events"]
        self.assertTrue(any(x["tool"]=="workshop:tool_refused" for x in audit))


if __name__=="__main__":
    unittest.main(verbosity=2)
