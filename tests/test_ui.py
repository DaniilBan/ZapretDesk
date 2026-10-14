"""UI regressions: isolated stores and fake processes; never starts network tools."""
import os
import sys
# Windows needs its native platform plugin to discover installed system fonts.
# Offscreen remains the default only for headless non-Windows test hosts.
os.environ.setdefault('QT_QPA_PLATFORM', 'windows' if sys.platform == 'win32' else 'offscreen')
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QScrollArea
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from zapretdesk.ui import Window
from zapretdesk.core import Probe, checkpoint
from zapretdesk.telegram import TgProbe, TG_EXE


class FakeEngine:
    def __init__(self):
        self.active = False
        self.stops = 0
    def running(self): return self.active
    def service_open(self): return False
    def stop(self):
        self.active = False
        self.stops += 1


class UIRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle('Fusion')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = FakeEngine()
        self.w = Window(Path(self.temp.name), self.engine, preview=True)
        self.w.tg.engine = FakeEngine()
        for timer in (self.w.tick, self.w.monitor, self.w.updates, self.w.tg.poll,
                      self.w.tg.monitor, self.w.tg.updates):
            timer.stop()
        self.w.store.current.mkdir()
        (self.w.store.current / 'general.bat').write_text('@echo off')
        self.w.tg.store.current.mkdir()
        (self.w.tg.store.current / TG_EXE).write_bytes(b'fixture, never executed')
        self.w.refresh_bundle()
        self.w.refresh_state()
        self.w.tg.refresh()
        self.w.show()
        self.app.processEvents()

    def tearDown(self):
        self.w.preview = True
        self.w.quitting = True
        self.w.close()
        self.w.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def wait_worker(self, panel):
        deadline = time.monotonic() + 3
        while panel.worker and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertIsNone(panel.worker)

    def test_navigation_does_not_change_processes(self):
        self.engine.active = True
        for module in range(2):
            self.w.program_tabs.setCurrentIndex(module)
            for page in range(4):
                self.w.nav[page].click()
                self.assertEqual(self.w.stack.currentIndex(), page)
                self.assertEqual(self.w.tg.stack.currentIndex(), page)
            self.assertTrue(self.engine.active)
            self.assertFalse(self.w.tg.engine.active)
        self.assertEqual(self.engine.stops, 0)

    def test_process_and_probe_are_independent(self):
        self.engine.active = True
        self.w.refresh_state()
        self.assertEqual(self.w.api_status.text(), 'Не проверен')
        self.w.display_probe(Probe(True, True, True, 'Тестовый ответ', 18))
        self.assertEqual(self.w.api_status.text(), 'Доступен')
        self.engine.active = False
        self.w.refresh_state()
        self.assertEqual(self.w.api_status.text(), 'Не проверен')
        self.w.tg.engine.active = True
        self.w.tg.refresh()
        self.w.tg.show_probe(TgProbe(True, True, 'Тестовый ответ', 20))
        self.w.tg.engine.active = False
        self.w.tg.refresh()
        self.assertEqual(self.w.tg.remote.text(), 'Не проверен')

    def test_failure_visible_on_other_page(self):
        self.w.navigate(1)
        with patch.object(QMessageBox, 'warning'):
            self.w.on_error('Нет соединения')
        self.assertTrue(self.w.notice.isVisible())
        self.assertIn('остановлен', self.w.notice.text())
        self.assertIn('журнал', self.w.notice.text())

    def test_busy_blocks_duplicate_and_clears_failed_probe(self):
        self.w.preview = False
        self.engine.active = True
        self.w.refresh_state()
        self.w.display_probe(Probe(True, True, True, 'Тест', 1))
        calls = []
        def failure(cancel, log):
            calls.append('first')
            raise RuntimeError('Проверка прервана')
        with patch.object(QMessageBox, 'warning'):
            self.w.run_work('Проверка Discord…', failure, self.w.display_probe)
            self.assertFalse(self.w.power.isEnabled())
            self.assertEqual(self.w.api_status.text(), 'Проверяется…')
            self.w.run_work('Повтор', lambda c, l: calls.append('second'))
            self.wait_worker(self.w)
        self.assertEqual(calls, ['first'])
        self.assertEqual(self.w.api_status.text(), 'Не проверен')
        self.assertTrue(self.w.power.isEnabled())

    def test_cancel_returns_controls_and_clears_pending_probe(self):
        self.w.preview = False
        def operation(cancel, log):
            cancel.wait(2)
            checkpoint(cancel)
        self.w.run_work('Поиск рабочей стратегии…', operation)
        self.w.cancel_btn.click()
        self.wait_worker(self.w)
        self.assertEqual(self.w.api_status.text(), 'Не проверен')
        self.assertTrue(self.w.power.isEnabled())
        self.assertFalse(self.w.cancel_btn.isVisible())

    def test_telegram_success_via_worker(self):
        tg = self.w.tg
        tg.preview = False
        tg.engine.active = True
        tg.refresh()
        tg.run('Проверяем MTProto через локальный прокси…',
               lambda c, l: TgProbe(True, True, 'Тестовый ответ', 12), tg.show_probe)
        self.assertEqual(tg.local.text(), 'Проверяется…')
        self.wait_worker(tg)
        self.assertEqual(tg.remote.text(), 'DC ответил')
        self.assertEqual(self.w.api_status.text(), 'Не проверен')

    def test_log_copy_clear_and_secret_redaction(self):
        self.w.log('Ошибка: <script> & secret=0123456789abcdef')
        text = self.w.log_view.toPlainText()
        self.assertIn('<script>', text)
        self.assertNotIn('0123456789abcdef', text)
        self.w.navigate(3)
        buttons = {b.text(): b for b in self.w.stack.currentWidget().findChildren(QPushButton)}
        buttons['Копировать'].click()
        self.assertEqual(self.app.clipboard().text(), text)
        buttons['Очистить экран'].click()
        self.assertEqual(self.w.log_view.toPlainText(), '')

    def test_switch_keyboard_and_blocked_signals(self):
        row = self.w.startup_box
        seen = []
        row.toggled.connect(seen.append)
        row.blockSignals(True)
        row.setChecked(True)
        row.blockSignals(False)
        self.assertEqual(seen, [])
        self.w.navigate(2)
        row.switch.setFocus()
        QTest.keyClick(row.switch, Qt.Key.Key_Space)
        self.assertEqual(seen, [False])

    def test_small_window_long_strategy_no_horizontal_scroll(self):
        self.w.status_detail.setText('general_' + 'long_strategy_' * 15 + '.bat')
        self.w.resize(960, 640)
        for i in range(4):
            self.w.navigate(i)
            self.app.processEvents()
            for stack in (self.w.stack, self.w.tg.stack):
                scroll = stack.currentWidget()
                if isinstance(scroll, QScrollArea):
                    self.assertEqual(scroll.horizontalScrollBar().maximum(), 0,
                        f'page={i}, module={"zapret" if stack is self.w.stack else "telegram"}, '
                        f'platform={self.app.platformName()}, font={self.app.font().family()}')

    def test_help_retains_module_states_and_keyboard_navigation(self):
        self.engine.active = True
        self.w.navigate(4)
        for module in range(2):
            self.w.program_tabs.setCurrentIndex(module)
            self.assertEqual(self.w.workspace.currentIndex(), 2)
            self.assertTrue(self.engine.active)
            self.assertFalse(self.w.tg.engine.active)
        self.w.resize(960, 640)
        for index in range(4):
            self.w.help.tabs.setCurrentIndex(index)
            self.app.processEvents()
            self.assertEqual(self.w.help.tabs.currentWidget().horizontalScrollBar().maximum(), 0,
                f'help tab={index}, platform={self.app.platformName()}, font={self.app.font().family()}')

    def test_onboarding_completion_and_resume(self):
        self.w.open_onboarding()
        wizard=self.w.onboarding
        wizard.reject()
        self.assertFalse(self.w.product.data['onboarding_completed'])
        self.w.open_onboarding()
        wizard=self.w.onboarding
        wizard.stack.setCurrentIndex(3)
        wizard.next()
        self.assertTrue(self.w.product.data['onboarding_completed'])
        self.assertFalse(self.engine.active)
        self.assertFalse(self.w.tg.engine.active)

    def test_help_worker_blocks_conflicting_tool_actions(self):
        self.w.preview=False
        self.w.help.run('Тест',lambda c,l:c.wait(.08))
        with patch.object(QMessageBox,'information'):
            self.w.run_work('Не запускать',lambda c,l:self.fail('Conflicting task started'))
        self.assertIsNone(self.w.worker)
        self.wait_worker(self.w.help)


if __name__ == '__main__':
    unittest.main()
