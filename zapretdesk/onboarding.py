"""Resumable first-run guide using the existing installation and connection actions."""
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QStackedWidget, QWidget, QMessageBox, QCheckBox
from .design import label, button, card, SettingRow
from .telegram import TG_EXE


class Onboarding(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host=host
        self.setWindowTitle('Настройка Zapret Desk')
        self.resize(720,610)
        self.setMinimumSize(660,570)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        root=QVBoxLayout(self);root.setContentsMargins(24,24,24,24);root.setSpacing(16)
        self.heading=label('Добро пожаловать', 'pageTitle');root.addWidget(self.heading)
        self.steps=label('', 'eyebrow');root.addWidget(self.steps)
        self.stack=QStackedWidget();root.addWidget(self.stack,1)
        self.zapret=SettingRow('Discord и YouTube', 'Установить zapret и подобрать стратегию.')
        self.telegram=SettingRow('Telegram', 'Установить TgWsProxy и добавить прокси в Telegram.')
        self.zapret.setChecked('zapret' in host.product.data['modules'])
        self.telegram.setChecked('telegram' in host.product.data['modules'])
        p=self.page();p.addWidget(label('Какие инструменты вам нужны?', 'metric'))
        p.addWidget(self.zapret);p.addWidget(self.telegram)
        p.addWidget(label('Наборы скачиваются из официальных репозиториев Flowseal. '
                          'Для zapret нужны права администратора. Вы сможете добавить второй инструмент позже.', 'muted',True));p.addStretch()
        p=self.page()
        self.install_rows=[]
        for module,title in [('zapret','zapret · Discord и YouTube'),('telegram','TgWsProxy · Telegram')]:
            c=card(p);c.addWidget(label(title,'metric'));status=label('','muted',True);c.addWidget(status)
            row=QHBoxLayout();c.addLayout(row)
            install=button('Установить / обновить',lambda checked=False,m=module:self.install(m),True)
            imp=button('Импортировать',lambda checked=False,m=module:self.import_tool(m))
            row.addWidget(install);row.addWidget(imp)
            self.install_rows.append((module,c.parentWidget(),status,install,imp))
        p.addWidget(label('Если GitHub недоступен, импортируйте заранее скачанный официальный набор. '
                          'Установка потребует подтверждения; существующая версия сохраняется в резервной копии.', 'muted',True));p.addStretch()
        p=self.page();self.check_rows=[]
        for module,title in [('zapret','Проверка Discord'),('telegram','Проверка Telegram')]:
            c=card(p);c.addWidget(label(title,'metric'));status=label('','muted',True);c.addWidget(status)
            action=button('Включить и проверить',lambda checked=False,m=module:self.check(m),True);c.addWidget(action)
            self.check_rows.append((module,c.parentWidget(),status,action))
        self.telegram_link=button('Подключить прокси в Telegram',host.tg.open_telegram)
        p.addWidget(self.telegram_link)
        p.addWidget(label('После проверки TgWsProxy нажмите кнопку подключения Telegram и подтвердите '
                          'использование прокси в самом Telegram. Успешный ответ DC не проверяет все медиа и звонки.', 'muted',True));p.addStretch()
        p=self.page()
        self.autostart=SettingRow('Запускать приложение вместе с Windows', 'Настраивается для текущего пользователя; можно изменить позже.')
        self.autostart.setChecked(host.startup_box.isChecked())
        self.autostart.toggled.connect(host.change_startup)
        p.addWidget(self.autostart)
        self.auto_z=SettingRow('Автоматически включать zapret', 'При следующем запуске приложения.')
        self.auto_z.setChecked(host.settings.auto_connect);p.addWidget(self.auto_z)
        self.auto_t=SettingRow('Автоматически включать TgWsProxy', 'При следующем запуске приложения.')
        self.auto_t.setChecked(host.tg.opts['auto_connect']);p.addWidget(self.auto_t)
        self.summary=label('','muted',True);p.addWidget(self.summary);p.addStretch()
        self.activity=label('','muted',True);root.addWidget(self.activity)
        controls=QHBoxLayout()
        self.later=button('Продолжить позже',self.reject);controls.addWidget(self.later)
        self.cancel_btn=button('Отменить операцию',self.cancel_operation);controls.addWidget(self.cancel_btn)
        controls.addStretch()
        self.back=button('Назад',self.previous);controls.addWidget(self.back)
        self.next_btn=button('Далее',self.next,True);controls.addWidget(self.next_btn);root.addLayout(controls)
        self.timer=QTimer(self);self.timer.timeout.connect(self.refresh);self.timer.start(350)
        self.finished.connect(self.timer.stop)
        self.refresh()

    def page(self):
        widget=QWidget();layout=QVBoxLayout(widget);layout.setContentsMargins(0,0,0,0);layout.setSpacing(12)
        self.stack.addWidget(widget);return layout

    def selected(self,module):return self.zapret.isChecked() if module=='zapret' else self.telegram.isChecked()
    def installed(self,module):return bool(self.host.combo.count()) if module=='zapret' else (self.host.tg.store.current/TG_EXE).is_file()
    def busy(self):return bool(self.host.worker or self.host.tg.worker or self.host.help.worker)

    def install(self,module):
        if self.busy():return
        self.host.check_release(True) if module=='zapret' else self.host.tg.check_update(True)

    def import_tool(self,module):
        if self.busy():return
        self.host.import_folder() if module=='zapret' else self.host.tg.import_exe()

    def check(self,module):
        if self.busy():return
        panel=self.host if module=='zapret' else self.host.tg
        panel.check(False) if panel.engine.running() else panel.toggle()

    def refresh(self):
        i=self.stack.currentIndex();busy=self.busy()
        self.heading.setText(['Выберите инструменты','Установите компоненты','Проверьте подключение','Всё под вашим контролем'][i])
        self.steps.setText(f'ШАГ {i+1} ИЗ 4')
        self.cancel_btn.setVisible(busy)
        self.back.setEnabled(i>0 and not busy);self.next_btn.setEnabled(not busy)
        self.next_btn.setText('Готово' if i==3 else 'Далее')
        self.zapret.setEnabled(not busy);self.telegram.setEnabled(not busy)
        self.autostart.setEnabled(not busy)
        if not busy:
            self.autostart.blockSignals(True);self.autostart.setChecked(self.host.startup_box.isChecked());self.autostart.blockSignals(False)
        for module,frame,status,install,imp in self.install_rows:
            frame.setVisible(self.selected(module));install.setEnabled(not busy);imp.setEnabled(not busy)
            store=self.host.store if module=='zapret' else self.host.tg.store
            status.setText(store.version() if self.installed(module) else 'Компонент пока не установлен.')
        for module,frame,status,action in self.check_rows:
            frame.setVisible(self.selected(module));action.setEnabled(not busy and self.installed(module))
            if module=='zapret':status.setText('API: '+self.host.api_status.text()+' · Gateway: '+self.host.gateway_status.text())
            else:status.setText('Прокси: '+self.host.tg.local.text()+' · Telegram: '+self.host.tg.remote.text())
        self.telegram_link.setVisible(self.telegram.isChecked())
        self.telegram_link.setEnabled(not busy and self.host.tg.engine.running())
        self.auto_z.setVisible(self.zapret.isChecked());self.auto_t.setVisible(self.telegram.isChecked())
        self.auto_z.setEnabled(self.installed('zapret'));self.auto_t.setEnabled(self.installed('telegram'))
        self.summary.setText('Можно вернуться к мастеру через «Помощь». Если проверка не пройдена, '
                             'откройте диагностику. Закрытие главного окна сворачивает его в трей; '
                             'для остановки выберите «Выход» в меню трея.')
        parts=[]
        for panel in (self.host,self.host.tg):
            if panel.worker:parts.append(panel.activity.text())
            elif panel.notice.isVisible():parts.append(panel.notice.text())
        self.activity.setText('\n'.join(parts)[-700:])

    def previous(self):self.stack.setCurrentIndex(max(0,self.stack.currentIndex()-1));self.refresh()

    def next(self):
        if self.busy():return
        i=self.stack.currentIndex()
        if i==0 and not any(self.selected(m) for m in ('zapret','telegram')):
            QMessageBox.information(self,'Выберите инструмент','Выберите хотя бы один инструмент или продолжите позже.');return
        if i==1 and any(self.selected(m) and not self.installed(m) for m in ('zapret','telegram')):
            if QMessageBox.question(self,'Установка не завершена','Продолжить без установки? Её можно выполнить позже.')!=QMessageBox.StandardButton.Yes:return
        if i<3:self.stack.setCurrentIndex(i+1);self.refresh();return
        self.host.change_setting('auto_connect',self.zapret.isChecked() and self.installed('zapret') and self.auto_z.isChecked())
        self.host.tg.set_opt('auto_connect',self.telegram.isChecked() and self.installed('telegram') and self.auto_t.isChecked())
        self.host.product.set('modules',[m for m in ('zapret','telegram') if self.selected(m)])
        self.host.product.set('onboarding_completed',True)
        self.accept()

    def cancel_operation(self):
        if self.host.worker:self.host.cancel_work()
        if self.host.tg.worker:self.host.tg.cancel()

    def reject(self):
        if self.busy():
            QMessageBox.information(self,'Выполняется операция','Дождитесь завершения. Для отмены текущей операции используйте кнопку ниже.')
            return
        super().reject()
