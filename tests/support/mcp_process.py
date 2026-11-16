"""Real isolated official-SDK subprocesses, owned and cleaned by each test."""
from contextlib import contextmanager
from pathlib import Path
import os
import socket
import subprocess
import sys
import time

import httpx


@contextmanager
def mcp_process(module,log_dir,*,port=None,extra_args=()):
    if port is None:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    path=Path(log_dir);path.mkdir(parents=True,exist_ok=True)
    log=(path/(module.rsplit('.',1)[-1]+'-'+str(port)+'.log')).open('ab')
    process=subprocess.Popen([sys.executable,'-m',module,'--port',str(port),*extra_args],
        stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    url=f'http://127.0.0.1:{port}/mcp'
    try:
        deadline=time.monotonic()+15
        with httpx.Client(timeout=.5,trust_env=False) as client:
            while time.monotonic()<deadline:
                if process.poll() is not None:raise AssertionError(f'MCP server exited {process.returncode}; {log.name}')
                try:
                    response=client.get(url)
                    if response.status_code in (400,405,406):break
                except httpx.TransportError:pass
                time.sleep(.05)
            else:raise AssertionError('MCP server readiness timed out')
        yield url,process.pid
    finally:
        if process.poll() is None:
            if os.name=='nt':
                subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,check=False)
            else:process.terminate()
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
        log.close()
