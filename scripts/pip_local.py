r"""Run this venv's pip without the injected Windows TLS keylog crash.

Usage: .venv\Scripts\python.exe scripts/pip_local.py <pip arguments>
Only this process's environment is changed; no packages are installed unless
explicitly requested in the supplied pip arguments.
"""
import os
import runpy


if __name__=='__main__':
    os.environ.pop('SSLKEYLOGFILE',None)
    runpy.run_module('pip',run_name='__main__')
