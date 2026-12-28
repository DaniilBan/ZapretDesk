"""Windows-only process ownership, elevation and per-user scheduled startup."""
from __future__ import annotations
import ctypes
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid
from xml.sax.saxutils import escape

import psutil
from .core import ENGINE_NAMES, checkpoint, validate_bundle, strategies


def command_for_app():
    if getattr(sys, 'frozen', False):
        return sys.executable, []
    exe = Path(sys.executable).with_name('pythonw.exe')
    return str(exe), [str(Path(__file__).resolve().parent.parent / 'main.py')]


def elevate():
    if ctypes.windll.shell32.IsUserAnAdmin():
        return True
    exe, args = command_for_app()
    result = ctypes.windll.shell32.ShellExecuteW(
        None, 'runas', exe, subprocess.list2cmdline(args + sys.argv[1:]),
        str(Path(exe).parent), 1)
    if result <= 32:
        raise RuntimeError('Для запуска WinDivert нужны права администратора. '
                           'Запрос Windows был отменён или запуск не удался.')
    return False


def system_exe(name):
    return str(Path(os.environ['SystemRoot']) / 'System32' / name)


def run(args):
    result = subprocess.run(args, capture_output=True, timeout=25,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        text = (result.stderr or result.stdout).decode('oem', errors='replace')
        raise RuntimeError(text.strip() or f'Код ошибки Windows: {result.returncode}')
    return result.stdout


class Engine:
    def __init__(self):
        self.job = None
        self.service_console = None

    def pids(self):
        if self.job is None:
            return []
        import win32job
        return list(win32job.QueryInformationJobObject(self.job, win32job.JobObjectBasicProcessIdList))

    def running(self):
        for pid in self.pids():
            try:
                if psutil.Process(pid).name().lower() in ENGINE_NAMES:
                    return True
            except psutil.NoSuchProcess:
                pass
        return False

    def service_open(self):
        return self.service_console is not None and self.service_console.poll() is None

    def assert_exclusive(self):
        if self.service_open():
            raise RuntimeError('Сначала закройте окно service.bat.')
        try:
            svc = psutil.win_service_get('zapret')
            svc.as_dict()
        except psutil.NoSuchProcess:
            pass
        else:
            raise RuntimeError('Установлена служба zapret. В service.bat выберите '
                               'Remove Services перед управлением из Zapret Desk.')
        own = set(self.pids())
        for proc in psutil.process_iter(['pid', 'name']):
            if (proc.info['name'] or '').lower() in ENGINE_NAMES and proc.pid not in own:
                raise RuntimeError('Уже работает другой экземпляр zapret. '
                                   'Остановите его перед запуском из приложения.')

    def start(self, root: Path, name: str, cancel):
        import win32api
        import win32con
        import win32job
        import win32process
        self.assert_exclusive()
        validate_bundle(root)
        names = {p.name for p in strategies(root)}
        if name not in names or any(c in name for c in '%!&|<>^\r\n"'):
            raise ValueError('Недопустимое имя стратегии.')
        # Root goes via cwd, never into a cmd expression. Parentheses/spaces are quoted.
        self.stop()
        # Some pywin32 builds reject None for the job name. Use a fresh name
        # for every launch so a later strategy never reuses another job.
        job = win32job.CreateJobObject(None, f'ZapretDesk-{uuid.uuid4().hex}')
        info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        info['BasicLimitInformation']['LimitFlags'] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
        env = dict(os.environ, NO_UPDATE_CHECK='1')
        cmd = f'"{system_exe("cmd.exe")}" /d /s /c ""{name}""'
        hp = ht = None
        try:
            hp, ht, _, _ = win32process.CreateProcess(
                None, cmd, None, None, False,
                win32con.CREATE_SUSPENDED | win32con.CREATE_NO_WINDOW | win32con.CREATE_UNICODE_ENVIRONMENT,
                env, str(root), win32process.STARTUPINFO())
            # Assign before first instruction: cmd/start children inherit the job.
            win32job.AssignProcessToJobObject(job, hp)
            self.job = job
            win32process.ResumeThread(ht)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                checkpoint(cancel)
                if self.running():
                    if cancel.wait(2):
                        checkpoint(cancel)
                    if self.running():
                        return
                if cancel.wait(.2):
                    checkpoint(cancel)
            raise RuntimeError('Ядро zapret (winws.exe или winws2.exe) не запустилось за 15 секунд. '
                               'Проверьте набор через service.bat.')
        except Exception:
            if hp:
                try:
                    win32process.TerminateProcess(hp, 1)
                except Exception:
                    pass
            if self.job is not None:
                self.stop()
            else:
                win32api.CloseHandle(job)
            raise
        finally:
            if ht:
                win32api.CloseHandle(ht)
            if hp:
                win32api.CloseHandle(hp)

    def stop(self):
        if self.job is not None:
            import win32api
            import win32job
            owned = []
            for pid in self.pids():
                try:
                    owned.append(psutil.Process(pid))
                except psutil.NoSuchProcess:
                    pass
            win32job.TerminateJobObject(self.job, 0)
            win32api.CloseHandle(self.job)
            self.job = None
            _, alive = psutil.wait_procs(owned, timeout=5)
            if alive:
                raise RuntimeError('Процессы zapret ещё завершаются. Повторите действие.')

    def open_service(self, root):
        if self.service_open():
            raise RuntimeError('Окно service.bat уже открыто.')
        validate_bundle(root)
        self.stop()
        self.service_console = subprocess.Popen(
            f'"{system_exe("cmd.exe")}" /d /s /c ""service.bat" admin"',
            cwd=root, creationflags=subprocess.CREATE_NEW_CONSOLE)


def current_sid():
    import win32api
    import win32con
    import win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        return win32security.ConvertSidToStringSid(
            win32security.GetTokenInformation(token, win32security.TokenUser)[0])
    finally:
        token.Close()


def task_name():
    return 'ZapretDesk-' + current_sid()


def startup_enabled():
    return subprocess.run([system_exe('schtasks.exe'), '/Query', '/TN', task_name()],
                          capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0


def set_startup(enabled):
    name = task_name()
    if not enabled:
        if startup_enabled():
            run([system_exe('schtasks.exe'), '/Delete', '/TN', name, '/F'])
        return
    exe, args = command_for_app()
    sid = current_sid()
    xml = f'''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{escape(sid)}</UserId><Delay>PT15S</Delay></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{escape(sid)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><StartWhenAvailable>true</StartWhenAvailable><ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Enabled>true</Enabled></Settings>
  <Actions Context="Author"><Exec><Command>{escape(exe)}</Command><Arguments>{escape(subprocess.list2cmdline(args + ['--tray']))}</Arguments><WorkingDirectory>{escape(str(Path(exe).parent))}</WorkingDirectory></Exec></Actions>
</Task>'''
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / 'task.xml'
        file.write_text(xml, encoding='utf-16')
        run([system_exe('schtasks.exe'), '/Create', '/TN', name, '/XML', str(file), '/F'])
