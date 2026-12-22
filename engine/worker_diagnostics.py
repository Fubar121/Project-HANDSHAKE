"""HS-037 isolated worker execution: no inherited MCP input or output pipes."""
import subprocess
import sys
import tempfile
import time
UIA_STAGES=("ENTRY","START","IMPORT","MODULE","CREATE","ROOT","CONDITION","FIND","PROPERTIES","DONE")
MAX_OUTPUT=32768
def last_stage(stderr):
    if not isinstance(stderr,bytes): return "NOT_STARTED"
    result="NOT_STARTED"
    for line in stderr[-4096:].splitlines():
        for name in UIA_STAGES:
            if line==("UIA_STAGE="+name).encode("ascii"): result=name
    return result
def stage_from_file(stream):
    stream.seek(0,2)
    stream.seek(max(0,stream.tell()-4096))
    return last_stage(stream.read(4096))
def run_bounded(args,worker,env,checkpoint,timeout,prefix):
    checkpoint()
    with tempfile.TemporaryFile(mode="w+b") as output, tempfile.TemporaryFile(mode="w+b") as diagnostics:
        try:
            proc=subprocess.Popen(args,shell=False,stdin=subprocess.DEVNULL,stdout=output,stderr=diagnostics,
                close_fds=True,cwd=str(worker.parent),env=env,
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except OSError:
            raise RuntimeError(prefix+" process creation failed.") from None
        started=time.monotonic()
        try:
            while True:
                checkpoint()
                if time.monotonic()-started>=timeout:
                    if proc.poll() is None: proc.kill()
                    proc.wait(timeout=5)
                    raise RuntimeError(prefix+" timed out. Stage: "+stage_from_file(diagnostics))
                try:
                    proc.wait(timeout=.2)
                    break
                except subprocess.TimeoutExpired: pass
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        checkpoint()
        stage=stage_from_file(diagnostics)
        output.seek(0,2)
        if proc.returncode!=0 or output.tell()>MAX_OUTPUT:
            raise RuntimeError(prefix+" unavailable. Stage: "+stage)
        output.seek(0)
        return output.read(MAX_OUTPUT+1)
def probe_python(worker,env,checkpoint):
    # Fixed local probe, no caller-provided command, UI access or information collection.
    code="import sys; print('UIA_STAGE=ENTRY',file=sys.stderr,flush=True); print('HS037_OK',flush=True)"
    data=run_bounded([sys.executable,"-I","-B","-c",code],worker,env,checkpoint,5,"Python startup probe")
    if data.strip()!=b"HS037_OK": raise RuntimeError("Python startup probe returned invalid response.")
