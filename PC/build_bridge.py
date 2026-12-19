"""Rebuild an unsigned bridge and a separate checked kit. The input tree stays untouched."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from native_profile import header

ROOT = Path(__file__).resolve().parents[1]
BODY = 'PC/bodies/ep7-11/'
MANIFEST = BODY + 'manifest.json'
BINARY = 'pc/live1-wpd.exe'
BRIDGE = BODY + BINARY
ZIP = 'om-usb-U5f.zip'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sources(root):
    # Start from reviewed files only. The bundled executable is never an input.
    files, hashes = {}, {}
    for line in (root / 'SHA256SUMS').read_text('utf-8').splitlines():
        digest, name = line.split('  ', 1)
        path = root / name
        require(re.fullmatch('[a-f0-9]{64}', digest) and name not in hashes and
                re.fullmatch(r'[A-Za-z0-9_./-]+', name) and name == str(PurePosixPath(name))
                and '..' not in name and root in path.resolve().parents, 'unsafe digest row')
        hashes[name] = digest
        if name == BRIDGE:
            continue
        require(path.suffix.lower() not in ('.exe', '.bin', '.pkg', '.dll', '.zip', '.log', '.obj'),
                'unexpected release input')
        files[name] = path.read_bytes()
        require(sha(files[name]) == digest, 'source digest mismatch for ' + name)
    manifest = json.loads(files[MANIFEST])
    require(manifest['pc_release'] == 'U5-pc' and manifest['status'] == 'release'
            and manifest['files'][BINARY] == hashes[BRIDGE], 'wrong release or input pin')
    require(manifest['files'] == {n[len(BODY):]: h for n, h in hashes.items()
                                 if n.startswith(BODY) and n != MANIFEST}, 'incomplete body pins')
    expected = header(files[BODY+'profile.json']).encode('ascii')
    require(expected.splitlines() == files[BODY+'pc/profile.h'].splitlines(), 'profile header mismatch')
    return files, hashes[BRIDGE]


def compile_bridge(files, temp):
    # Compile the reviewed inputs in isolation with the x64 compiler.
    for file in ('profile.h', 'screen_read.h', 'live1-wpd.cpp', 'rebuild.cmd'):
        (temp/file).write_bytes(files[BODY+'pc/'+file])
    env = dict(os.environ, TEMP=str(temp), TMP=str(temp))
    if env.get('VSCMD_ARG_TGT_ARCH') != 'x64' or not shutil.which('cl.exe'):
        locate = Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
        install = subprocess.check_output([str(locate), '-latest', '-products', '*',
                   '-requires', 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
                   '-property', 'installationPath', '-utf8'], encoding='utf-8').strip()
        tools = Path(install)/'VC/Auxiliary/Build/vcvars64.bat'
        require(install and tools.is_file(), 'install Visual Studio C++ x64 tools and Windows SDK')
        env['OMUSB_VCVARS'] = str(tools)
        setup = 'call "%OMUSB_VCVARS%" || exit /b 1\n'
    else:
        setup = ''
    (temp/'make.cmd').write_bytes(('@echo off\n'+setup+'call rebuild.cmd\nexit /b %errorlevel%\n')
                                  .replace('\n','\r\n').encode('ascii'))
    subprocess.run(['cmd.exe', '/d', '/c', 'make.cmd'], cwd=temp, env=env, check=True)
    return (temp/'live1-wpd.exe').read_bytes()


def stable_compile(files):
    # MSVC may include its working directory in lambda names. Never reuse an
    # existing directory or borrow files from another build.
    folder = Path(tempfile.gettempdir()).resolve()/'om-usb-U5-msvc-x64'
    folder.mkdir(mode=0o700)
    try:
        return compile_bridge(files, folder)
    finally:
        for name in ('profile.h', 'screen_read.h', 'live1-wpd.cpp', 'rebuild.cmd',
                     'make.cmd', 'u5-wpd.obj', 'live1-wpd.exe'):
            (folder/name).unlink(missing_ok=True)
        for entry in folder.iterdir():
            if entry.is_file() and re.fullmatch(r'_CL_[a-f0-9]+lk', entry.name, re.I):
                entry.unlink()
        folder.rmdir()


def repack(files, old, exe):
    result = files.copy()
    new = sha(exe)
    result[BRIDGE] = exe
    for name in (MANIFEST, 'checks/results.json'):
        require(files[name].count(old.encode()) >= 1, 'no bridge pin in ' + name)
        result[name] = files[name].replace(old.encode(), new.encode())
    require(json.loads(result[MANIFEST])['files'][BINARY] == new and
            json.loads(result['checks/results.json'])['PC']['bridge'] == new, 'rebuild pin mismatch')
    result['SHA256SUMS'] = ''.join(sha(result[k])+'  '+k+'\n' for k in sorted(result)).encode()
    return result


def write_and_check(result, stage):
    zip_path = stage/ZIP
    with zipfile.ZipFile(zip_path, 'x') as z:
        for k, data in sorted(result.items()):
            z.writestr(zipfile.ZipInfo('om-usb/'+k, (2026,12,17,0,0,0)), data,
                       compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(zip_path) as z:
        require(len(z.namelist()) == len(result) and
                all(z.read('om-usb/'+k) == data for k, data in result.items()), 'ZIP readback')
        z.extractall(stage)
    extracted = stage/'om-usb'
    env = dict(os.environ, LOCALAPPDATA=str(stage/'local'), USB_BODY='ep7-11')
    for k in ('CAMERA_USB_ID', 'OM_USB_LAUNCHER', 'PYTHONPATH'):
        env.pop(k, None)
    for args in (['PC/run.py', 'check'], ['automation/check_mock.py'],
                 ['checks/test_fetch.py'], ['checks/test_anchors.py'], ['checks/test_release.py'], ['checks/test_guides.py'], ['checks/test_client.py']):
        subprocess.run([sys.executable, '-B', *args], cwd=extracted, env=env, check=True)
    require(all((extracted/k).read_bytes() == b for k,b in result.items()), 'test altered release')
    (stage/'live1-wpd.exe').write_bytes(result[BRIDGE])
    sums = ''.join(sha((stage/k).read_bytes())+'  '+k+'\n' for k in ('live1-wpd.exe', ZIP))
    (stage/'SHA256SUMS').write_bytes(sums.encode())
    print(sums, end='')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT.parent/'om-usb-rebuilt')
    target = parser.parse_args().out.resolve()
    require(sys.platform == 'win32' and not target.exists(), 'use Windows and a new output folder')
    files, old = sources(ROOT)
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        exe = stable_compile(files)
        result = repack(files, old, exe)
        write_and_check(result, temp)
        target.mkdir(parents=True)
        for name in ('live1-wpd.exe', ZIP, 'SHA256SUMS'):
            with (target/name).open('xb') as dest:
                dest.write((temp/name).read_bytes())
            require((target/name).read_bytes() == (temp/name).read_bytes(), 'output mismatch')


if __name__ == '__main__':
    try:
        main()
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit('STOP. ' + str(error))
