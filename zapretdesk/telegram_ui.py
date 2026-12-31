from __future__ import annotations
import json
import logging
from pathlib import Path
import shutil
import tempfile
import threading
import time

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QStackedWidget, QScrollArea, QFrame, QComboBox, QCheckBox, QSpinBox,
    QTextEdit, QFileDialog, QMessageBox, QProgressBar)
from .core import atomic_json
from .telegram import (TgEngine, TgStore, TgController, TgProbe, TG_EXE, PORTABLE,
    PROFILES, tg_release, tg_probe, proxy_link, profile_name)
from .ui import Worker
from .backup_ui import BackupCard
from .design import label, button, card, ConnectionHero, SettingRow, log_line, log_toolbar, sanitize


class TgPanel(QWidget):
    def __init__(self, base, preview=False, defer_initial=False):
        super().__init__()
        self.preview = preview
        self._probe_context = None
        self.store = TgStore(base / 'telegram')
        self.engine = TgEngine()
        self.worker = None
        self.controls = []
        self.failures = 0
        self.last_repair = -600
        self.pending = None
        self.offered = ''
        self.opts_path = self.store.base / 'settings.json'
        self.opts = dict(auto_connect=False, auto_repair=True, resume_after_sleep=True, check_updates=True, dc=2)
        try:
            saved = json.loads(self.opts_path.read_text('utf-8'))
            self.opts.update({k:v for k,v in saved.items()
                              if k in self.opts and type(v) is type(self.opts[k])})
        except (OSError, ValueError, AttributeError):
            pass
        self.opts['dc'] = max(1, min(5, self.opts['dc']))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)
        self._active_seen = False
        self.build_connection()
        self.build_install()
        self.build_settings()
        p = self.page('Журнал TgWsProxy', 'Диагностика прокси и история действий.')
        self.logs = QTextEdit()
        self.logs.setReadOnly(True)
        self.logs.document().setMaximumBlockCount(1000)
        p.addWidget(self.logs)
        p.addLayout(log_toolbar(self.logs, self.open_logs))
        footer = QHBoxLayout()
        footer.setContentsMargins(32,8,32,20)
        self.activity = label('TgWsProxy готов к настройке', 'muted', True)
        footer.addWidget(self.activity,1)
        self.cancel_btn = button('Отменить', self.cancel)
        self.cancel_btn.hide()
        footer.addWidget(self.cancel_btn)
        self.notice = label('', 'notice', True)
        self.notice.hide()
        outer.addWidget(self.notice)
        outer.addLayout(footer)
        self.progress = QProgressBar()
        self.progress.setRange(0,0)
        self.progress.hide()
        outer.addWidget(self.progress)
        self.refresh()
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.refresh)
        self.poll.start(2000)
        self.monitor = QTimer(self)
        self.monitor.timeout.connect(self.monitor_tick)
        self.monitor.start(90000)
        self.updates = QTimer(self)
        self.updates.timeout.connect(lambda: self.check_update(False))
        self.updates.start(6*60*60*1000)
        if not preview and not defer_initial:
            QTimer.singleShot(8000, self.initial)

    def page(self, title, subtitle):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(32,20,32,16)
        layout.setSpacing(16)
        layout.addWidget(label(title,'pageTitle'))
        layout.addWidget(label(subtitle,'muted',True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        self.stack.addWidget(scroll)
        return layout

    def action(self, layout, text, callback, primary=False):
        symbol = 'check' if text.startswith('Проверить соединение') else 'search' if text.startswith('Подобрать') else 'copy' if text.startswith('Скопировать') else None
        b = button(text, callback, primary, symbol)
        layout.addWidget(b)
        self.controls.append(b)
        return b

    def build_connection(self):
        p = self.page('Telegram', 'Локальный прокси. Работает независимо от zapret.')
        self.hero = ConnectionHero('TGWSPROXY / СОСТОЯНИЕ ПРОЦЕССА', self.toggle)
        p.addWidget(self.hero)
        self.status, self.endpoint, self.power = self.hero.status, self.hero.detail, self.hero.power
        self.controls.append(self.power)
        self.setup_btn = button('Установить TgWsProxy', lambda: self.window().navigate(1), True, 'install')
        self.hero.layout().addWidget(self.setup_btn)
        row = QHBoxLayout()
        row.setSpacing(16)
        p.addLayout(row)
        for attr, title in [('local', 'ЛОКАЛЬНЫЙ ПРОКСИ'), ('remote', 'ОТВЕТ TELEGRAM')]:
            c = card(row)
            c.addWidget(label(title, 'eyebrow'))
            metric = label('Не проверен', 'metric', True)
            c.addWidget(metric)
            setattr(self, attr, metric)
        c = card(p)
        self.current_profile = label('Профиль: Стандартный', 'metric', True)
        c.addWidget(self.current_profile)
        row = QHBoxLayout()
        c.addLayout(row)
        self.check_btn = self.action(row, 'Проверить соединение', lambda: self.check(False))
        self.search_btn = self.action(row, 'Подобрать профиль', self.search)
        row2 = QHBoxLayout()
        c.addLayout(row2)
        self.connect_btn = self.action(row2, 'Подключить Telegram', self.open_telegram)
        self.copy_btn = self.action(row2, 'Скопировать ссылку', self.copy_link)
        self.connection_hint = label('', 'muted', True)
        c.addWidget(self.connection_hint)
        c.addWidget(button("Разобраться с проблемой", lambda:self.window().open_diagnostics()))
        p.addStretch()
        p.addWidget(label('Диагностика проверяет ответ выбранного DC через прокси. '
                          'Работа всех медиа и звонков проверяется в Telegram.', 'muted', True))

    def reset_probe(self, checking=False):
        for metric in (self.local, self.remote):
            metric.setText('Проверяется…' if checking else 'Не проверен')
            metric.setStyleSheet('color: #E8BA7A;' if checking else 'color: #9DAAC1;')

    def build_install(self):
        p = self.page('Установка TgWsProxy','Официальная сборка Flowseal для Windows x64.')
        c = card(p)
        c.addWidget(label('FLOWSEAL / TG-WS-PROXY','eyebrow'))
        self.version = label('Не установлен','status')
        c.addWidget(self.version)
        c.addWidget(label('Обновляется файл приложения. Порт, Secret и настройки сохраняются. '
                          'Сохраняются две последние резервные копии.', 'muted',True))
        self.action(c,'Проверить обновление / установить',lambda: self.check_update(True),True)
        self.available = label('Автопроверка: при запуске и каждые 6 часов.','muted',True)
        c.addWidget(self.available)
        self.install_btn = self.action(c,'Установить найденный релиз',self.offer)
        self.install_btn.hide()
        c = card(p)
        self.action(c,'Импортировать TgWsProxy_windows.exe',self.import_exe)
        self.action(c,'Откатить версию TgWsProxy',self.rollback)
        self.action(c,'Открыть папку TgWsProxy',lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.base))))
        p.addStretch()

    def build_settings(self):
        p = self.page('Настройки TgWsProxy','Автозапуск самого Zapret Desk включается на вкладке zapret.')
        c = card(p)
        for name,text in [('auto_connect','Включать TgWsProxy при запуске Zapret Desk'),
                          ('auto_repair','Мягкое автовосстановление'),
                          ('resume_after_sleep','Восстанавливать после сна'),
                          ('check_updates','Проверять обновления TgWsProxy')]:
            box = SettingRow(text, {'auto_connect': 'Запускать прокси с сохранённым профилем.',
                'auto_repair': 'После двух сбоев — проверка Интернета и один перезапуск текущего профиля.',
                'resume_after_sleep': 'Проверять ранее включённый прокси через 15 секунд после пробуждения.',
                'check_updates': 'При запуске приложения и каждые 6 часов.'}[name])
            box.setChecked(self.opts[name])
            box.toggled.connect(lambda v,k=name:self.set_opt(k,v))
            c.addWidget(box)
            self.controls.append(box)
        c = card(p)
        c.addWidget(label('Параметры подключения','metric'))
        row = QHBoxLayout()
        row.addWidget(label('Порт на 127.0.0.1:'))
        self.port = QSpinBox()
        self.port.setRange(1024,65535)
        self.port.setValue(1443)
        row.addWidget(self.port)
        self.free_port_btn = button('Найти свободный', self.suggest_port)
        row.addWidget(self.free_port_btn)
        self.controls.append(self.free_port_btn)
        c.addLayout(row)
        self.profile = QComboBox()
        self.profile.setAccessibleName('Профиль TgWsProxy')
        self.profile.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.profile.setMinimumContentsLength(12)
        self.profile.addItems(list(PROFILES))
        c.addWidget(self.profile)
        row = QHBoxLayout()
        row.addWidget(label('DC для диагностики (1–5):'))
        self.dc = QSpinBox()
        self.dc.setRange(1,5)
        self.dc.setValue(self.opts['dc'])
        self.dc.valueChanged.connect(lambda v:self.set_opt('dc',v))
        row.addWidget(self.dc)
        c.addLayout(row)
        self.apply_btn = self.action(c,'Сохранить порт и профиль',self.apply_config)
        self.controls.extend([self.port,self.profile,self.dc])
        c.addWidget(label('Порт и профиль меняются при выключенном прокси. После смены порта '
                          'снова нажмите «Подключить Telegram». Secret остаётся прежним.\n\n'
                          'Для дополнительных параметров используйте «Настройки» в собственном '
                          'значке TgWsProxy в трее. Автозапуск включайте только в Zapret Desk.',
                          'muted',True))
        self.backup_card = BackupCard(self, 'TgWsProxy', self.run)
        p.addWidget(self.backup_card)
        p.addStretch()
        self.loaded_config = False

    def suggest_port(self):
        from .diagnostics import free_port
        self.run('Ищем свободный порт…',lambda c,l:free_port(self.port.value()+1),
                 lambda port:(self.port.setValue(port),self.log('Порт выбран. Нажмите «Сохранить порт и профиль».')))

    def set_opt(self,key,value):
        self.opts[key] = value
        atomic_json(self.opts_path,self.opts)

    def log(self,text):
        text = sanitize(text)
        logging.info('TgWsProxy: %s',text)
        text = log_line(self.logs, text)
        self.activity.setText(text)

    def refresh(self):
        if self.worker:
            return
        installed = (self.store.current/TG_EXE).is_file()
        active = self.engine.running()
        self.status.setText('Прокси включён' if active else 'Прокси выключен')
        self.status.setStyleSheet('color: #ECF0F8;' if active else 'color: #A8B5CC;')
        self.hero.state(active)
        if active != self._active_seen:
            self.reset_probe()
            self._active_seen = active
        self.setup_btn.setVisible(not installed and not active)
        self.connection_hint.setText('Нажмите «Подключить Telegram» и подтвердите прокси в Telegram.' if active else
                                     'Сначала включите прокси, затем подключите его в Telegram.' if installed else
                                     'Установите TgWsProxy, чтобы настроить подключение.')
        self.endpoint.setText('Прокси не установлен. Откройте раздел «Установка».' if not installed else self.endpoint.text())
        self.power.setText('Выключить TgWsProxy' if active else 'Включить TgWsProxy')
        self.power.setEnabled(active or installed)
        self.power.setVisible(active or installed)
        self.search_btn.setEnabled(installed)
        self.check_btn.setEnabled(active)
        self.connect_btn.setEnabled(active)
        self.copy_btn.setEnabled(installed)
        self.port.setEnabled(installed and not active)
        self.free_port_btn.setEnabled(installed and not active)
        self.profile.setEnabled(installed and not active)
        self.apply_btn.setEnabled(installed and not active)
        self.version.setText(self.store.version())
        if installed:
            try:
                cfg = self.store.config()
                self.endpoint.setText(f'127.0.0.1:{cfg.get("port",1443)}')
                name = profile_name(cfg)
                self.current_profile.setText('Профиль: '+name)
                if not self.loaded_config:
                    self.port.setValue(cfg.get('port',1443))
                    if self.profile.findText(name) < 0:
                        self.profile.addItem(name)
                    self.profile.setCurrentText(name)
                    self.loaded_config = True
            except (ValueError,OSError,TypeError):
                self.endpoint.setText('Проверьте config.json в папке TgWsProxy')

        if hasattr(self.window(), 'recovery'):
            caption = self.window().recovery.caption('telegram')
            if caption:
                self.status.setText('Прокси на паузе')
                self.connection_hint.setText(caption + '. Отменить возврат можно в трее.')
                self.power.setText('Включить сейчас')

    def run(self,title,fn,result=None,quiet=False,cancellable=True):
        if self.worker or self.preview or (getattr(self.window(),"help",None) and self.window().help.worker):
            return
        self.notice.hide()
        self.log(title)
        network_work = title.startswith(('Запускаем', 'Проверяем MTProto', 'Подбираем'))
        if network_work:
            from .history import network_key
            self._probe_context = network_key()
            self.reset_probe(True)
        elif title.startswith(('Останавливаем', 'Устанавливаем', 'Импортируем', 'Откат')):
            self.reset_probe()
        self.hero.state(busy=True)
        if title.startswith('Запускаем'):
            self.status.setText('Подключаем…')
        elif title.startswith('Останавливаем'):
            self.status.setText('Отключаем…')
        elif title.startswith('Подбираем'):
            self.status.setText('Подбираем профиль…')
        for w in self.controls:
            w.setEnabled(False)
        self.progress.show()
        self.cancel_btn.setVisible(cancellable)
        self.cancel_btn.setEnabled(True)
        self.worker = Worker(fn,self)
        holder = {}
        self.worker.message.connect(self.log)
        self.worker.result.connect(lambda value:holder.update(value=value))
        def error(text):
            text = sanitize(text)
            self.log('Ошибка: '+text)
            from .diagnostics import classify
            _, _, advice = classify(text)
            state = 'Прокси остаётся запущен.' if self.engine.running() else 'Прокси остановлен.'
            self.notice.setText(f'{text}\n{state} {advice}')
            self.notice.show()
            if not quiet:
                QMessageBox.warning(self,'TgWsProxy',text)
        self.worker.error.connect(error)
        self.worker.cancelled.connect(lambda:self.log('Операция отменена.'))
        def finish():
            w = self.worker
            self.worker = None
            w.deleteLater()
            for control in self.controls:
                control.setEnabled(True)
            self.cancel_btn.hide()
            self.progress.hide()
            self.loaded_config = False
            self.refresh()
            self.backup_card.refresh()
            if network_work and not isinstance(holder.get("value"), TgProbe):
                self.reset_probe()
            if result and 'value' in holder:
                result(holder['value'])
        self.worker.finished.connect(finish)
        self.worker.start()

    def cancel(self):
        if hasattr(self.window(), 'recovery'):
            self.window().recovery.intent('telegram', False)
        if self.worker:
            self.worker.cancel.set()
            self.cancel_btn.setEnabled(False)
            self.log('Отменяем операцию и восстанавливаем предыдущее состояние…')

    def controller(self,log):
        return TgController(self.store,self.engine,log)

    def show_probe(self,p):
        if not isinstance(p,TgProbe):
            return
        if self.engine.running() and self._probe_context:
            from .history import StrategyHistory
            history=StrategyHistory(self.store.base)
            try:
                if history.fingerprint()==self._probe_context:
                    history.record(profile_name(self.store.config()),p.ok,self._probe_context)
            except (OSError,ValueError):
                self.log('Историю профилей не удалось сохранить.')
        self.local.setText('Доступен' if p.local else 'Нет ответа')
        self.remote.setText('DC ответил' if p.ok else 'Нет ответа DC')
        self.local.setStyleSheet('color: #7ADDB3;' if p.local else 'color: #F397A3;')
        self.remote.setStyleSheet('color: #7ADDB3;' if p.ok else 'color: #F397A3;')
        if not p.ok:
            self.notice.setText('Telegram не прошёл проверку. Попробуйте «Подобрать профиль» '
                                'или откройте журнал для подробностей.')
            self.notice.show()
        else:
            self.notice.hide()
        self.log(f'{p.detail} · {p.ms} мс · {time.strftime("%H:%M")}')

    def toggle(self):
        if self.worker or self.window().help.worker:
            return
        self.window().recovery.intent('telegram', not self.engine.running())
        if self.engine.running():
            self.run('Останавливаем TgWsProxy…',lambda c,l:self.engine.stop(),cancellable=False)
        else:
            dc = self.opts['dc']
            def work(cancel,log):
                self.engine.start(self.store.current,cancel)
                result = tg_probe(self.store.config(),cancel,dc)
                return result
            self.run('Запускаем TgWsProxy…',work,self.show_probe)

    def check(self,background=False):
        dc = self.opts['dc']
        def done(result):
            self.show_probe(result)
            if background:
                self.window().recovery.observe('telegram', result.ok and self.engine.running())
        self.run('Проверяем MTProto через локальный прокси…',
                 lambda c,l:tg_probe(self.store.config(),c,dc),done,quiet=background)

    def search(self):
        if self.worker or self.window().help.worker:
            return
        self.window().recovery.intent('telegram', True)
        self.last_repair = time.monotonic()
        dc = self.opts['dc']
        self.run('Подбираем профиль TgWsProxy…',lambda c,l:self.controller(l).search(c,dc),self.show_probe)
        if self.worker:
            self.worker.finished.connect(lambda: self.window().recovery.intent('telegram',False)
                                         if not self.engine.running() else None)

    def monitor_tick(self):
        if hasattr(self.window(), 'recovery'):
            self.window().recovery.background('telegram')

    def initial(self):
        if (self.opts['auto_connect'] and (self.store.current/TG_EXE).exists()
                and not self.engine.running() and not self.window().recovery.states['telegram'].pause_until):
            self.toggle()
        self.check_update(False)

    def apply_config(self):
        try:
            if self.engine.running():
                raise RuntimeError('Сначала выключите TgWsProxy.')
            cfg = self.store.config()
            cfg.update(host='127.0.0.1',port=self.port.value())
            name = self.profile.currentText()
            if name in PROFILES:
                cfg['dc_ip'] = list(PROFILES[name])
            self.store.write_config(cfg)
            self.reset_probe()
            self.log('Параметры сохранены. После смены порта обновите подключение Telegram.')
            self.loaded_config = False
            self.refresh()
        except Exception as e:
            QMessageBox.warning(self,'Настройки TgWsProxy',str(e))

    def open_telegram(self):
        try:
            if not QDesktopServices.openUrl(QUrl(proxy_link(self.store.config()))):
                raise RuntimeError('Не удалось открыть Telegram. Установите Telegram Desktop или скопируйте ссылку.')
        except Exception as e:
            QMessageBox.warning(self,'Telegram',str(e))

    def copy_link(self):
        try:
            QApplication.clipboard().setText(proxy_link(self.store.config()))
            self.log('Ссылка скопирована. Она предназначена для Telegram на этом компьютере.')
        except Exception as e:
            QMessageBox.warning(self,'Telegram',str(e))

    def open_logs(self):
        path = self.store.current/PORTABLE/'proxy.log'
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.information(self,'Журнал','Журнал появится после первого запуска TgWsProxy.')

    def check_update(self,manual):
        if self.worker:
            if not manual:
                QTimer.singleShot(60000,lambda:self.check_update(False))
            return
        if not manual and not self.opts['check_updates']:
            return
        def done(release):
            self.available.setText('Последний релиз: '+release['tag'])
            if release['tag'] == self.store.version():
                if manual:
                    QMessageBox.information(self,'TgWsProxy','Установлен актуальный релиз.')
                return
            self.pending = release
            self.install_btn.show()
            if manual:
                self.offer()
            elif self.offered != release['tag']:
                self.offered = release['tag']
                self.log('Доступно обновление TgWsProxy '+release['tag']+'. Откройте «Установка».')
                tray = getattr(self.window(),'tray',None)
                if tray:
                    tray.showMessage('Обновление TgWsProxy',release['tag']+' — установка на вкладке TgWsProxy.')
        self.run('Проверяем релизы TgWsProxy…',lambda c,l:tg_release(),done,quiet=not manual)

    def offer(self):
        if not self.pending or self.worker:
            return
        release = self.pending
        if QMessageBox.question(self,'Установка TgWsProxy',
            f'Установить {release["tag"]} из Flowseal/tg-ws-proxy?\n'
            'Настройки и Secret сохранятся. Останутся две последние резервные копии.') != QMessageBox.StandardButton.Yes:
            return
        def done(_):
            self.pending = None
            self.install_btn.hide()
        self.run('Устанавливаем TgWsProxy…',lambda c,l:self.controller(l).install(c,release=release),done)

    def import_exe(self):
        path,_ = QFileDialog.getOpenFileName(self,'Выберите официальный TgWsProxy_windows.exe','','Windows EXE (*.exe)')
        if path:
            self.run('Импортируем EXE TgWsProxy…',lambda c,l:self.controller(l).install(c,source=Path(path)))

    def rollback(self):
        source = self.backup_card.latest()
        if not source:
            return
        if QMessageBox.question(self,'Откат TgWsProxy',f'Восстановить версию из {source.name}? '
            'Параметры подключения сохранятся. Останутся две последние резервные копии.') != QMessageBox.StandardButton.Yes:
            return
        def work(cancel,log):
            with tempfile.TemporaryDirectory(prefix='stage-',dir=self.store.base) as temp:
                prepared = Path(temp)/'prepared'
                shutil.copytree(source,prepared)
                self.controller(log).replace(prepared,cancel)
        self.run('Откат TgWsProxy…',work)
