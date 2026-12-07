import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop('SSLKEYLOGFILE', None)
from app.config import settings
import uvicorn

if __name__ == '__main__':
    import faulthandler
    from app.main import app
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=settings.port,
        workers=1, access_log=False,timeout_graceful_shutdown=10))
    settings.data_dir.mkdir(parents=True,exist_ok=True)
    with (settings.data_dir/'shutdown-diagnostics.log').open('a',encoding='utf-8') as shutdown_log:
        def request_shutdown():
            server.should_exit=True
            faulthandler.dump_traceback_later(12,file=shutdown_log,repeat=False)
        app.state.request_shutdown=request_shutdown
        try:server.run()
        finally:faulthandler.cancel_dump_traceback_later()
