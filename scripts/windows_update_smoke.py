"""Exercise the installed updater on an isolated Windows runner, without network tools."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

import psutil
import win32event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from zapretdesk import __version__

app = Path(sys.argv[1]).resolve() / 'ZapretDesk.exe'
installer = Path(sys.argv[2]).resolve()
base = Path(os.environ['LOCALAPPDATA']) / 'ZapretDesk'
cache = base / 'app-updates'
assert not base.exists(), 'Requires a clean VM'
assert app.parent.name.startswith('ZapretDesk-QA-')
cache.mkdir(parents=True)
(base / 'desk.json').write_text('{"onboarding_completed":true,"check_app_updates":false}')
(base / 'settings.json').write_text('{"check_updates":false}')
(base / 'telegram').mkdir()
(base / 'telegram/settings.json').write_text('{"check_updates":false}')


def processes():
    return [p for p in psutil.process_iter(['exe']) if p.info['exe'] and Path(p.info['exe']) == app]


def exercise(expected, code):
    # The first run tests a real relaunch. In the second, the payload deliberately
    # disagrees with the target version: no ready signal and exactly one rollback.
    token = uuid.uuid4().hex
    prepared = win32event.CreateEvent(None, True, False, 'Local\\ZapretDesk.Prepared.' + token)
    commit = win32event.CreateEvent(None, True, False, 'Local\\ZapretDesk.Commit.' + token)
    digest = hashlib.sha256(installer.read_bytes()).hexdigest()
    for version in (__version__, expected):
        shutil.copyfile(installer, cache / f'ZapretDesk-Setup-{version}-x64.exe')
    parent = subprocess.Popen([str(app)], cwd=app.parent)
    try:
        time.sleep(3)
        assert parent.poll() is None
        helper = subprocess.Popen([str(app.with_name(f'DeskUpdate-{__version__}.exe')),
            str(parent.pid), token, __version__, digest, expected, digest, '0,0,1'])
        assert win32event.WaitForSingleObject(prepared, 30000) == 0, 'Updater not ready'
        win32event.SetEvent(commit)
        parent.terminate()
        parent.wait(10)
        result = helper.wait(180)
        assert result == code, (result, (cache / 'update.log').read_text())
        time.sleep(2)
        assert len(processes()) == 1, 'Expected one running instance after update'
        assert not list(app.parent.glob('.update-*'))
        assert json.loads((base / 'desk.json').read_text())['onboarding_completed']
        print('Update smoke passed:', expected, 'result:', result)
    finally:
        for proc in processes():
            proc.terminate()
            proc.wait(10)
        (base / 'instance.lock').unlink(missing_ok=True)
        if (cache / 'update.log').exists():
            print((cache / 'update.log').read_text())


exercise(__version__, 0)
exercise('99.0.0', 2)
