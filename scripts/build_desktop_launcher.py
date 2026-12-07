"""Build a tiny optional Windows launcher using the installed .NET compiler.

This does not bundle Python, models or user data, and installs nothing globally.
"""
import os
import subprocess
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import ROOT


def main():
    from PIL import Image,ImageDraw
    icon=Image.new('RGBA',(256,256),'#17191D')
    draw=ImageDraw.Draw(icon)
    draw.line([(62,188),(188,62)],fill='white',width=18)
    draw.line([(100,62),(188,62),(188,150)],fill='white',width=18)
    icon_path=ROOT/'web/lectureflow.ico';icon.save(icon_path,sizes=[(16,16),(32,32),(48,48),(128,128),(256,256)])
    compiler=Path(os.environ.get('WINDIR','C:/Windows'))/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    if not compiler.is_file():raise RuntimeError('Installed .NET C# compiler not found; Launch_LectureFlow.bat remains available')
    subprocess.run([str(compiler),'/nologo','/target:winexe','/reference:System.Windows.Forms.dll',
        '/win32icon:'+str(icon_path),'/out:'+str(ROOT/'LectureFlow.exe'),str(ROOT/'scripts/windows_launcher.cs')],
        check=True,timeout=60,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    print(str(ROOT/'LectureFlow.exe'))


if __name__=='__main__':main()
