"""Connect to an existing local Ollama, or start an installed local server.

No installation, model pull, global setting change or process termination.
"""
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
import httpx
from app.config import settings

LOCK=threading.Lock()
OWNED_SERVER=None


def tags():
    try:
        with httpx.Client(timeout=2,trust_env=False,follow_redirects=False) as client:
            response=client.get(settings.ollama_url+'/api/tags');response.raise_for_status()
        models=response.json()['models']
        return models if isinstance(models,list) and all(isinstance(m,dict) for m in models) else None
    except (httpx.HTTPError,ValueError,KeyError,TypeError):return None


def listening():
    try:
        with socket.create_connection(('127.0.0.1',11434),timeout=.5):return True
    except OSError:return False


def ensure(timeout=20):
    global OWNED_SERVER
    with LOCK:
        available=tags()
        reused=available is not None
        if available is None:
            if not listening():
                candidates=[shutil.which('ollama'),str(Path(os.environ.get('LOCALAPPDATA',''))/'Programs/Ollama/ollama.exe')]
                executable=next((p for p in candidates if p and Path(p).is_file()),None)
                if not executable:raise ValueError('Ollama is not installed or reachable. Run the explicit local setup; no models were downloaded.')
                settings.data_dir.mkdir(parents=True,exist_ok=True)
                env=dict(os.environ,OLLAMA_HOST='127.0.0.1:11434')
                with (settings.data_dir/'ollama-autostart.log').open('ab') as output:
                    OWNED_SERVER=subprocess.Popen([executable,'serve'],stdin=subprocess.DEVNULL,stdout=output,stderr=output,
                        env=env,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            else:reused=True
            deadline=time.monotonic()+timeout
            while time.monotonic()<deadline:
                available=tags()
                if available is not None:break
                time.sleep(.2)
            if available is None:raise ValueError('Local Ollama did not become ready; inspect data/ollama-autostart.log. Saved results are retained.')
        names={m.get('name') for m in available}|{m.get('model') for m in available}
        required={settings.ollama_model,settings.verification_model}
        required.update(n for n in [settings.academic_writer_model,settings.scientific_critic_model,
            settings.academic_review_model,settings.academic_example_review_model,settings.language_verification_model] if n)
        missing=sorted(required-names)
        if missing:raise ValueError('Configured local models are missing: '+', '.join(missing)+'. Use the explicit setup script; runtime never downloads models.')
        return dict(ready=True,reused=reused,models=sorted(required))
