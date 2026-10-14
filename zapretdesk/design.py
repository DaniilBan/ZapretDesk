"""Shared visual system. No process, network, or persistence logic lives here."""
from __future__ import annotations
import html
import re
import time
from string import Template

from PySide6.QtCore import Qt, QSize, QRectF, Signal, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QLinearGradient
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QCheckBox, QVBoxLayout, QHBoxLayout,
    QSizePolicy, QApplication,
)

COLORS = dict(background='#0F131A', surface='#161C28', raised='#1D2637',
              accent='#6889FF', text='#ECF0F8', muted='#9DAAC1',
              success='#7ADDB3', warning='#E8BA7A', error='#F397A3')
SPACING = 8
RADIUS = 12
STYLE = Template('''
QWidget { background: $background; color: $text; font-family: "Segoe UI"; font-size: 14px; }
QWidget#sidebar { background: #121823; border-right: 1px solid #242D3D; }
QLabel { background: transparent; }
QLabel#brand { font-size: 18px; font-weight: 700; }
QLabel#pageTitle { font-size: 30px; font-weight: 700; }
QLabel#muted { color: $muted; font-size: 12px; }
QLabel#eyebrow { color: #96A8CF; font-size: 10px; font-weight: 700; }
QLabel#status { font-size: 27px; font-weight: 700; }
QLabel#metric { font-size: 19px; font-weight: 600; }
QLabel#notice { background: #302633; color: #F5B7BF; border-radius: 8px; padding: 12px; font-size: 12px; }
QLabel#badge { color: #AFBFFF; background: #232F4B; border-radius: 6px; padding: 5px 9px; font-size: 10px; }
QFrame#card { background: $surface; border: 1px solid #273144; border-radius: 12px; }
QFrame#hero { background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #1D2945,stop:1 #171E2C); border: 1px solid #394B72; border-radius: 12px; }
QPushButton { background: #222D42; border: 1px solid #354461; border-radius: 8px; padding: 10px 14px; font-weight: 600; }
QPushButton:hover { background: #2D3C58; border-color: #718BC4; }
QPushButton:pressed { background: #182239; }
QPushButton:focus { border: 1px solid #A5BAFF; }
QPushButton:disabled { background: #1A2231; color: #74829B; border-color: #29354B; }
QPushButton#primary { background: $accent; color: #0A1430; border: 1px solid $accent; font-size: 15px; font-weight: 700; }
QPushButton#primary:hover { background: #8CA5FF; }
QPushButton#primary:disabled { background: #344A7B; color: #AFBDD9; border-color: #344A7B; }
QPushButton#secondary { background: transparent; color: #B9C8E5; border-color: #34415A; }
QPushButton#secondary:hover { background: #26334A; }
QPushButton#secondary:disabled { color: #74829B; background: transparent; border-color: #29354B; }
QPushButton#nav { background: transparent; border: 1px solid transparent; text-align: left; padding: 13px 12px; color: #A8B4CA; }
QPushButton#nav:hover { background: #1C2638; }
QPushButton#nav:checked { background: #263551; color: #C3D1FF; }
QPushButton#nav:focus { border-color: $accent; }
QComboBox { background: #101723; border: 1px solid #3C4B66; border-radius: 8px; padding: 10px 12px; min-height: 20px; }
QComboBox:focus, QSpinBox:focus { border-color: #A5BAFF; }
QComboBox:disabled { color: #9AA6BA; border-color: #2B384D; }
QComboBox QAbstractItemView { background: #1C283D; selection-background-color: #354C78; padding: 8px; }
QSpinBox { background: #101723; border: 1px solid #3C4B66; border-radius: 8px; padding: 8px; }
QTextEdit, QPlainTextEdit { background: #101620; border: 1px solid #29364B; border-radius: 10px; padding: 14px; font-family: Consolas; font-size: 12px; }
QProgressBar { border: none; background: #26344D; border-radius: 2px; max-height: 4px; }
QProgressBar::chunk { background: #809CFF; border-radius: 2px; }
QMenu { background: #182236; border: 1px solid #3C4B64; padding: 6px; }
QMenu::item { padding: 9px 25px; }
QMenu::item:selected { background: #2D4166; }
QToolTip { background: #243551; color: #F4F7FF; border: 1px solid #536A95; padding: 8px; }
QTabBar { background: transparent; border: none; }
QTabBar::tab { background: transparent; color: #99A8C2; border: none; padding: 12px 24px 16px; min-width: 90px; font-size: 13px; font-weight: 600; }
QTabBar::tab:selected { color: #C0D0FF; }
QTabBar::tab:hover { color: #EEF3FF; }
QScrollArea { border: none; }
QTabWidget::pane { border: none; }
QScrollBar:vertical { background: #111824; width: 8px; }
QScrollBar::handle:vertical { background: #3B4962; border-radius: 4px; min-height: 28px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
''').substitute(COLORS)


class WrappingLabel(QLabel):
    """Permit line breaks in long file names while preserving the source text."""
    def __init__(self, text):
        super().__init__()
        self.setWordWrap(True)
        self.setText(text)

    def setText(self, text):
        self._source_text = str(text)
        self.setToolTip(self._source_text)
        displayed = re.sub(r'(\S{24})(?=\S)', lambda m: m[1] + '\u200b', self._source_text)
        super().setText(displayed)

    def text(self):
        return self._source_text


def label(text, name='', wrap=False):
    w = WrappingLabel(text) if wrap else QLabel(text)
    w.setObjectName(name)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(wrap)
    w.setMinimumWidth(0)
    w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    return w


PATHS = {
    'help': '<circle cx="12" cy="12" r="9"/><path d="M9 8a3 3 0 1 1 4 3c-1 1-1 2-1 2m0 4v.1"/>',
    'connect': '<path d="M8 3v5m8-5v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4"/>',
    'install': '<path d="M12 3v12m-4-4 4 4 4-4M4 16v5h16v-5"/>',
    'settings': '<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2"/><circle cx="16" cy="12" r="2"/><circle cx="10" cy="18" r="2"/>',
    'log': '<path d="M6 3h9l4 4v14H6zM10 10h5m-5 4h5m-5 4h3"/>',
    'check': '<path d="m5 12 4 4L19 6"/>',
    'search': '<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
    'copy': '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 8V3H3v13h5"/>',
    'folder': '<path d="M3 6h7l2 3h9v11H3z"/>',
    'power': '<path d="M12 2v10M6 5a9 9 0 1 0 12 0"/>',
}


def icon(name, color='#AFC0E4'):
    source = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
              f'<g fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
              + PATHS[name] + '</g></svg>')
    renderer = QSvgRenderer(source.encode())
    result = QIcon()
    for size in (20, 30, 40, 60):
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        renderer.render(painter)
        painter.end()
        result.addPixmap(pix)
    return result


def button(text, callback, primary=False, symbol=None):
    b = QPushButton(text)
    b.setObjectName('primary' if primary else 'secondary')
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if symbol:
        b.setIcon(icon(symbol, '#0A1430' if primary else '#AFC0E4'))
    b.clicked.connect(callback)
    return b


def card(parent, name='card'):
    frame = QFrame()
    frame.setObjectName(name)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(12)
    parent.addWidget(frame)
    return layout


class ConnectionRing(QWidget):
    """Small static process-state indicator, never claims network availability."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(88, 88)
        self.state = 'off'
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_state(self, state):
        self.state = state
        self.setAccessibleName({'on': 'Процесс запущен', 'off': 'Процесс остановлен', 'busy': 'Выполняется операция'}[state])
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor('#6889FF' if self.state == 'on' else '#E8BA7A' if self.state == 'busy' else '#586B90')
        p.setPen(QPen(QColor('#293951'), 3))
        p.drawEllipse(QRectF(6, 6, 76, 76))
        p.setPen(QPen(color, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(14, 14, 60, 60), 125 * 16, 290 * 16)
        p.drawLine(44, 25, 44, 44)


class ConnectionHero(QFrame):
    def __init__(self, eyebrow, callback):
        super().__init__()
        self.setObjectName('hero')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(18)
        head = QHBoxLayout()
        texts = QVBoxLayout()
        texts.setSpacing(7)
        texts.addWidget(label(eyebrow, 'eyebrow'))
        self.status = label('', 'status', True)
        self.detail = label('', 'muted', True)
        texts.addWidget(self.status)
        texts.addWidget(self.detail)
        head.addLayout(texts, 1)
        self.ring = ConnectionRing()
        head.addWidget(self.ring)
        outer.addLayout(head)
        self.power = button('', callback, True, 'power')
        self.power.setMinimumHeight(50)
        outer.addWidget(self.power)

    def state(self, active=False, busy=False):
        self.ring.set_state('busy' if busy else 'on' if active else 'off')


class Switch(QCheckBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(46, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.position = 0.0
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(170)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self.move_thumb)
        self.toggled.connect(self.animate)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def move_thumb(self, value):
        self.position = float(value)
        self.update()

    def animate(self, checked):
        self.animation.stop()
        if not self.isVisible():
            self.move_thumb(float(checked))
            return
        self.animation.setStartValue(self.position)
        self.animation.setEndValue(float(checked))
        self.animation.start()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1 if self.isEnabled() else .5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#6889FF' if self.isChecked() else '#35435C'))
        p.drawRoundedRect(QRectF(2, 3, 42, 22), 11, 11)
        p.setBrush(QColor('#F2F5FF'))
        p.drawEllipse(QRectF(5 + 20 * self.position, 6, 16, 16))
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor('#BDCCFF'), 1))
            p.drawRoundedRect(QRectF(0.5, .5, 45, 27), 12, 12)


class SettingRow(QWidget):
    toggled = Signal(bool)

    def __init__(self, title, description=''):
        super().__init__()
        self.setStyleSheet('SettingRow { background: transparent; }')
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 6, 0, 6)
        row.setSpacing(20)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        texts.addWidget(label(title, '', True))
        if description:
            texts.addWidget(label(description, 'muted', True))
        row.addLayout(texts, 1)
        self.switch = Switch()
        self.switch.setAccessibleName(title)
        self.switch.setToolTip(description or title)
        self.switch.toggled.connect(self.toggled)
        row.addWidget(self.switch)
        self.setFocusProxy(self.switch)

    def setChecked(self, value):
        self.switch.setChecked(value)

    def isChecked(self):
        return self.switch.isChecked()


def sanitize(text):
    """Hide credentials if an upstream exception includes a Telegram proxy URL."""
    return re.sub(r'(?i)(secret[\s\"\x27:=]+)[0-9a-zA-Z_-]+', r'\1[скрыто]', str(text))


def log_line(view, text):
    text = sanitize(text)
    lower = text.lower()
    level, color = ('ОШИБКА', COLORS['error']) if 'ошиб' in lower else (
        ('ВНИМАНИЕ', COLORS['warning']) if any(x in lower for x in ('сбой', 'не пройд', 'нет ответа', 'недоступ', 'отмен'))
        else ('ИНФО', COLORS['muted']))
    view.append(f'<span style="color:{color}">{time.strftime("%H:%M:%S")} · {level}</span>'
                f' &nbsp; {html.escape(text)}')
    return text


def log_toolbar(view, open_callback):
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(button('Копировать', lambda: QApplication.clipboard().setText(view.toPlainText()), symbol='copy'))
    row.addWidget(button('Очистить экран', view.clear))
    row.addStretch()
    row.addWidget(button('Открыть журнал', open_callback, symbol='folder'))
    return row
