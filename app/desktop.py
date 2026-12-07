"""Local desktop host. Own processes are stopped only via an authenticated API.

No model imports, port-based process killing, or global settings are needed.
"""
import ctypes
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
import httpx
from app.config import ROOT, settings

TITLE = 'LectureFlow AI'
IDENTITY = hashlib.sha256(str(ROOT.resolve()).casefold().encode()).hexdigest()[:24]


@contextmanager
def desktop_instance():
    """Windows named mutex, independent of the backend's data-directory lock."""
    if os.name != 'nt':
        raise RuntimeError('The desktop launcher currently supports Windows only.')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateMutexW(None, False, 'Local\\LectureFlowDesktop-' + IDENTITY)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        yield error != 183  # ERROR_ALREADY_EXISTS
    finally:
        kernel.CloseHandle(handle)


def focus_existing():
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.FindWindowW.restype = ctypes.c_void_p
    user.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    for _ in range(40):
        handle = user.FindWindowW(None, TITLE)
        if handle:
            user.ShowWindow(handle, 9)  # restore, including minimized windows
            user.SetForegroundWindow(handle)
            return True
        time.sleep(.15)
    return False


def webview_runtime():
    base = Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)'))
    local = Path(os.environ.get('LOCALAPPDATA', str(Path.home() / 'AppData/Local')))
    for root in (base / 'Microsoft/EdgeWebView/Application', local / 'Microsoft/EdgeWebView/Application'):
        if root.is_dir():
            for path in sorted(root.glob('*/msedgewebview2.exe'), reverse=True):
                return str(path)
    return None


class Backend:
    def __init__(self, port=None):
        self.url = f'http://127.0.0.1:{port or settings.port}'
        self.token = secrets.token_urlsafe(32)
        self.process = None
        self.log = None

    def ready(self):
        try:
            with httpx.Client(timeout=2, trust_env=False) as client:
                response = client.get(self.url + '/api/desktop/ready')
            if response.status_code != 200:
                raise RuntimeError('The port is occupied by an incompatible server. Close it manually; no process was stopped.')
            value = response.json()
            if value.get('application') != TITLE or value.get('project') != IDENTITY:
                raise RuntimeError('The port belongs to another application or project. No process was stopped.')
            return value
        except httpx.ConnectError:
            return None
        except httpx.TimeoutException:
            return None

    def start(self, timeout=75):
        existing = self.ready()
        if existing:
            return dict(**existing, reused=True)
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.log = (settings.data_dir / 'desktop-backend.log').open('a', encoding='utf-8')
        environment = os.environ.copy()
        environment.pop('SSLKEYLOGFILE', None)
        environment['LECTUREFLOW_DESKTOP_TOKEN'] = self.token
        # An absolute project interpreter keeps child imports and ownership clear.
        interpreter = ROOT / '.venv/Scripts/python.exe'
        self.process = subprocess.Popen([str(interpreter), str(ROOT / 'scripts/serve.py')],
            cwd=ROOT, env=environment, stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                # A simultaneous launcher may have acquired the existing backend lock.
                if value := self.ready():
                    return dict(**value, reused=True)
                raise RuntimeError('The local backend could not start. See data/desktop-backend.log.')
            if value := self.ready():
                return dict(**value, reused=False)
            time.sleep(.25)
        raise RuntimeError('Backend readiness timed out. Its log and saved jobs have been retained.')

    def close(self):
        outcome = 'reused_backend_retained'
        if self.process is not None and self.process.poll() is None:
            try:
                with httpx.Client(timeout=5, trust_env=False) as client:
                    response = client.post(self.url + '/api/desktop/shutdown',
                        headers={'X-LectureFlow-Desktop': self.token})
                if response.status_code == 200:
                    try:
                        self.process.wait(timeout=15)
                        outcome = 'owned_backend_stopped'
                    except subprocess.TimeoutExpired:
                        outcome = 'graceful_shutdown_pending'
                elif response.status_code == 409:
                    outcome = 'active_work_retained'
                else:
                    outcome = 'backend_retained'
            except httpx.HTTPError:
                outcome = 'backend_retained'
        if self.log:
            self.log.close()
        return outcome

    def confirm_window_close(self):
        """The user chooses whether active jobs continue after the window closes."""
        try:
            ready=self.ready()
            if not ready or not ready.get('active_jobs'):return True
        except (httpx.HTTPError,RuntimeError):return True
        answer=ctypes.windll.user32.MessageBoxW(None,
            'Обработка ещё выполняется.\n\nДа — оставить задания работать в фоне.\n'
            'Нет — остановить задания, сохранить готовые этапы и закрыть окно.\n'
            'Отмена — вернуться в приложение.',TITLE,0x23)
        if answer==2:return False  # IDCANCEL
        if answer==6:return True   # IDYES: the independent backend stays alive
        if answer==7:
            try:
                with httpx.Client(timeout=5,trust_env=False) as client:
                    state=client.get(self.url+'/api/diagnostics/worker').raise_for_status().json()
                    for job in state.get('active_jobs',[]):
                        client.post(self.url+'/api/jobs/'+job['job_id']+'/cancel').raise_for_status()
            except (httpx.HTTPError,KeyError):return False
        return True


def launch():
    with desktop_instance() as first:
        if not first:
            focus_existing()
            return 0
        if not webview_runtime():
            raise RuntimeError('Microsoft WebView2 Runtime was not found. Install it explicitly, then reopen LectureFlow AI.')
        try:
            import webview
        except ImportError as exc:
            raise RuntimeError('Desktop dependencies are missing. Run Setup_Desktop.bat once.') from exc
        backend = Backend()
        try:
            backend.start()
            webview.settings['ALLOW_DOWNLOADS'] = True
            window=webview.create_window(TITLE, backend.url + '/', width=1200, height=740, maximized=True,
                min_size=(900, 640), background_color='#F5F5F0', text_select=True)
            window.events.closing+=backend.confirm_window_close
            webview.start(gui='edgechromium', private_mode=False,
                storage_path=str(settings.data_dir / 'desktop-webview'),
                icon=str(ROOT/'web/lectureflow.ico') if (ROOT/'web/lectureflow.ico').is_file() else None)
        finally:
            backend.close()
    return 0


def main():
    try:
        return launch()
    except Exception as exc:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        with (settings.data_dir / 'desktop-launch.log').open('a', encoding='utf-8') as handle:
            import traceback
            traceback.print_exc(file=handle)
        if os.name == 'nt':
            ctypes.windll.user32.MessageBoxW(None, str(exc), TITLE, 0x10)
        else:
            print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
