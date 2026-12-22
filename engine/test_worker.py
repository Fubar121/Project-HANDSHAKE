"""HS-037 isolated worker regression; no real desktop observation or input."""
import os,sys,unittest,time
from pathlib import Path
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root))
from worker_diagnostics import run_bounded,probe_python,last_stage
ENV={k:v for k,v in os.environ.items() if k.upper() in
    {"SYSTEMROOT","WINDIR","SYSTEMDRIVE","USERPROFILE","LOCALAPPDATA",
     "APPDATA","TEMP","TMP","PROGRAMDATA","PROGRAMFILES","PROGRAMFILES(X86)"}}
ENV["PATH"]=str(Path(os.environ["SystemRoot"])/"System32")
def run(code,timeout=3,checkpoint=lambda:None):
    return run_bounded([sys.executable,"-I","-B","-c",code],root/"test_worker.py",ENV,checkpoint,timeout,"Test worker")
class WorkerTests(unittest.TestCase):
    def test_stdin_closed(self):
        self.assertEqual(run("import sys; print('EOF' if sys.stdin.read()=='' else 'UNEXPECTED')").strip(),b"EOF")
    def test_success(self):
        self.assertEqual(run("print('OK')").strip(),b"OK")
    def test_probe(self):
        probe_python(root/"test_worker.py",ENV,lambda:None)
    def test_timeout(self):
        with self.assertRaisesRegex(RuntimeError,r"timed out. Stage: FIND$"):
            run("import sys,time; print('UIA_STAGE=FIND',file=sys.stderr,flush=True); time.sleep(15)",2)
    def test_failure_sanitized(self):
        with self.assertRaisesRegex(RuntimeError,r"unavailable. Stage: ENTRY$"):
            run("import sys; print('UIA_STAGE=ENTRY',file=sys.stderr); print('PRIVATE',file=sys.stderr); sys.exit(3)")
    def test_oversized_output(self):
        with self.assertRaisesRegex(RuntimeError,"unavailable"):
            run("print('x'*32769)")
    def test_revocation(self):
        calls=0
        def checkpoint():
            nonlocal calls
            calls+=1
            if calls>2: raise RuntimeError("revoked")
        started=time.monotonic()
        with self.assertRaisesRegex(RuntimeError,"revoked"):
            run("import time; time.sleep(15)",5,checkpoint)
        self.assertLess(time.monotonic()-started,5)
    def test_worker_entry(self):
        for name in ("desktop_controls_worker.py","calculator_uia_worker.py"):
            p=root/name
            with self.assertRaisesRegex(RuntimeError,r"unavailable. Stage: ENTRY$"):
                run_bounded([sys.executable,"-I","-B",str(p)],p,ENV,lambda:None,3,"Worker")
if __name__=="__main__":
    print("HS-037 | isolated worker regression",flush=True)
    for p in (root).glob("*.py"): compile(p.read_bytes(),p.name,"exec")
    unittest.main(verbosity=2)
