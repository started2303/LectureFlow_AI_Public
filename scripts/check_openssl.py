"""Reproduce the native Windows keylog crash without printing its path/data."""
import json
import os
from pathlib import Path
import subprocess
import sys


if __name__=='__main__':
    cases={}
    for name,code in {
        'inherited':'import httpx; c=httpx.Client(trust_env=False); print("ready")',
        'app_initialized':'import app; import httpx; c=httpx.Client(trust_env=False); print("ready")',
    }.items():
        result=subprocess.run([sys.executable,'-c',code],capture_output=True,timeout=15)
        cases[name]=dict(returncode=result.returncode,stdout=result.stdout.decode(errors='replace').strip(),
                         stderr=result.stderr.decode(errors='replace').strip())
    report=dict(keylog_inherited=bool(os.environ.get('SSLKEYLOGFILE')),cases=cases)
    path=Path('data/quality/openssl-probe.json');path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))
