from pathlib import Path
import logging
from logging.handlers import RotatingFileHandler
import os
import sys


def main():
    if '--self-test' in sys.argv:
        from zapretdesk.selftest import run
        index=sys.argv.index('--self-test')
        if index+1 >= len(sys.argv):
            raise SystemExit('Usage: --self-test OUTPUT.json')
        raise SystemExit(run(sys.argv[index+1]))
    if sys.platform != 'win32':
        raise SystemExit('Zapret Desk supports Windows 10/11 only.')
    from zapretdesk.windows import elevate, Engine
    try:
        if not elevate():
            return
    except Exception as e:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(e), 'Zapret Desk', 0x10)
        return
    if '--remove-startup' in sys.argv:
        # Installer cleanup must run without opening a second UI or taking its lock.
        from zapretdesk.windows import set_startup
        try:
            set_startup(False)
        except Exception as e:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, 'Не удалось удалить автозапуск: ' + str(e),
                                             'Zapret Desk', 0x10)
            raise SystemExit(1)
        return
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon
    from zapretdesk.ui import Window, app_icon
    from zapretdesk.restart import restart_args, acknowledge, resume_window
    try:
        restart = restart_args(sys.argv)
    except ValueError:
        raise SystemExit(2)
    # Give the Python-launched window its own taskbar identity.
    import ctypes
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('ZapretDesk.Desktop')
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    app.setApplicationName('Zapret Desk')
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    base = Path(os.environ['LOCALAPPDATA']) / 'ZapretDesk'
    base.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(base / 'instance.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if restart:
            raise SystemExit(2)
        QMessageBox.information(None, 'Zapret Desk', 'Приложение уже работает. '
                                'Откройте его двойным щелчком по значку в трее.')
        return
    import win32event
    import win32api
    app_mutex = win32event.CreateMutex(None, False, 'Local\\ZapretDesk.Desktop')
    logs = base / 'logs'
    logs.mkdir(exist_ok=True)
    handler = RotatingFileHandler(logs / 'app.log', maxBytes=2_000_000, backupCount=3, encoding='utf-8')
    from zapretdesk.diagnostics import redact
    class PrivateFormatter(logging.Formatter):
        def format(self, record):
            return redact(super().format(record), base)
    handler.setFormatter(PrivateFormatter('%(asctime)s %(levelname)s %(message)s'))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    def exception_hook(kind, value, traceback):
        logging.error('Unhandled exception', exc_info=(kind, value, traceback))
        QMessageBox.critical(None, 'Zapret Desk', str(value))
    sys.excepthook = exception_hook
    engine = Engine()
    try:
        window = Window(base, engine, restarting=bool(restart))
        if '--tray' not in sys.argv or not QSystemTrayIcon.isSystemTrayAvailable():
            window.show()
        app.aboutToQuit.connect(engine.stop)
        app.aboutToQuit.connect(window.tg.engine.stop)
        if restart:
            from PySide6.QtCore import QTimer
            token, outcome, state = restart
            def ready():
                try:
                    acknowledge(token)
                except Exception:
                    logging.exception('Update handshake failed')
                    app.exit(2)
                    return
                resume_window(window, state, outcome)
            QTimer.singleShot(0, ready)
        app.exec()
    finally:
        try:
            engine.stop()
        finally:
            try:
                if 'window' in locals():
                    window.tg.engine.stop()
            finally:
                lock.unlock()
                win32api.CloseHandle(app_mutex)


if __name__ == '__main__':
    main()
