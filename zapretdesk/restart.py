"""One-shot update handoff. No command or path is accepted from a state file."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

from . import __version__

MODULES = ('zapret', 'telegram')


def snapshot(host):
    fields = []
    for name in MODULES:
        pause = host.recovery.states[name].pause_until
        # 0 = deliberately off, 1 = running, otherwise an absolute pause deadline.
        fields.append(str(int(pause) if pause else int(host.recovery.panel(name).engine.running())))
    return ','.join(fields + [str(host.program_tabs.currentIndex())])


def resume_window(host, state, outcome):
    zapret, telegram, tab = map(int, state.split(','))
    host.program_tabs.setCurrentIndex(tab)
    for name, value in zip(MODULES, (zapret, telegram)):
        panel = host.recovery.panel(name)
        if value > time.time():
            timer = host.recovery.states[name]
            timer.manual(True)
            timer.due = timer.pause_until = value
            timer.reason = 'pause'
        elif value and not panel.engine.running():
            panel.toggle()
    host.refresh_state()
    host.tg.refresh()
    if outcome == 'updated':
        message = 'Zapret Desk обновлён до ' + __version__ + '. Настройки сохранены.'
    else:
        message = 'Обновление не удалось. Возвращена версия ' + __version__ + '.'
    host.log(message)
    host.tray.showMessage('Zapret Desk', message)


def restart_args(argv):
    if '--after-update' not in argv:
        return None
    if len(argv) != 6 or argv[1] != '--after-update':
        raise ValueError('Invalid update handoff')
    token, version, outcome, state = argv[2:]
    if (version != __version__ or outcome not in ('updated', 'restored')
            or not re.fullmatch('[a-f0-9]{32}', token)
            or not re.fullmatch('[0-9]{1,12},[0-9]{1,12},[01]', state)):
        raise ValueError('Unexpected update version or state')
    return token, outcome, state


def acknowledge(token):
    import win32event
    event = win32event.OpenEvent(0x0002, False,  # EVENT_MODIFY_STATE
                                 'Local\\ZapretDesk.Ready.' + token)
    win32event.SetEvent(event)


class UpdateHandoff:
    def __init__(self, records, state):
        import win32event
        import ctypes
        token = uuid.uuid4().hex
        prepared = win32event.CreateEvent(None, True, False, 'Local\\ZapretDesk.Prepared.' + token)
        self.commit = win32event.CreateEvent(None, True, False, 'Local\\ZapretDesk.Commit.' + token)
        app = Path(sys.executable)
        helper = app.with_name('DeskUpdate-' + __version__ + '.exe')
        if not helper.is_file() or not (app.parent / 'unins000.exe').is_file():
            raise RuntimeError('Для обновления установите Zapret Desk через официальный установщик.')
        args = [str(helper), str(os.getpid()), token]
        for key in ('previous', 'new'):
            record = records[key]
            args.extend((record['version'], record['sha256']))
        args.append(state)
        env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
        # Don't pass PyInstaller's private DLL search directory to Inno Setup.
        kernel = ctypes.windll.kernel32
        kernel.SetDllDirectoryW(None)
        try:
            self.child = subprocess.Popen(args, cwd=str(app.parent), env=env)
        finally:
            kernel.SetDllDirectoryW(sys._MEIPASS)
        for _ in range(300):
            if win32event.WaitForSingleObject(prepared, 100) == win32event.WAIT_OBJECT_0:
                return
            if self.child.poll() is not None:
                break
        raise RuntimeError('Не удалось подготовить установку. Проверьте свободное место и журнал app-updates/update.log.')

    def confirm(self):
        import win32event
        if self.child.poll() is not None:
            raise RuntimeError('Модуль обновления завершился до установки.')
        win32event.SetEvent(self.commit)
