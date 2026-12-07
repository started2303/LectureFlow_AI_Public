"""Verify actual cancellation followed by bounded idle backend shutdown."""
import os
import sys
import subprocess
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.desktop import Backend
from app.config import ROOT
from app import storage


def main():
    backend=Backend()
    if backend.ready():raise RuntimeError('This lifecycle check must own its backend; close an idle app first')
    report={}
    try:
        report['start']=backend.start()
        subprocess.run([sys.executable,str(ROOT/'scripts/verify_job_control_live.py'),'--asr','--llm'],check=True,timeout=240)
    finally:
        report['shutdown']=backend.close()
        storage.write_json(ROOT/'data/quality/v14/cancel-then-shutdown.json',report)
    assert report['shutdown']=='owned_backend_stopped',report
    print(report['shutdown'])


if __name__=='__main__':main()
