"""Shared backup controls for both Settings pages."""
from PySide6.QtCore import QObject, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QFrame, QVBoxLayout, QMessageBox

from .backups import KEEP
from .design import label, button


def readable_size(size):
    for unit in ('Б', 'КБ', 'МБ', 'ГБ'):
        if size < 1024 or unit == 'ГБ':
            return f'{size:g} Б' if unit == 'Б' else f'{size:.1f} {unit}'.replace('.', ',')
        size /= 1024


class Scan(QObject):
    done = Signal(object)

    def __init__(self, history):
        super().__init__()
        self.history = history

    def run(self):
        try:
            result = self.history.usage()
        except OSError:
            result = None
        self.done.emit(result)


class BackupCard(QFrame):
    def __init__(self, owner, name, run):
        super().__init__()
        self.setObjectName('card')
        self.name, self.run = name, run
        self.history = owner.store.history
        self.copies = ()
        self.scan = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(label(f'Резервные копии · {name}', 'metric'))
        self.summary = label('', 'muted', True)
        layout.addWidget(self.summary)
        layout.addWidget(label(f'После успешной замены остаются только {KEEP} последние копии. '
                               'Текущая версия в них не входит.', 'muted', True))
        self.clear = button('Очистить резервные копии', self.confirm)
        self.clear.setEnabled(False)
        layout.addWidget(self.clear)
        owner.controls.append(self)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        if not self.isVisible():
            return
        self.clear.setEnabled(False)
        self.summary.setText('Считаем размер копий…')
        self.scan = Scan(self.history)
        self.scan.done.connect(self.display)
        QThreadPool.globalInstance().start(self.scan.run)

    @Slot(object)
    def display(self, result):
        if self.sender() is not self.scan:
            return
        if result is None:
            self.summary.setText('Не удалось прочитать копии. Проверьте доступ к папке.')
            return
        self.copies, size = result
        self.summary.setText(f'Копий: {len(self.copies)}  ·  Занимают {readable_size(size)}'
                             if self.copies else 'Копий пока нет  ·  0 Б')
        self.clear.setEnabled(bool(self.copies))

    def confirm(self):
        copies = self.copies
        if not copies:
            return
        answer = QMessageBox.question(
            self, 'Очистить резервные копии?',
            f'Удалить все резервные копии {self.name} ({len(copies)}) без возможности восстановления?\n\n'
            'Откат к этим версиям станет недоступен. Текущая версия, её настройки '
            'и копии другого инструмента сохранятся.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        history = self.history
        def work(cancel, log):
            removed = history.clear(copies)
            log(f'Удалено резервных копий: {removed}.')
        self.run('Очищаем резервные копии…', work, cancellable=False)

    def latest(self):
        try:
            copies = self.history.snapshots()
        except OSError as exc:
            QMessageBox.warning(self, 'Откат', f'Не удалось прочитать резервные копии. {exc}')
            return
        if not copies:
            QMessageBox.information(self, 'Откат', 'Резервных копий пока нет.')
            return
        return copies[0]
