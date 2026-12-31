from __future__ import annotations
from dataclasses import asdict
import logging
import os
from pathlib import Path
import shutil
import threading
import time
import traceback

from PySide6.QtCore import Qt, QThread, Signal, QTimer, QSize, QUrl, QRectF, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QComboBox, QCheckBox, QTextEdit, QSystemTrayIcon,
    QMenu, QMessageBox, QFileDialog, QStackedWidget, QProgressBar, QInputDialog,
    QTabBar, QScrollArea,
)

from .core import (Settings, BundleStore, Controller, Probe, Cancelled, atomic_json,
                   strategies, latest_release, discord_probe, checkpoint)

from .design import (STYLE, COLORS, label, button, card, icon, ConnectionHero,
                     SettingRow, log_line, log_toolbar, sanitize)
from .backup_ui import BackupCard


class SlidingTabBar(QTabBar):
    """Native keyboard-accessible tabs with a single animated underline."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._line = QRectF()
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(230)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._move_line)
        self.currentChanged.connect(self._animate_selection)

    def _target(self):
        index = self.currentIndex()
        if index < 0:
            return QRectF()
        rect = self.tabRect(index)
        width = min(rect.width() - 16, self.fontMetrics().horizontalAdvance(self.tabText(index)) + 12)
        return QRectF(rect.x() + (rect.width() - width) / 2, rect.bottom() - 5, width, 3)

    def _move_line(self, value):
        self._line = QRectF(value)
        self.update()

    def _animate_selection(self, _index):
        self._animation.stop()
        target = self._target()
        if self._line.isNull() or not self.isVisible():
            self._move_line(target)
            return
        self._animation.setStartValue(QRectF(self._line))
        self._animation.setEndValue(target)
        self._animation.start()

    def _align_line(self):
        if hasattr(self, '_animation'):
            self._animation.stop()
            self._move_line(self._target())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._align_line()

    def showEvent(self, event):
        super().showEvent(event)
        self._align_line()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._line.isNull():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(104, 137, 255, 20))
            painter.drawRoundedRect(self._line.adjusted(-2, -2, 2, 2), 3, 3)
            painter.setBrush(QColor('#6889FF'))
            painter.drawRoundedRect(self._line, 1.5, 1.5)


def app_icon():
    # __file__ also resolves inside PyInstaller's bundled package.
    assets = Path(__file__).resolve().parent.parent / 'assets'
    for filename in ('app.ico', 'app.png'):
        path = assets / filename
        if path.is_file():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    # Keep a visible fallback if the asset folder was not copied.
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor('#7195ff'))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(2, 2, 60, 60, 18, 18)
    p.setPen(QPen(QColor('#10203d'), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(21, 20, 42, 20)
    p.drawLine(42, 20, 21, 44)
    p.drawLine(21, 44, 42, 44)
    p.end()
    return QIcon(pix)



class Worker(QThread):
    message = Signal(str)
    progress = Signal(int)
    result = Signal(object)
    error = Signal(str)
    cancelled = Signal()

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn
        self.cancel = threading.Event()

    def run(self):
        try:
            self.result.emit(self.fn(self.cancel, self.message.emit))
        except Cancelled:
            self.cancelled.emit()
        except Exception as e:
            logging.error('Operation failed\n%s', sanitize(traceback.format_exc()))
            self.error.emit(str(e))


class Window(QMainWindow):
    def __init__(self, base, engine, preview=False, restarting=False):
        super().__init__()
        self.preview = preview
        from .product import ProductSettings
        self.product = ProductSettings(base)
        self.onboarding = None
        self._probe_context = None
        self.engine = engine
        self.store = BundleStore(base)
        self.settings_path = base / 'settings.json'
        self.settings = Settings.load(self.settings_path)
        self.worker = None
        self.failures = 0
        self.last_repair = -600
        self.offered = ''
        self.pending_release = None
        self.quitting = False
        self.setWindowTitle('Zapret Desk')
        self.setWindowIcon(app_icon())
        self.resize(1024, 768)
        self.setMinimumSize(960, 640)
        self.setStyleSheet(STYLE)
        body = QWidget()
        self.setCentralWidget(body)
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        side = QWidget()
        side.setObjectName('sidebar')
        side.setFixedWidth(224)
        sidebar = QVBoxLayout(side)
        sidebar.setContentsMargins(22, 32, 22, 24)
        sidebar.setSpacing(10)
        brand_row = QHBoxLayout()
        brand_icon = QLabel()
        brand_icon.setPixmap(app_icon().pixmap(34, 34))
        brand_row.addWidget(brand_icon)
        brand_row.addWidget(label('Zapret Desk', 'brand'))
        sidebar.addLayout(brand_row)
        sidebar.addWidget(label('DESK / УПРАВЛЕНИЕ', 'eyebrow'))
        sidebar.addSpacing(35)
        self.stack = QStackedWidget()
        self.nav = []
        for i, text in enumerate(['Подключение', 'Установка', 'Настройки', 'Журнал', 'Помощь']):
            b = button(text, lambda checked=False, n=i: self.navigate(n))
            b.setObjectName('nav')
            b.setCheckable(True)
            b.setIcon(icon(['connect', 'install', 'settings', 'log', 'help'][i]))
            b.setIconSize(QSize(20, 20))
            sidebar.addWidget(b)
            self.nav.append(b)
        sidebar.addStretch()
        self.module_badge = label('DISCORD / YOUTUBE', 'badge')
        sidebar.addWidget(self.module_badge)
        sidebar.addSpacing(12)
        sidebar.addWidget(label('WINDOWS 10 / 11', 'eyebrow'))
        from . import __version__
        sidebar.addWidget(label(f'Zapret Desk {__version__}\nНеофициальный клиент', 'muted', True))
        row.addWidget(side)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0,0,0,0)
        right_layout.setSpacing(0)
        tab_row = QHBoxLayout()
        tab_row.setContentsMargins(34,18,34,0)
        self.program_tabs = SlidingTabBar()
        self.program_tabs.setExpanding(False)
        self.program_tabs.addTab('zapret')
        self.program_tabs.addTab('TgWsProxy')
        tab_row.addStretch()
        tab_row.addWidget(self.program_tabs)
        tab_row.addStretch()
        right_layout.addLayout(tab_row)
        self.workspace = QStackedWidget()
        zapret_shell = QWidget()
        shell_layout = QVBoxLayout(zapret_shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        shell_layout.addWidget(self.stack, 1)
        self.workspace.addWidget(zapret_shell)
        right_layout.addWidget(self.workspace,1)
        self.program_tabs.currentChanged.connect(self.select_module)
        self.program_tabs.currentChanged.connect(lambda index: self.module_badge.setText(
            'DISCORD / YOUTUBE' if index == 0 else 'TELEGRAM / PROXY'))
        row.addWidget(right,1)
        self.controls = []
        self.build_connection()
        self.build_bundle()
        self.build_settings()
        self.build_log()
        self.build_footer(shell_layout)
        self._active_seen = False
        from .telegram_ui import TgPanel
        self.tg = TgPanel(base,preview,defer_initial=restarting or not self.product.data["onboarding_completed"])
        self.workspace.addWidget(self.tg)
        from .help_ui import HelpPanel
        self.help = HelpPanel(self)
        self.workspace.addWidget(self.help)
        self.navigate(0)
        from .recovery_ui import RecoveryManager
        self.recovery = RecoveryManager(self)
        self.make_tray()
        self.refresh_bundle()
        self.refresh_state()
        self.tick = QTimer(self)
        self.tick.timeout.connect(self.refresh_state)
        self.tick.start(2000)
        self.monitor = QTimer(self)
        self.monitor.timeout.connect(self.monitor_tick)
        self.monitor.start(90000)
        self.updates = QTimer(self)
        self.updates.timeout.connect(lambda: self.check_release(False))
        self.updates.start(6 * 60 * 60 * 1000)
        if not preview and not restarting:
            if self.product.data['onboarding_completed']:
                QTimer.singleShot(5000, self.initial_actions)
                QTimer.singleShot(20000, lambda:self.help.check_updates(False))
            else:
                QTimer.singleShot(500, self.open_onboarding)

    def page(self, title, subtitle):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 20, 32, 16)
        layout.setSpacing(16)
        layout.addWidget(label(title, 'pageTitle'))
        layout.addWidget(label(subtitle, 'muted', True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(page)
        self.stack.addWidget(scroll)
        return layout

    def build_connection(self):
        p = self.page('Подключение', 'Discord и YouTube. Управление обходом и диагностика соединения.')
        self.hero = ConnectionHero('ZAPRET / СОСТОЯНИЕ ПРОЦЕССА', self.toggle)
        p.addWidget(self.hero)
        self.status, self.status_detail, self.power = self.hero.status, self.hero.detail, self.hero.power
        self.controls.append(self.power)
        self.setup_btn = button('Установить zapret', lambda: self.navigate(1), True, 'install')
        self.hero.layout().addWidget(self.setup_btn)
        metrics = QHBoxLayout()
        metrics.setSpacing(16)
        p.addLayout(metrics)
        for attr, title in [('api_status', 'DISCORD API'), ('gateway_status', 'DISCORD GATEWAY')]:
            c = card(metrics)
            c.addWidget(label(title, 'eyebrow'))
            value = label('Не проверен', 'metric', True)
            c.addWidget(value)
            setattr(self, attr, value)
        strategy = card(p)
        strategy.addWidget(label('Стратегия подключения', 'metric'))
        self.combo = QComboBox()
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(12)
        self.combo.setAccessibleName('Стратегия zapret')
        self.combo.setPlaceholderText('Нет установленных стратегий')
        self.combo.currentTextChanged.connect(self.select_strategy)
        strategy.addWidget(self.combo)
        self.strategy_hint = label('', 'muted', True)
        strategy.addWidget(self.strategy_hint)
        self.controls.append(self.combo)
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.check_btn = button('Проверить Discord', lambda: self.check(False), symbol='check')
        self.search_btn = button('Подобрать стратегию', self.search, symbol='search')
        actions.addWidget(self.check_btn)
        actions.addWidget(self.search_btn)
        strategy.addLayout(actions)
        self.controls.extend([self.check_btn, self.search_btn])
        strategy.addWidget(button('Разобраться с проблемой', self.open_diagnostics))
        p.addStretch()
        p.addWidget(label('Проверяется сеть Discord. Голосовой канал и вход в аккаунт проверьте '
                          'в самом Discord. YouTube отдельно не тестируется.', 'muted', True))

    def open_diagnostics(self):
        self.navigate(4)
        self.help.tabs.setCurrentIndex(1)

    def build_footer(self, parent):
        footer = QVBoxLayout()
        footer.setContentsMargins(32, 8, 32, 20)
        footer.setSpacing(8)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        footer.addWidget(self.progress)
        self.notice = label('', 'notice', True)
        self.notice.hide()
        footer.addWidget(self.notice)
        row = QHBoxLayout()
        self.activity = label('Готово к работе', 'muted', True)
        row.addWidget(self.activity, 1)
        self.cancel_btn = button('Отменить', self.cancel_work)
        self.cancel_btn.hide()
        row.addWidget(self.cancel_btn)
        footer.addLayout(row)
        parent.addLayout(footer)

    def reset_probe(self, checking=False):
        for metric in (self.api_status, self.gateway_status):
            metric.setText('Проверяется…' if checking else 'Не проверен')
            metric.setStyleSheet('color: #E8BA7A;' if checking else 'color: #9DAAC1;')

    def build_bundle(self):
        p = self.page('Набор zapret', 'Полная установка из стабильного релиза GitHub.')
        c = card(p)
        c.addWidget(label('FLOWSEAL / ZAPRET-DISCORD-YOUTUBE', 'eyebrow'))
        self.version_label = label('', 'status')
        c.addWidget(self.version_label)
        c.addWidget(label('При замене сохраняются две последние резервные копии.\n'
                          'Новый набор устанавливается целиком, без смешивания файлов.', 'muted', True))
        self.install_btn = button('Проверить обновление / установить', lambda: self.check_release(True), True)
        c.addWidget(self.install_btn)
        self.release_label = label('Автопроверка: при запуске и каждые 6 часов.', 'muted', True)
        c.addWidget(self.release_label)
        self.controls.append(self.install_btn)
        self.pending_btn = button('Установить найденное обновление', self.offer_pending)
        self.pending_btn.hide()
        c.addWidget(self.pending_btn)
        self.controls.append(self.pending_btn)
        c2 = card(p)
        c2.addWidget(label('Локальный набор и восстановление', 'metric'))
        c2.addWidget(label('Можно импортировать уже распакованную папку.\n'
                           'Приложение создаст собственную копию для управления.', 'muted', True))
        for text, fn in [('Импорт папки', self.import_folder),
                         ('Откатить последнюю замену', self.rollback),
                         ('Открыть service.bat', self.open_service)]:
            b = button(text, fn)
            c2.addWidget(b)
            self.controls.append(b)
        c2.addWidget(button('Открыть папку приложения', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.base)))))
        p.addStretch()

    def build_settings(self):
        p = self.page('Настройки', 'Поведение приложения и автоматическое восстановление связи.')
        c = card(p)
        c.addWidget(label('Запуск и фоновая работа', 'metric'))
        self.startup_box = SettingRow('Запускать вместе с Windows', 'Только для текущего пользователя Windows.')
        if not self.preview:
            from .windows import startup_enabled
            self.startup_box.setChecked(startup_enabled())
        self.startup_box.toggled.connect(self.change_startup)
        c.addWidget(self.startup_box)
        self.controls.append(self.startup_box)
        for key, title, desc in [
            ('auto_connect', 'Подключаться при запуске', 'Включать zapret с сохранённой стратегией.'),
            ('auto_repair', 'Мягкое автовосстановление', 'После двух сбоев — проверка Интернета и один перезапуск. Без автоматического подбора.'),
            ('resume_after_sleep', 'Восстанавливать после сна', 'Проверять ранее включённый обход через 15 секунд после пробуждения.'),
            ('check_updates', 'Следить за обновлениями', 'Проверять GitHub при запуске и каждые 6 часов.')]:
            cb = SettingRow(title, desc)
            cb.setChecked(getattr(self.settings, key))
            cb.toggled.connect(lambda value, k=key: self.change_setting(k, value))
            c.addWidget(cb)
            self.controls.append(cb)
        self.backup_card = BackupCard(self, 'zapret', self.run_work)
        p.addWidget(self.backup_card)
        c2 = card(p)
        c2.addWidget(label('Полезно знать', 'metric'))
        c2.addWidget(label('Закрытие окна сворачивает приложение в трей. «Выход» в меню трея '
                           'останавливает запущенные приложением инструменты.\n\n'
                           'Фоновая проверка Discord выполняется каждые 90 секунд. Если zapret '
                           'установлен как служба, удалите её через service.bat → Remove Services '
                           'перед управлением из приложения.\n\n'
                           'После перемещения приложения выключите и снова включите автозапуск.', 'muted', True))
        p.addStretch()

    def build_log(self):
        p = self.page('Журнал', 'Диагностика Discord, история установки и подбора стратегий.')
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText('Здесь появятся результаты проверок и выполненные действия.')
        self.log_view.document().setMaximumBlockCount(1200)
        p.addWidget(self.log_view, 1)
        p.addLayout(log_toolbar(self.log_view, lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.store.base / 'logs')))))

    def make_tray(self):
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip('Zapret Desk')
        menu = QMenu()
        menu.addAction('Открыть окно', self.show_window)
        self.tray_power = menu.addAction('Включить обход', self.toggle)
        self.tray_tg = menu.addAction('Включить TgWsProxy', self.tg.toggle)
        self.pause_menus = {}
        self.pause_cancel = {}
        for module, title in [('zapret', 'Пауза zapret'), ('telegram', 'Пауза Telegram')]:
            sub = menu.addMenu(title)
            self.pause_menus[module] = sub
            for minutes in (5, 15, 30):
                sub.addAction(f'На {minutes} минут', lambda checked=False, m=module, n=minutes: self.recovery.pause(m,n))
            self.pause_cancel[module] = menu.addAction('Отменить возврат: '+module, lambda checked=False,m=module:self.recovery.cancel_pause(m))
        menu.addSeparator()
        menu.addAction('Выход и остановка обхода', self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.show_window()
                                    if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.tray.messageClicked.connect(self.show_window)
        if not self.preview and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def select_module(self, index):
        if not self.nav[4].isChecked():
            self.workspace.setCurrentIndex(index)

    def navigate(self, i):
        if i == 4:
            self.workspace.setCurrentIndex(2)
        else:
            self.stack.setCurrentIndex(i)
            if hasattr(self, 'tg'):
                self.tg.stack.setCurrentIndex(i)
            self.workspace.setCurrentIndex(self.program_tabs.currentIndex())
        for n, b in enumerate(self.nav):
            b.setChecked(n == i)

    def open_onboarding(self):
        if self.worker or self.tg.worker or self.help.worker:
            QMessageBox.information(self,'Выполняется операция','Дождитесь завершения текущего действия.');return
        if self.onboarding and self.onboarding.isVisible():
            self.onboarding.raise_();return
        if self.onboarding:
            self.onboarding.deleteLater()
        from .onboarding import Onboarding
        self.onboarding = Onboarding(self)
        self.onboarding.finished.connect(lambda _: QTimer.singleShot(15000, lambda:self.help.check_updates(False)))
        self.onboarding.open()


    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def log(self, text):
        text = sanitize(text)
        logging.info(text)
        text = log_line(self.log_view, text)
        self.activity.setText(text)

    def save(self):
        atomic_json(self.settings_path, asdict(self.settings))

    def select_strategy(self, name):
        if not self.worker and name:
            self.settings.strategy = name
            self.reset_probe()
            self.combo.setToolTip(name)
            self.save()

    def change_setting(self, key, value):
        setattr(self.settings, key, value)
        self.save()

    def change_startup(self, enabled):
        if self.preview:
            return
        from .windows import set_startup, startup_enabled
        def work(cancel, log):
            set_startup(enabled)
            log('Автозапуск включён.' if enabled else 'Автозапуск выключен.')
        def refresh():
            self.startup_box.blockSignals(True)
            self.startup_box.setChecked(startup_enabled())
            self.startup_box.blockSignals(False)
        self.run_work('Настройка автозапуска…', work, after=refresh, cancellable=False)

    def refresh_bundle(self):
        self.version_label.setText(self.store.version())
        self.combo.blockSignals(True)
        self.combo.clear()
        names = [x.name for x in strategies(self.store.current)]
        self.combo.addItems(names)
        if self.settings.strategy not in names:
            self.settings.strategy = names[0] if names else ''
        self.combo.setCurrentText(self.settings.strategy)
        self.combo.blockSignals(False)
        self.save()

    def refresh_state(self):
        if hasattr(self, 'recovery'):
            for name, sub in self.pause_menus.items():
                panel = self.recovery.panel(name)
                sub.setEnabled(panel.engine.running() and not self.recovery.busy())
                caption = self.recovery.caption(name)
                self.pause_cancel[name].setVisible(bool(caption))
                self.pause_cancel[name].setText(f'{name}: {caption} · отменить возврат')
        tg_active = self.tg.engine.running()
        self.tray_tg.setText('Выключить TgWsProxy' if tg_active else 'Включить TgWsProxy')
        self.tray_tg.setEnabled(not self.tg.worker and (self.tg.store.current/'TgWsProxy_windows.exe').is_file())
        if self.worker:
            return
        active = self.engine.running()
        self.status.setText('Обход включён' if active else 'Обход выключен')
        self.status.setStyleSheet('color: #ECF0F8;' if active else 'color: #A8B5CC;')
        self.hero.state(active)
        if active != self._active_seen:
            self.reset_probe()
            self._active_seen = active
        self.status_detail.setText(self.settings.strategy if active else
                                   'Выберите стратегию и включите обход.' if self.combo.count()
                                   else 'Установите набор zapret в разделе «Установка».')
        self.power.setText('Выключить обход' if active else 'Включить обход')
        paused = self.recovery.caption('zapret')
        if paused:
            self.status.setText('Обход на паузе')
            self.status_detail.setText(paused + '. Отменить возврат можно в трее.')
            self.power.setText('Включить сейчас')
        self.tray_power.setText(self.power.text())
        self.power.setEnabled(active or bool(self.combo.count()))
        self.power.setVisible(active or bool(self.combo.count()))
        self.setup_btn.setVisible(not self.combo.count() and not active)
        self.setup_btn.setText('Импортировать / установить набор' if not self.store.current.exists() else 'Найти стратегии в наборе')
        self.strategy_hint.setText('Выключите обход для ручной смены стратегии.' if active else
                                   'Выбранный bat-файл будет запущен при подключении.' if self.combo.count() else
                                   'Стратегии не найдены. Установите набор или импортируйте папку с general*.bat.')
        self.combo.setToolTip(self.strategy_hint.text())
        self.search_btn.setEnabled(bool(self.combo.count()))
        self.combo.setEnabled(not active and bool(self.combo.count()))
        self.tray.setToolTip('Zapret Desk · zapret ' + ('вкл' if active else 'выкл') +
                            ' · TG ' + ('вкл' if tg_active else 'выкл'))

    def run_work(self, title, fn, result=None, after=None, quiet=False, cancellable=True):
        if self.worker or self.preview or (hasattr(self,"help") and self.help.worker):
            return
        self.notice.hide()
        self.log(title)
        network_work = title.startswith(('Запуск обхода', 'Поиск рабочей', 'Проверка Discord'))
        if network_work:
            from .history import network_key
            self._probe_context = network_key()
            self.reset_probe(True)
        elif title.startswith(('Остановка', 'Подготовка обновления', 'Импорт', 'Восстановление')):
            self.reset_probe()
        self.hero.state(busy=True)
        if title.startswith('Запуск обхода'):
            self.status.setText('Подключаем…')
        elif title.startswith('Остановка'):
            self.status.setText('Отключаем…')
        elif title.startswith('Поиск рабочей'):
            self.status.setText('Подбираем стратегию…')
        for w in self.controls:
            w.setEnabled(False)
        self.tray_power.setEnabled(False)
        self.progress.show()
        self.cancel_btn.setVisible(cancellable)
        self.cancel_btn.setEnabled(True)
        self.worker = Worker(fn, self)
        self.worker.message.connect(self.log)
        holder = {}
        self.worker.result.connect(lambda value: holder.update(value=value))
        self.worker.error.connect(lambda text: self.on_error(text, quiet))
        self.worker.cancelled.connect(lambda: self.log('Операция отменена.'))
        def finished():
            worker = self.worker
            self.worker = None
            for w in self.controls:
                w.setEnabled(True)
            self.tray_power.setEnabled(True)
            self.cancel_btn.hide()
            self.progress.hide()
            self.refresh_bundle()
            self.refresh_state()
            self.backup_card.refresh()
            if network_work and not isinstance(holder.get("value"), Probe):
                self.reset_probe()
            worker.deleteLater()
            if after:
                after()
            if result and 'value' in holder:
                result(holder['value'])
        self.worker.finished.connect(finished)
        self.worker.start()

    def cancel_work(self):
        self.recovery.intent('zapret', False)
        if self.worker:
            self.worker.cancel.set()
            self.cancel_btn.setEnabled(False)
            self.log('Отмена: ожидаем завершения текущего сетевого запроса…')

    def on_error(self, text, quiet=False):
        text = sanitize(text)
        self.log('Ошибка: ' + text)
        from .diagnostics import classify
        _, _, advice = classify(text)
        state = 'Процесс обхода остаётся запущен.' if self.engine.running() else 'Процесс обхода остановлен.'
        self.notice.setText(f'{text}\n{state} {advice}')
        self.notice.show()
        if quiet:
            self.tray.showMessage('Zapret Desk', text, QSystemTrayIcon.MessageIcon.Warning)
        else:
            QMessageBox.warning(self, 'Не удалось выполнить действие', text)

    def controller(self, log):
        return Controller(self.engine, self.store, self.settings, log)

    def display_probe(self, p):
        if not isinstance(p, Probe):
            return
        if self.engine.running() and self._probe_context:
            from .history import StrategyHistory
            history = StrategyHistory(self.store.base)
            try:
                if history.fingerprint() == self._probe_context:
                    history.record(self.settings.strategy, p.ok, self._probe_context)
            except OSError:
                self.log('Историю стратегий не удалось сохранить.')
        self.api_status.setText('Доступен' if p.api else 'Недоступен')
        self.gateway_status.setText('Доступен' if p.gateway else 'Недоступен')
        for widget, ok in [(self.api_status, p.api), (self.gateway_status, p.gateway)]:
            widget.setStyleSheet('color: #7ADDB3;' if ok else 'color: #F397A3;')
        if not p.ok:
            self.notice.setText('Discord не прошёл проверку. Процесс и соединение проверяются отдельно. '
                                'Попробуйте «Подобрать стратегию» или откройте журнал.')
            self.notice.show()
        else:
            self.notice.hide()
        self.log(f'{p.detail} · {p.ms} мс · {time.strftime("%H:%M")}')

    def toggle(self):
        if self.worker or self.help.worker:
            return
        if self.engine.running():
            self.recovery.intent('zapret', False)
            self.run_work('Остановка обхода…', lambda c, log: self.engine.stop(), cancellable=False)
            return
        name = self.settings.strategy
        if not name:
            self.navigate(1)
            return
        self.recovery.intent('zapret', True)
        def work(cancel, log):
            controller = self.controller(log)
            controller.start(name, cancel)
            result = discord_probe(cancel)
            return result
        self.run_work('Запуск обхода…', work, self.display_probe)

    def search(self):
        if self.worker or self.help.worker:
            return
        self.recovery.intent('zapret', True)
        self.last_repair = time.monotonic()
        self.run_work('Поиск рабочей стратегии…', lambda c, log: self.controller(log).search(c), self.display_probe,
                      after=lambda: self.recovery.intent('zapret', False) if not self.engine.running() else None)

    def check(self, background):
        def result(p):
            self.display_probe(p)
            if background:
                self.recovery.observe('zapret', p.ok and self.engine.running())
        self.run_work('Проверка Discord…', lambda c, log: discord_probe(c), result, quiet=background)

    def monitor_tick(self):
        self.recovery.background('zapret')

    def initial_actions(self):
        if (self.settings.auto_connect and self.settings.strategy and not self.engine.running()
                and not self.recovery.states['zapret'].pause_until):
            self.toggle()
        self.check_release(False)

    def check_release(self, manual):
        if self.worker:
            if not manual:
                QTimer.singleShot(60000, lambda: self.check_release(False))
            return
        if not manual and not self.settings.check_updates:
            return
        def result(release):
            self.release_label.setText('Последний релиз: ' + release['tag'])
            if release['tag'] == self.store.version():
                if manual:
                    QMessageBox.information(self, 'Обновлений нет', 'Установлен актуальный стабильный релиз.')
                return
            self.pending_release = release
            self.pending_btn.show()
            if manual:
                self.offer_pending()
            elif self.offered != release['tag']:
                self.offered = release['tag']
                self.tray.showMessage('Доступен zapret ' + release['tag'],
                                      'Откройте раздел «Установка» на вкладке zapret, чтобы установить обновление.')
                if self.isVisible():
                    self.offer_pending()
        self.run_work('Проверка релизов GitHub…', lambda c, log: latest_release(), result, quiet=not manual)

    def offer_pending(self):
        if self.worker or not self.pending_release:
            return
        release = self.pending_release
        assets = release['assets']
        asset = assets[0]
        if len(assets) > 1:
            name, ok = QInputDialog.getItem(self, 'Архив релиза', 'Выберите ZIP-набор:', [a['name'] for a in assets], 0, False)
            if not ok:
                return
            asset = next(a for a in assets if a['name'] == name)
        text = (f'Установить zapret {release["tag"]}?\n\nИсточник: {release["url"]}\n'
                f'Архив: {asset["name"]}\n\nПапка будет заменена целиком. '
                'Прежняя версия и ваши списки останутся в резервной копии. '
                'Сохраняются только две последние копии. '
                'После замены работающий обход будет запущен снова.')
        if QMessageBox.question(self, 'Установка набора', text) != QMessageBox.StandardButton.Yes:
            return
        def work(cancel, log):
            self.engine.assert_exclusive()
            temp, prepared = self.store.prepare_release(release, asset, cancel, log)
            try:
                self.install_prepared(prepared, cancel, log)
            finally:
                shutil.rmtree(temp, ignore_errors=True)
        def done(_):
            self.pending_release = None
            self.pending_btn.hide()
        self.run_work('Подготовка обновления…', work, done)

    def install_prepared(self, prepared, cancel, log):
        checkpoint(cancel)
        self.engine.assert_exclusive()
        was_running = self.engine.running()
        old_strategy = self.settings.strategy
        self.engine.stop()
        try:
            backup = self.store.commit(prepared)
        except Exception:
            if was_running:
                self.engine.start(self.store.current, old_strategy, threading.Event())
            raise
        names = [p.name for p in strategies(self.store.current)]
        self.settings.strategy = old_strategy if old_strategy in names else names[0]
        log('Набор установлен. Резервная копия: ' + str(backup) if backup else 'Набор установлен.')
        if was_running:
            try:
                self.engine.start(self.store.current, self.settings.strategy, threading.Event())
            except Exception:
                # A valid archive can still contain binaries that fail on this Windows.
                if backup:
                    self.store.restore_failed_start(backup, prepared)
                    self.settings.strategy = old_strategy
                    self.engine.start(self.store.current, old_strategy, threading.Event())
                    log('Новая версия не запустилась. Выполнен откат.')
                raise
        self.store.history.rotate(log)

    def import_folder(self):
        path = QFileDialog.getExistingDirectory(self, 'Папка с service.bat и general*.bat')
        if not path:
            return
        if QMessageBox.question(self, 'Импорт папки', 'Скопировать этот набор в приложение? '
                                'Сохраняются только две последние резервные копии.') != QMessageBox.StandardButton.Yes:
            return
        def work(cancel, log):
            self.engine.assert_exclusive()
            temp, prepared = self.store.prepare_local(Path(path), cancel)
            try:
                self.install_prepared(prepared, cancel, log)
            finally:
                shutil.rmtree(temp, ignore_errors=True)
        self.run_work('Импорт набора…', work)

    def rollback(self):
        source = self.backup_card.latest()
        if not source:
            return
        if QMessageBox.question(self, 'Откат', f'Восстановить набор {source.name}? '
                                'Текущая версия войдёт в две последние копии. Более старые копии удалятся.') != QMessageBox.StandardButton.Yes:
            return
        def work(cancel, log):
            self.engine.assert_exclusive()
            temp, prepared = self.store.prepare_local(source, cancel)
            try:
                self.install_prepared(prepared, cancel, log)
            finally:
                shutil.rmtree(temp, ignore_errors=True)
        self.run_work('Восстановление набора…', work)

    def open_service(self):
        if self.engine.running():
            if QMessageBox.question(self, 'service.bat', 'Остановить текущий обход и открыть '
                                    'оригинальное меню service.bat?') != QMessageBox.StandardButton.Yes:
                return
        if self.worker or self.help.worker:
            return
        self.recovery.intent('zapret', False)
        self.run_work('Открываем service.bat…', lambda c, log: self.engine.open_service(self.store.current), cancellable=False)

    def quit_app(self):
        if self.worker or self.tg.worker or self.help.worker:
            QMessageBox.information(self, 'Выполняется операция', 'Отмените текущую операцию '
                                    'или дождитесь завершения, затем выберите «Выход» ещё раз.')
            self.show_window()
            return
        try:
            self.engine.stop()
            self.tg.engine.stop()
        except Exception as e:
            self.on_error(str(e))
            return
        self.recovery.stop()
        self.quitting = True
        self.tray.hide()
        QApplication.quit()

    def nativeEvent(self, event_type, message):
        import sys
        if sys.platform == 'win32' and hasattr(self, 'recovery'):
            import ctypes
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0218 and msg.wParam in (0x0007, 0x0012):
                self.recovery.wake()
        return super().nativeEvent(event_type, message)

    def closeEvent(self, event):
        if self.quitting:
            event.accept()
        elif self.tray.isVisible():
            self.hide()
            event.ignore()
        else:
            event.ignore()
            self.quit_app()
