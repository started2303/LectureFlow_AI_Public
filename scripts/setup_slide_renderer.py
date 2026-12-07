"""Extract an official LibreOffice MSI locally; never run Windows Installer.

Uses the read-only MSI database API and Windows expand.exe. No registry writes,
services, global PATH changes or system installation. Explicit development setup.
"""
import os
os.environ.pop('SSLKEYLOGFILE',None)
import ctypes as C
from ctypes import wintypes as W
import hashlib
from pathlib import Path
import re
import subprocess
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
VERSION='26.8.1'
BASE=f'https://download.documentfoundation.org/libreoffice/stable/{VERSION}/win/x86_64/'
NAME=f'LibreOffice_{VERSION}_Win_x86-64.msi'


def extract(msi_path,destination):
    api=C.WinDLL('msi')
    api.MsiOpenDatabaseW.argtypes=[W.LPCWSTR,W.LPCWSTR,C.POINTER(W.UINT)]
    api.MsiDatabaseOpenViewW.argtypes=[W.UINT,W.LPCWSTR,C.POINTER(W.UINT)]
    api.MsiRecordGetStringW.argtypes=[W.UINT,W.UINT,W.LPWSTR,C.POINTER(W.DWORD)]
    def ok(code):
        if code:raise OSError(f'MSI read API error {code}')
    db=W.UINT();ok(api.MsiOpenDatabaseW(str(msi_path),None,C.byref(db)))
    def rows(query,columns):
        view=W.UINT();ok(api.MsiDatabaseOpenViewW(db,query,C.byref(view)));ok(api.MsiViewExecute(view,0))
        result=[]
        try:
            while True:
                record=W.UINT();status=api.MsiViewFetch(view,C.byref(record))
                if status==259:break
                ok(status)
                try:
                    row=[]
                    for col in range(1,columns+1):
                        size=W.DWORD(32767);buffer=C.create_unicode_buffer(size.value+1)
                        ok(api.MsiRecordGetStringW(record,col,buffer,C.byref(size)));row.append(buffer.value)
                    result.append(row)
                finally:api.MsiCloseHandle(record)
        finally:api.MsiCloseHandle(view)
        return result
    directories={r[0]:(r[1],r[2]) for r in rows('SELECT Directory, Directory_Parent, DefaultDir FROM Directory',3)}
    components={r[0]:r[1] for r in rows('SELECT Component, Directory_ FROM Component',2)}
    def folder(key):
        if key=='TARGETDIR' or not key:return destination
        parent,name=directories[key];name=name.split(':')[0].split('|')[-1]
        path=folder(parent)
        return path if name in {'.','SourceDir'} else path/name
    cabinets=destination/'_cabinets';cabinets.mkdir(parents=True,exist_ok=True)
    unpacked=destination/'_files';unpacked.mkdir(exist_ok=True)
    for name, in rows('SELECT Name FROM _Streams',1):
        if not name.lower().endswith('.cab'):continue
        view=W.UINT();ok(api.MsiDatabaseOpenViewW(db,f"SELECT Data FROM _Streams WHERE Name='{name}'",C.byref(view)))
        ok(api.MsiViewExecute(view,0));record=W.UINT();ok(api.MsiViewFetch(view,C.byref(record)))
        try:
            cabinet=cabinets/Path(name).name
            with cabinet.open('wb') as stream:
                while True:
                    size=W.DWORD(1024*1024);buffer=C.create_string_buffer(size.value)
                    ok(api.MsiRecordReadStream(record,1,buffer,C.byref(size)))
                    if not size.value:break
                    stream.write(buffer.raw[:size.value])
            subprocess.run(['expand.exe','-F:*',str(cabinet),str(unpacked)],check=True,capture_output=True,timeout=300)
        finally:api.MsiCloseHandle(record);api.MsiCloseHandle(view)
    count=0
    for key,component,name in rows('SELECT File, Component_, FileName FROM File',3):
        source=unpacked/key
        if not source.is_file():raise FileNotFoundError(f'Cabinet file missing: {key}')
        target=folder(components[component])/name.split('|')[-1]
        target=target.resolve()
        if not target.is_relative_to(destination.resolve()):raise ValueError('Unsafe MSI target path')
        target.parent.mkdir(parents=True,exist_ok=True)
        source.replace(target);count+=1
    api.MsiCloseHandle(db)
    executable=next(destination.rglob('soffice.exe'))
    (ROOT/'.runtime/slide-renderer-path.txt').write_text(str(executable),encoding='utf-8')
    print(f'Extracted {count} files. Local renderer: {executable}',flush=True)


if __name__=='__main__':
    target=ROOT/'.runtime/libreoffice'
    target.mkdir(parents=True,exist_ok=True)
    package=target/NAME
    if not package.is_file():
        print('Downloading official local slide renderer',flush=True)
        urllib.request.urlretrieve(BASE+NAME,package)
    digest=hashlib.sha256(package.read_bytes()).hexdigest()
    checksum=urllib.request.urlopen(BASE+NAME+'.sha256',timeout=30).read().decode()
    if digest.lower() not in checksum.lower():raise ValueError('Official MSI checksum mismatch')
    print('Official SHA-256 verified',digest,flush=True)
    extract(package,target/'application')
