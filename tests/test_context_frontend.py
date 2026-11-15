from pathlib import Path
import shutil
import subprocess
import pytest


@pytest.mark.parametrize('scenario',['full','race','failure','new','busy','restore','history-controls','legacy-citations'])
def test_server_conversations_use_native_controller(scenario):
    node=shutil.which('node') or str(Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe')
    result=subprocess.run([node,'--experimental-vm-modules','tests/support/context_frontend_races.mjs',scenario],
        capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15)
    assert result.returncode==0,result.stdout+'\n'+result.stderr
    assert 'PASS '+scenario in result.stdout
