"""Own the isolated HTTP server for the whole browser test, then stop it."""
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
os.environ.pop('SSLKEYLOGFILE', None)
import httpx


def protected():
    path = ROOT/'data/quality/v163-performance-evidence-20261121/protected-sha256.json'
    hashes = json.loads(path.read_text(encoding='utf-8'))
    changed = [name for name, digest in hashes.items()
               if not (ROOT/name).is_file() or hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != digest]
    if changed: raise RuntimeError(f'Protected files differ: {changed}')
    return len(hashes)


if __name__ == '__main__':
    count = protected()
    with socket.socket() as check:
        if check.connect_ex(('127.0.0.1', 8000)) == 0:
            raise SystemExit('Port 8000 is occupied. Refusing to replace an existing server.')
    output = ROOT/'.runtime/extension-integration'
    if not (output/'jobs.sqlite3').is_file():
        subprocess.run([sys.executable, str(ROOT/'scripts/prepare_extension_check.py')], check=True, cwd=ROOT)
    v2 = '--v2' in sys.argv
    test_env = {**os.environ, 'LECTUREFLOW_EXTENSION_TEST_DATA': str(output)}
    if v2:
        output = ROOT/'.runtime/extension-v2'
        output.mkdir(parents=True, exist_ok=True)
        test_env['LECTUREFLOW_EXTENSION_TEST_DATA'] = tempfile.mkdtemp(prefix='new-jobs-', dir=output)
    with (output/'test-server.log').open('w', encoding='utf-8') as log:
        server = subprocess.Popen([sys.executable, str(ROOT/'scripts/extension_check_server.py')], cwd=ROOT,
                                  env=test_env, stdout=log, stderr=log,
                                  creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        try:
            for attempt in range(100):
                if server.poll() is not None: raise RuntimeError('Test backend exited. See test-server.log.')
                try:
                    r = httpx.get('http://127.0.0.1:8000/api/extension/test-evidence', headers={'X-LectureFlow-Extension':'1'}, timeout=1)
                    if r.status_code == 200: break
                except httpx.HTTPError: pass
                time.sleep(.2)
            else: raise RuntimeError('Test backend readiness timed out')
            browser_script='test_extension_v2.cjs' if v2 else 'test_extension_integration.cjs'
            result = subprocess.run(['node', str(ROOT/'scripts'/browser_script)], cwd=ROOT, timeout=600)
            if result.returncode: raise SystemExit(result.returncode)
        finally:
            server.terminate()
            try: server.wait(timeout=10)
            except subprocess.TimeoutExpired: server.kill(); server.wait()
            report = dict(protected_artifacts=protected(), changed=0, inference=False, test_backend_stopped=server.poll() is not None)
            (output/'protected-check.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
            print(json.dumps(report))
