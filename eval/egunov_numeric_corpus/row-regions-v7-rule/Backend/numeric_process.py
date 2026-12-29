"""Bounded console capture for whole learner programs, using runner limits."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
from .benchmarker import BenchmarkError

def bounded_run(engine, command, *, cwd: Path, timeout: int, memory_limit: int | None, max_output_bytes=16*1024*1024):
    environment={"PATH":os.getenv("PATH","/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),
                 "HOME":str(cwd),"TMPDIR":str(cwd),"LANG":"C.UTF-8","LC_ALL":"C.UTF-8",
                 "ASAN_OPTIONS":"detect_leaks=0:abort_on_error=1","UBSAN_OPTIONS":"print_stacktrace=1:halt_on_error=1"}
    configure=engine._preexec(memory_limit=memory_limit,cpu_limit=timeout) if os.name=="posix" else None
    # Existing RLIMIT_FSIZE limits regular-file output even while a broken
    # learner program writes continuously. communicate() never accumulates it
    # unboundedly in the trusted orchestration process.
    with tempfile.TemporaryFile(dir=cwd) as out,tempfile.TemporaryFile(dir=cwd) as err:
        process=subprocess.Popen(command,cwd=cwd,env=environment,stdin=subprocess.DEVNULL,stdout=out,stderr=err,preexec_fn=configure,
                                 creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name=="nt" else 0)
        try:process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            if os.name=="posix":os.killpg(process.pid,signal.SIGKILL)
            else:process.kill()
            process.wait();raise BenchmarkError(f"process exceeded the {timeout}s timeout") from exc
        sizes=[os.fstat(stream.fileno()).st_size for stream in (out,err)]
        if max(sizes)>max_output_bytes:raise BenchmarkError("program console output exceeded the observation limit")
        out.seek(0);err.seek(0)
        return subprocess.CompletedProcess(command,process.returncode,
                    stdout=out.read().decode("utf-8",errors="replace"),stderr=err.read().decode("utf-8",errors="replace"))
