"""Process-local DLL discovery; never modifies Windows or the user's PATH."""
import os
import sys
from pathlib import Path

_handles = []


def configure_cuda():
    if os.name != 'nt':
        return []
    paths = [Path(sys.prefix) / 'Lib/site-packages/ctranslate2']
    configured = os.environ.get('CUDA_DLL_DIR', '')
    paths.extend(Path(p) for p in configured.split(os.pathsep) if p)
    local = os.environ.get('LOCALAPPDATA')
    if local:
        paths.append(Path(local) / 'Programs/Ollama/lib/ollama/cuda_v12')
    found = []
    for path in paths:
        if path.is_dir():
            _handles.append(os.add_dll_directory(str(path)))
            found.append(str(path))
    os.environ['PATH'] = os.pathsep.join(found + [os.environ.get('PATH', '')])
    return found
