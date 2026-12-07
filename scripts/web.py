"""Browser launcher sharing desktop backend identity and process ownership."""
import os
import sys
import webbrowser
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.pop('SSLKEYLOGFILE',None)
from app.desktop import Backend


def main():
    backend=Backend()
    try:
        ready=backend.start()
        url=backend.url+'/'
        webbrowser.open(url)
        print('LectureFlow AI: '+url,flush=True)
        if ready['reused']:
            print('Connected to the existing backend.',flush=True)
            return
        print('Keep this console open. Press Ctrl+C to close the idle backend.',flush=True)
        try:backend.process.wait()
        except KeyboardInterrupt:pass
    finally:
        outcome=backend.close()
        if outcome=='active_work_retained':
            print('Processing continues in the background. Reopen LectureFlow to see results.',flush=True)


if __name__=='__main__':main()
