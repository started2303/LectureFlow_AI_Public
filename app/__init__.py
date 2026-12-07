"""Local runtime initialization, including direct ``uvicorn app.main:app``."""
import os

# Some Windows embedding environments inject a TLS keylog file. The bundled
# OpenSSL can abort natively on it before Python can report an HTTP error.
# Scope this to our process, just as scripts/serve.py and start.bat already do.
os.environ.pop('SSLKEYLOGFILE', None)
