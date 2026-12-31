"""Help, diagnostics, reviewed reports and application updates."""
from __future__ import annotations
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QScrollArea,
    QFrame, QDialog, QTextEdit, QPlainTextEdit, QFileDialog, QMessageBox, QProgressBar,
    QTabWidget, QComboBox)
from . import __version__
from .ui import Worker
from .design import label, button, card, SettingRow
from .diagnostics import inspect_environment, report_text, save_report, redact
from .app_updates import AppUpdater, version_tuple, ROOT


class HelpPanel(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.worker = None
        self.findings = []
        self.diagnosed_at = None
        self.latest = None
        self.cached_records = []
        self.offered = ''
        try:
            self.updater = AppUpdater(host.store.base)
        except (OSError, ValueError, AttributeError):
            self.updater = AppUpdater(host.store.base, repo='')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(32,20,32,20)
        outer.addWidget(label('Помощь и приложение', 'pageTitle'))
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs,1)
        self.controls = []
        self.build_help()
        self.build_diagnostics()
        self.build_updates()
        self.build_about()
        self.progress = QProgressBar()
        self.progress.setRange(0,0)
        self.progress.hide()
        outer.addWidget(self.progress)
        row = QHBoxLayout()
        self.activity = label('Диагностика и отчёты запускаются только по вашей команде.', 'muted', True)
        row.addWidget(self.activity,1)
        self.cancel_btn = button('Отменить', self.cancel)
        self.cancel_btn.hide()
        row.addWidget(self.cancel_btn)
        outer.addLayout(row)
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(lambda: self.check_updates(False))
        self.update_timer.start(6*60*60*1000)

    def page(self, title):
        content = QWidget()
        p = QVBoxLayout(content)
        p.setContentsMargins(12,20,12,12)
        p.setSpacing(14)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.tabs.addTab(scroll,title)
        return p

    def action(self, parent, text, fn, primary=False):
        b = button(text,fn,primary)
        parent.addWidget(b)
        self.controls.append(b)
        return b

    def go(self, module, page):
        self.host.program_tabs.setCurrentIndex(0 if module=='zapret' else 1)
        self.host.navigate(page)

    def build_help(self):
        p = self.page('Инструкции')
        c = card(p)
        c.addWidget(label('Начните с настройки', 'metric'))
        c.addWidget(label('Выберите нужные инструменты, установите их и проверьте подключение. '
                          'Повторный запуск мастера не сбрасывает ваши настройки.', 'muted', True))
        self.action(c,'Открыть мастер первого запуска',self.host.open_onboarding,True)
        c = card(p)
        c.addWidget(label('Если подключение не работает', 'metric'))
        c.addWidget(label('1. Откройте диагностику: она проверит файлы, конфликты, порты и доступность сети.\n'
                          '2. Если процесс работает, но сервис недоступен — попробуйте подбор стратегии или профиля.\n'
                          '3. При обращении за помощью сохраните отчёт и проверьте его содержимое.', 'muted', True))
        self.action(c,'Разобраться с проблемой',lambda:self.tabs.setCurrentIndex(1))
        c = card(p)
        c.addWidget(label('Что означают статусы', 'metric'))
        c.addWidget(label('«Включён» означает запуск процесса. «Доступен» означает успешную сетевую проверку. '
                          'Проверка Discord не подтверждает работу голоса и YouTube; проверка Telegram — '
                          'работу всех дата-центров, медиа и звонков.\n\n'
                          'Крестик сворачивает окно в трей. Для полного завершения используйте «Выход» в меню трея. '
                          'Не запускайте второй zapret или TgWsProxy параллельно этому приложению.', 'muted', True))
        self.action(c,'Инструкция по Telegram',lambda:self.open_document('TELEGRAM.md'))
        p.addStretch()

    def build_diagnostics(self):
        p = self.page('Диагностика')
        p.addWidget(label('Проверка обращается к GitHub, Discord и контрольным сайтам. '
                          'Telegram проверяется только при включённом прокси. Она не меняет настройки.', 'muted', True))
        row = QHBoxLayout()
        self.action(row,'Проверить приложение и сеть',self.diagnose,True)
        self.action(row,'Подготовить отчёт',self.prepare_report)
        p.addLayout(row)
        self.results = QTextEdit()
        self.results.setReadOnly(True)
        self.results.setPlaceholderText('Результаты диагностики появятся здесь.')
        p.addWidget(self.results,1)
        c = card(p)
        c.addWidget(label('Следующее действие', 'metric'))
        self.advice = label('Запустите проверку или откройте настройки нужного инструмента.', 'muted', True)
        c.addWidget(self.advice)
        row = QHBoxLayout()
        self.action(row,'Установка zapret',lambda:self.go('zapret',1))
        self.action(row,'Настройки Telegram',lambda:self.go('telegram',2))
        p.addLayout(row)

    def build_updates(self):
        p = self.page('Обновления')
        c = card(p)
        c.addWidget(label('Zapret Desk '+__version__, 'metric'))
        source = self.updater.repo or 'Не настроен издателем'
        c.addWidget(label('Источник обновлений: '+source, 'muted', True))
        if not self.updater.repo:
            c.addWidget(label('Проверка обновлений пока недоступна в этой сборке. Используйте установщик '
                              'новой версии от издателя. zapret и TgWsProxy обновляются отдельно в своих разделах.', 'muted',True))
        row = SettingRow('Сообщать о новых версиях', 'При запуске и каждые 6 часов, если источник настроен.')
        row.setChecked(self.host.product.data['check_app_updates'])
        row.toggled.connect(lambda value:self.host.product.set('check_app_updates',value))
        c.addWidget(row)
        self.controls.append(row)
        self.check_update_btn = self.action(c,'Проверить обновление Zapret Desk',lambda:self.check_updates(True))
        self.check_update_btn.setEnabled(bool(self.updater.repo))
        self.release_notes = QPlainTextEdit()
        self.release_notes.setReadOnly(True)
        self.release_notes.setMinimumHeight(130)
        self.release_notes.setPlaceholderText('Здесь появятся версия и список изменений.')
        c.addWidget(self.release_notes)
        c.addWidget(label('Приложение закроется на время установки и откроется снова. '
                          'Активные подключения будут запущены повторно.', 'muted', True))
        self.install_btn = self.action(c,'Обновить и перезапустить',self.install_update,True)
        self.install_btn.setEnabled(False)
        c = card(p)
        c.addWidget(label('Возврат к предыдущей версии', 'metric'))
        c.addWidget(label('Перед обновлением сохраняется установщик текущей версии и резервная копия '
                          'настроек. Наборы zapret и TgWsProxy обновляются и откатываются независимо.', 'muted',True))
        self.rollback_combo = QComboBox()
        c.addWidget(self.rollback_combo)
        self.controls.append(self.rollback_combo)
        self.action(c,'Найти сохранённые установщики',self.load_cached)
        self.rollback_btn = self.action(c,'Запустить выбранный установщик',self.rollback)
        self.rollback_btn.setEnabled(False)
        self.action(c,'Открыть резервные копии',self.open_backups)
        p.addStretch()

    def build_about(self):
        p = self.page('О программе')
        c = card(p)
        c.addWidget(label('Zapret Desk '+__version__, 'status'))
        c.addWidget(label('Неофициальный клиент управления zapret и TgWsProxy. '
                          'Приложение не связано с авторами Discord, Telegram и YouTube.\n\n'
                          'Использует Flowseal/zapret-discord-youtube, Flowseal/tg-ws-proxy, '
                          'zapret от bol-van, WinDivert и Qt for Python / PySide6.', 'muted', True))
        self.component_versions = label('', 'muted', True)
        c.addWidget(self.component_versions)
        self.action(c,'Показать версии компонентов',self.show_versions)
        self.action(c,'Лицензии и сторонние компоненты',lambda:self.open_document('THIRD-PARTY-NOTICES.md'))
        self.action(c,'Политика данных',lambda:self.open_document('PRIVACY.md'))
        self.support_btn = self.action(c,'Сообщить о проблеме',self.open_support)
        self.support_btn.setEnabled(bool(self.updater.repo))
        c.addWidget(label('Отчёты сохраняются только локально. Приложение не отправляет их автоматически. '
                          'Загрузки и проверки обращаются к внешним сервисам; подробнее — в политике данных.', 'muted',True))
        p.addStretch()

    def show_versions(self):
        from PySide6.QtCore import qVersion
        self.component_versions.setText(f'Zapret Desk: {__version__}\nQt: {qVersion()}\n'
            f'zapret: {self.host.store.version()}\nTgWsProxy: {self.host.tg.store.version()}')

    def open_document(self,name):
        path = ROOT/name
        if path.is_file():
            dialog = QDialog(self)
            dialog.setWindowTitle(name)
            dialog.resize(760,560)
            layout = QVBoxLayout(dialog)
            view = QTextEdit()
            view.setReadOnly(True)
            view.setPlainText(path.read_text('utf-8'))
            layout.addWidget(view)
            layout.addWidget(button('Закрыть',dialog.accept))
            dialog.exec()
        else:
            QMessageBox.warning(self,'Документ отсутствует','Переустановите приложение из полного набора.')

    def open_support(self):
        if self.updater.repo:
            QDesktopServices.openUrl(QUrl(f'https://github.com/{self.updater.repo}/issues'))

    def busy(self):
        return bool(self.worker or self.host.worker or self.host.tg.worker)

    def run(self,title,fn,result=None,quiet=False,cancellable=True):
        if self.busy():
            if not quiet:
                QMessageBox.information(self,'Выполняется операция','Дождитесь завершения или отмените текущую операцию.')
            return False
        self.activity.setText(title)
        for control in self.controls: control.setEnabled(False)
        self.progress.setRange(0,0)
        self.progress.show(); self.cancel_btn.setVisible(cancellable); self.cancel_btn.setEnabled(True)
        self.worker = Worker(fn,self)
        self.worker.progress.connect(self.show_progress)
        values = {}
        self.worker.message.connect(lambda text:self.activity.setText(redact(text,self.host.store.base)))
        self.worker.result.connect(lambda value:values.update(value=value))
        def error(text):
            text = redact(text,self.host.store.base)
            self.activity.setText('Ошибка: '+text)
            self.host.log('Ошибка: '+text)
            if not quiet: QMessageBox.warning(self,'Действие не завершено',text)
        self.worker.error.connect(error)
        self.worker.cancelled.connect(lambda:self.activity.setText('Операция отменена.'))
        def finish():
            worker=self.worker;self.worker=None;worker.deleteLater()
            self.progress.hide();self.cancel_btn.hide()
            for control in self.controls:control.setEnabled(True)
            self.check_update_btn.setEnabled(bool(self.updater.repo))
            self.support_btn.setEnabled(bool(self.updater.repo))
            self.install_btn.setEnabled(bool(self.latest and version_tuple(self.latest['version']) > version_tuple(__version__)))
            self.rollback_btn.setEnabled(bool(self.cached_records))
            if 'value' in values:
                self.activity.setText('Готово')
                if result:result(values['value'])
        self.worker.finished.connect(finish)
        self.worker.start()
        return True

    def cancel(self):
        if self.worker:
            self.worker.cancel.set()
            self.cancel_btn.setEnabled(False)
            self.activity.setText('Отмена после завершения текущего запроса…')

    def diagnose(self):
        h=self.host
        def done(items):
            import html
            self.findings=items;self.diagnosed_at=time.strftime('%Y-%m-%d %H:%M:%S')
            self.results.clear()
            for item in items:
                color={'ok':'#7ADDB3','error':'#F397A3','warning':'#E8BA7A','info':'#9DAAC1'}[item['level']]
                prefix={'ok':'OK','error':'ОШИБКА','warning':'ВНИМАНИЕ','info':'ИНФО'}[item['level']]
                self.results.append(f'<b style="color:{color}">{prefix} · {html.escape(item["title"])}</b><br>{html.escape(item["detail"])}<br>')
            problems=[x for x in items if x['level'] in ('error','warning')]
            self.advice.setText('Проверьте указанные выше ошибки; установка и настройки доступны ниже. '
                               'Для помощи подготовьте отчёт.' if problems else
                               'Проверки завершены. Если проблема касается голоса или медиа, проверьте их в самом приложении.')
        self.run('Диагностика…',lambda c,l:inspect_environment(c,l,h.store.base,h.store,h.engine,
                    h.tg.store,h.tg.engine,h.tg.opts['dc']),done)

    def prepare_report(self):
        h=self.host
        snapshot={'zapret_version':h.store.version(),'tg_version':h.tg.store.version(),
                  'zapret_running':h.engine.running(),'tg_running':h.tg.engine.running(),
                  'strategy':h.settings.strategy,'diagnosed_at':self.diagnosed_at,
                  'discord_api':h.api_status.text(),'discord_gateway':h.gateway_status.text(),
                  'telegram':h.tg.remote.text()}
        def done(text):
            dialog=QDialog(self);dialog.setWindowTitle('Проверьте отчёт перед сохранением');dialog.resize(800,620)
            layout=QVBoxLayout(dialog)
            layout.addWidget(label('Секреты, IP и типовые личные пути скрываются автоматически. '
                                   'Просмотрите текст и удалите лишнее. В ZIP попадёт только текст ниже. '
                                   'Ничего не отправляется автоматически.', 'muted',True))
            editor=QPlainTextEdit();editor.setPlainText(text);layout.addWidget(editor,1)
            row=QHBoxLayout()
            def save():
                path,_=QFileDialog.getSaveFileName(dialog,'Сохранить отчёт','ZapretDesk-report.zip','ZIP (*.zip)')
                if path:
                    try:save_report(path,editor.toPlainText())
                    except OSError as e:
                        QMessageBox.warning(dialog,'Не удалось сохранить',str(e));return
                    dialog.accept()
            row.addWidget(button('Сохранить ZIP',save,True));row.addWidget(button('Отмена',dialog.reject));layout.addLayout(row)
            dialog.exec()
        self.run('Подготавливаем очищенный отчёт…',lambda c,l:report_text(h.store.base,snapshot,self.findings),done)

    def check_updates(self,manual=True):
        if not self.updater.repo or (not manual and not self.host.product.data['check_app_updates']):return
        if not manual and self.busy():return
        def done(release):
            self.latest=release
            newer=version_tuple(release['version'])>version_tuple(__version__)
            self.release_notes.setPlainText('Версия '+release['version']+'\n\n'+release['notes'])
            self.install_btn.setEnabled(newer)
            self.activity.setText('Доступна новая версия '+release['version'] if newer else 'Установлена актуальная версия.')
            if newer and self.offered!=release['version']:
                self.offered=release['version']
                self.host.tray.showMessage('Обновление Zapret Desk',release['version']+' — откройте «Помощь → Обновления».')
        self.run('Проверяем обновления Zapret Desk…',lambda c,l:self.updater.release(c),done,quiet=not manual)

    def show_progress(self, percent):
        self.progress.setRange(0,100)
        self.progress.setValue(percent)

    def load_cached(self):
        def done(records):
            self.cached_records=records;self.rollback_combo.clear()
            for record in records:self.rollback_combo.addItem(record['version'])
            self.rollback_btn.setEnabled(bool(records))
            self.activity.setText('Установщики проверены.' if records else 'Сохранённых проверенных установщиков пока нет.')
        self.run('Проверяем сохранённые установщики…',lambda c,l:self.updater.cached(),done)

    def rollback(self):
        i=self.rollback_combo.currentIndex()
        if 0<=i<len(self.cached_records):self.launch_installer(self.cached_records[i])

    def install_update(self):
        if self.busy() or not self.latest or version_tuple(self.latest['version']) <= version_tuple(__version__):
            return
        if sys.platform != 'win32' or not getattr(sys,'frozen',False):
            QMessageBox.information(self,'Обновление','Для исходников обновите папку проекта вручную.')
            return
        if self.host.engine.service_open():
            QMessageBox.information(self,'Обновление','Сначала закройте окно service.bat.')
            return
        from .restart import snapshot, UpdateHandoff
        from .core import checkpoint
        release = self.latest
        def prepare(cancel, log):
            records = self.updater.prepare(release, cancel, log, self.worker.progress.emit)
            checkpoint(cancel)
            log('Сохраняем настройки перед перезапуском…')
            self.updater.backup_settings()
            checkpoint(cancel)
            return records
        def handoff(records):
            state = snapshot(self.host)
            def start(cancel, log):
                helper = UpdateHandoff(records, state)
                log('Закрываем подключения перед установкой…')
                self.host.engine.stop()
                self.host.tg.engine.stop()
                helper.confirm()
                return True
            def close(_):
                self.host.recovery.stop()
                self.host.quitting = True
                self.host.hide()
                self.host.tray.hide()
                QApplication.quit()
            self.run('Подготавливаем перезапуск…', start, close, cancellable=False)
        self.run('Подготавливаем обновление…',prepare,handoff)

    def launch_installer(self,record):
        if self.busy():return
        if sys.platform!='win32' or not getattr(sys,'frozen',False):
            QMessageBox.information(self,'Установка приложения','Запуск установщика из приложения доступен в EXE-сборке Windows. '
                                    'Для исходников обновите папку проекта вручную.');return
        if QMessageBox.question(self,'Установка Zapret Desk',f'Установить версию {record["version"]}?\n'
            'Оба инструмента будут остановлены, настройки сохранены. Приложение закроется, '
            'откроется установщик. После установки запустите Zapret Desk вручную.')!=QMessageBox.StandardButton.Yes:return
        def prepare(cancel,log):
            path=self.updater.verify_cached(record)
            backup=self.updater.backup_settings()
            from .core import checkpoint
            checkpoint(cancel)
            log('Останавливаем инструменты перед установкой…')
            self.host.engine.stop();self.host.tg.engine.stop()
            return path,backup
        def done(result):
            path,backup=result
            try:
                # Explicit argv, no shell. Installer is interactive and never starts tools itself.
                subprocess.Popen([str(path)],cwd=str(path.parent))
            except Exception as e:
                self.activity.setText('Установка не запущена: '+str(e));
                self.host.refresh_state();self.host.tg.refresh();return
            self.host.quitting=True;self.host.tray.hide();QApplication.quit()
        self.run('Проверяем установщик и сохраняем настройки…',prepare,done,cancellable=False)

    def open_backups(self):
        self.updater.cache.mkdir(parents=True,exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.updater.cache)))
