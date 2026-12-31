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

    def test_manual_cleanup_is_confirmed_and_scoped_to_each_tool(self):
        self.engine.active = self.w.tg.engine.active = True
        panels = (self.w, self.w.tg)
        for panel in panels:
            copy = panel.store.history.destination()
            copy.mkdir()
            (copy / panel.store.backup_marker).write_bytes(b'x' * 2048)
        self.w.navigate(2)
        for i, panel in enumerate(panels):
            panel.preview = False
            self.w.program_tabs.setCurrentIndex(i)
            card = panel.backup_card
            deadline = time.monotonic() + 3
            while not card.clear.isEnabled() and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertIn('2,0 КБ', card.summary.text())
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
                card.clear.click()
            self.assertIsNone(panel.worker)
            self.assertEqual(len(panel.store.history.snapshots()), 1)
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
                card.clear.click()
            self.wait_worker(panel)
            self.assertFalse(panel.store.history.snapshots())
            self.assertTrue(panel.engine.running() and panel.store.current.is_dir())
            if not i:
                self.assertEqual(len(self.w.tg.store.history.snapshots()), 1)

    def test_update_resumes_only_active_tools_and_preserves_tab(self):
        from zapretdesk.restart import snapshot, resume_window
        self.w.program_tabs.setCurrentIndex(1)
        self.engine.active = True
        self.w.tg.opts['auto_connect'] = True
        saved = snapshot(self.w)
        self.engine.active = False
        self.w.program_tabs.setCurrentIndex(0)
        with patch.object(self.w, 'toggle') as zapret, patch.object(self.w.tg, 'toggle') as tg:
            resume_window(self.w, saved, 'updated')
            zapret.assert_called_once()
            tg.assert_not_called()
        self.assertEqual(self.w.program_tabs.currentIndex(), 1)

    def test_update_rollback_keeps_remaining_pause(self):
        from zapretdesk.restart import snapshot, resume_window
        state = self.w.recovery.states['telegram']
        state.pause(time.time(), 15)
        end = int(state.pause_until)
        saved = snapshot(self.w)
        state.manual(False)
        with patch.object(self.w.tg, 'toggle') as tg:
            resume_window(self.w, saved, 'restored')
            tg.assert_not_called()
        self.assertEqual(state.pause_until, end)
        self.assertTrue(state.wanted)
        self.assertTrue(state.ready(end))

    def test_cancel_app_update_does_not_stop_tools(self):
        panel = self.w.help
        panel.latest = {'version':'9.0.0'}
        self.engine.active = self.w.tg.engine.active = True
        def wait(release, cancel, log, progress):
            progress(25)
            cancel.wait(2)
            checkpoint(cancel)
        with patch.object(panel.updater, 'prepare', side_effect=wait), \
                patch('sys.platform', 'win32'), patch('sys.frozen', True, create=True):
            panel.install_update()
            self.assertTrue(panel.worker)
            panel.cancel()
            self.wait_worker(panel)
        self.assertTrue(self.engine.active and self.w.tg.engine.active)
        self.assertFalse(self.w.quitting)
        self.assertTrue(panel.install_btn.isEnabled())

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


class RecoveryIntegration(unittest.TestCase):
    setUpClass = classmethod(UIRegression.setUpClass.__func__)
    setUp = UIRegression.setUp
    tearDown = UIRegression.tearDown
    wait_worker = UIRegression.wait_worker
    def test_pause_stop_cancel_and_caption(self):
        self.w.preview=False
        self.engine.active=True
        self.w.recovery.intent('zapret',True)
        self.w.recovery.pause('zapret',5)
        self.wait_worker(self.w)
        self.w.refresh_state()
        self.assertFalse(self.engine.active)
        self.assertIn('паузе',self.w.status.text())
        self.w.recovery.cancel_pause('zapret')
        self.assertFalse(self.w.recovery.states['zapret'].wanted)
        self.w.recovery.tick()
        self.assertFalse(self.engine.active)

    def test_offline_repair_never_stops_process(self):
        self.w.preview=False;self.engine.active=True
        state=self.w.recovery.states['zapret'];state.manual(True)
        state.reason='repair';state.due=1
        with patch('zapretdesk.recovery_ui.internet_available',return_value=False):
            self.w.recovery.tick();self.wait_worker(self.w)
        self.assertTrue(self.engine.active);self.assertEqual(self.engine.stops,0)
        self.assertFalse(state.spent);self.assertEqual(state.reason,'repair')

    def test_one_restart_without_strategy_search(self):
        self.w.preview=False;self.engine.active=True
        state=self.w.recovery.states['zapret'];state.manual(True)
        state.reason='repair';state.due=1
        def start(*args):self.engine.active=True
        with patch('zapretdesk.recovery_ui.internet_available',return_value=True), \
             patch.object(self.engine,'start',side_effect=start,create=True), \
             patch('zapretdesk.recovery_ui.discord_probe',return_value=Probe(False,False,False,'fixture',1)), \
             patch.object(self.w,'search') as search:
            self.w.recovery.tick();self.wait_worker(self.w)
            self.w.recovery.observe('zapret',False);self.w.recovery.tick()
            search.assert_not_called()
        self.assertEqual(self.engine.stops,1);self.assertTrue(state.spent)

    def test_wake_healthy_does_not_restart(self):
        self.w.preview=False;self.engine.active=True
        state=self.w.recovery.states['zapret'];state.manual(True)
        state.reason='wake';state.due=1
        with patch('zapretdesk.recovery_ui.discord_probe',return_value=Probe(True,True,True,'fixture',1)):
            self.w.recovery.tick();self.wait_worker(self.w)
        self.assertEqual(self.engine.stops,0);self.assertFalse(state.spent)

    def test_expired_pause_returns_only_its_module(self):
        self.w.preview=False
        state=self.w.recovery.states['zapret'];state.pause(1,5)
        def start(*args):self.engine.active=True
        with patch.object(self.engine,'start',side_effect=start,create=True), \
             patch('zapretdesk.recovery_ui.discord_probe',return_value=Probe(True,True,True,'fixture',1)):
            self.w.recovery.tick();self.wait_worker(self.w)
        self.assertTrue(self.engine.active);self.assertFalse(self.w.tg.engine.active)
        self.assertEqual(state.pause_until,0)

    def test_telegram_pause_and_resume(self):
        self.w.preview=False;self.w.tg.preview=False
        self.w.tg.engine.active=True
        self.w.recovery.intent('telegram',True)
        self.w.recovery.pause('telegram',5)
        self.wait_worker(self.w.tg)
        self.assertFalse(self.w.tg.engine.active)
        state=self.w.recovery.states['telegram'];state.due=1;state.pause_until=1
        def start(*args):self.w.tg.engine.active=True
        with patch.object(self.w.tg.engine,'start',side_effect=start,create=True), \
             patch('zapretdesk.recovery_ui.tg_probe',return_value=TgProbe(True,True,'fixture',1)):
            self.w.recovery.tick();self.wait_worker(self.w.tg)
        self.assertTrue(self.w.tg.engine.active);self.assertFalse(self.engine.active)

    def test_busy_defers_expired_pause(self):
        self.w.preview=False
        state=self.w.recovery.states['zapret'];state.pause(1,5)
        with patch.object(self.w.recovery,'busy',return_value=True):
            self.w.recovery.tick()
        self.assertIsNone(self.w.worker);self.assertEqual(state.reason,'pause')

    def test_cancel_automatic_operation_revokes_intent(self):
        self.w.preview=False;self.engine.active=True
        state=self.w.recovery.states['zapret'];state.manual(True);state.reason='repair';state.due=1
        def online(cancel):
            cancel.wait(2);checkpoint(cancel)
        with patch('zapretdesk.recovery_ui.internet_available',side_effect=online):
            self.w.recovery.tick();self.w.cancel_work();self.wait_worker(self.w)
        self.assertFalse(state.wanted);self.assertEqual(self.engine.stops,0)


if __name__ == '__main__':
    unittest.main()
