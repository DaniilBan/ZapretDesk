"""User-requested checks and reviewable, local-only support reports."""
from __future__ import annotations
import ctypes
import json
import os
import platform
import re
import socket
import tempfile
import time
import zipfile
from dataclasses import dataclass, asdict
from pathlib import Path
from . import __version__
from .core import checkpoint, discord_probe, internet_available, session, validate_bundle
from .telegram import TG_EXE, connection_values, tg_probe


@dataclass
class Finding:
    code: str
    level: str
    title: str
    detail: str
    action: str = ''


def redact(text, base=None):
    text = str(text)
    # Whole proxy/subscription URL: no query string or credentials survive.
    text = re.sub(r'(?i)(?:tg|https?)://[^\s<>\"\x27]*(?:secret=|token=|key=|password=)[^\s<>\"\x27]*', '[ссылка скрыта]', text)
    text = re.sub(r'(?i)([\"\x27]?(?:secret|token|password|authorization|uuid|api_key)[\"\x27]?\s*[:=]\s*)(?:[\"\x27][^\"\x27]*[\"\x27]|[^\s,;}]+)', r'\1[скрыто]', text)
    text = re.sub(r'(?i)\bBearer\s+[^\s,;]+', 'Bearer [скрыто]', text)
    paths = [str(base) if base else '', os.environ.get('USERPROFILE',''), os.environ.get('HOME','')]
    for path in sorted((p for p in paths if len(p)>3), key=len, reverse=True):
        text = re.sub(re.escape(path), '[папка пользователя]', text, flags=re.I)
    text = re.sub(r'(?i)[a-z]:[\\/]Users[\\/][^\\/\s\"\x27]+', '[папка пользователя]', text)
    text = re.sub(r'/(?:home|Users)/[^/\s]+', '[папка пользователя]', text)
    text = re.sub(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', '[IP]', text)
    text = re.sub(r'(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b', '[ID]', text)
    text = re.sub(r'(?i)\b[0-9a-f]{32,}\b', '[ключ/хеш]', text)
    text = re.sub(r'\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b', '[email]', text)
    return text


def classify(error):
    value = str(error).lower()
    if 'неполный набор zapret' in value or 'несколько наборов zapret' in value or 'ядро zapret' in value:
        return 'files', 'Проверьте набор zapret', 'В разделе «Установка» повторите установку или импортируйте папку с service.bat и general*.bat.'
    if 'порт' in value or 'address already' in value:
        return 'port', 'Выберите свободный порт', 'Откройте настройки TgWsProxy и сохраните другой порт, затем обновите подключение Telegram.'
    if any(word in value for word in ('другой', 'служба', 'экземпляр', 'service.bat')):
        return 'conflict', 'Проверьте другие запущенные инструменты', 'Закройте другой экземпляр через его трей. Службу zapret можно удалить через service.bat → Remove Services.'
    if any(word in value for word in ('github', '403', '429', 'релиз')):
        return 'github', 'Проверьте доступ к GitHub', 'Повторите позже или импортируйте официальный набор через раздел «Установка».'
    if any(word in value for word in ('неполный', 'не установлен', 'не найден', 'winws', 'windivert')):
        return 'files', 'Проверьте установленные файлы', 'Откройте «Установка» и восстановите или импортируйте полный официальный набор.'
    return 'connection', 'Проверьте соединение и профиль', 'Запустите диагностику и откройте журнал. Если Интернет доступен, попробуйте подбор стратегии или профиля.'


def free_port(start=1444):
    for port in range(max(1024,start), min(65536, max(1024,start)+200)):
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', port))
                return port
            except OSError:
                continue
    raise RuntimeError('Не удалось найти свободный порт. Закройте лишние прокси и повторите.')


def inspect_environment(cancel, log, base, zapret_store, zapret_engine, tg_store, tg_engine, dc):
    findings = []
    def add(code, level, title, detail, action=''):
        item = Finding(code, level, title, redact(detail,base), action)
        findings.append(item)
        log(title + ': ' + item.detail)
    checkpoint(cancel)
    if platform.system() != 'Windows':
        add('platform','warning','Среда проверки','Полная диагностика процессов доступна только на Windows.')
    else:
        admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        add('admin','ok' if admin else 'error','Права администратора',
            'Получены' if admin else 'Для WinDivert нужны права администратора.', 'restart')
    try:
        with tempfile.TemporaryFile(dir=base) as f: f.write(b'test')
        add('storage','ok','Папка приложения','Настройки можно сохранять.')
    except OSError as e:
        add('storage','error','Папка недоступна',str(e), 'folder')
    for title, store, engine, module in [('zapret',zapret_store,zapret_engine,'zapret'),('TgWsProxy',tg_store,tg_engine,'telegram')]:
        checkpoint(cancel)
        log('Проверяем ' + title + '…')
        try:
            validate_bundle(store.current) if module=='zapret' else store.validate(store.current)
            add(module+'_files','ok', title + ': файлы','Полный набор найден.')
        except (OSError,ValueError) as e:
            add(module+'_files','error',title + ': установка',str(e), module+'_install')
        if platform.system() == 'Windows':
            try:
                engine.assert_exclusive()
                add(module+'_process','ok',title + ': процессы','Конфликты не обнаружены.')
            except Exception as e:
                _, _, advice = classify(e)
                add(module+'_process','warning',title + ': конфликт',str(e)+' '+advice, module+'_settings')
    checkpoint(cancel)
    try:
        config = tg_store.config()
        host, port, _ = connection_values(config)
        if tg_engine.running():
            add('port','ok' if tg_engine.listening(port) else 'warning','Порт Telegram',
                'Прокси слушает порт.' if tg_engine.listening(port) else 'Процесс работает, но порт пока не открыт.', 'telegram_settings')
        else:
            with socket.socket() as s:
                s.bind((host, port))
            add('port','ok','Порт Telegram',f'Порт {port} свободен сейчас.')
    except (OSError,ValueError) as e:
        add('port','warning','Порт или настройки Telegram',str(e), 'telegram_settings')
    log('Проверяем контрольные сайты…')
    online = internet_available(cancel)
    add('internet','ok' if online else 'warning','Контрольные сайты',
        'Доступны.' if online else 'Не ответили. Это не доказывает отсутствие Интернета: возможна блокировка самих сайтов.')
    checkpoint(cancel)
    try:
        with session() as s:
            r = s.get('https://api.github.com/repos/Flowseal/zapret-discord-youtube/releases/latest', timeout=(6,8))
            r.raise_for_status()
        add('github','ok','GitHub API','Доступен.')
    except Exception as e:
        add('github','warning','GitHub API',type(e).__name__+'. Доступ к релизам не подтверждён.', 'zapret_install')
    checkpoint(cancel)
    p = discord_probe(cancel)
    add('discord','ok' if p.ok else 'warning','Discord',p.detail + f' · {p.ms} мс', 'zapret_connection')
    if tg_engine.running():
        p = tg_probe(tg_store.config(), cancel, dc)
        add('telegram','ok' if p.ok else 'warning','Telegram',p.detail + f' · {p.ms} мс', 'telegram_connection')
    else:
        add('telegram','info','Telegram','Прокси выключен. Проверку MTProto выполните после подключения.', 'telegram_connection')
    return [asdict(x) for x in findings]


def tail(path, limit=96000):
    try:
        with path.open('rb') as f:
            f.seek(0,2)
            f.seek(max(0,f.tell()-limit))
            return f.read(limit).decode('utf-8',errors='replace')
    except OSError:
        return 'Журнал отсутствует.'


def report_text(base, snapshot, findings):
    from .telegram import PORTABLE
    parts = ['ZAPRET DESK — ОТЧЁТ ДЛЯ ПОДДЕРЖКИ',
             'Создан: '+time.strftime('%Y-%m-%d %H:%M:%S %z'),
             'Версия приложения: '+__version__,
             'ОС: '+platform.system()+' '+platform.release()+' '+platform.version(),
             'Архитектура: '+platform.machine(),
             '\nСостояние:', json.dumps(snapshot,ensure_ascii=False,indent=2),
             '\nПоследняя диагностика:',json.dumps(findings,ensure_ascii=False,indent=2),
             '\nЖурнал приложения (последние 96 КБ):',tail(base/'logs'/'app.log'),
             '\nЖурнал TgWsProxy (последние 96 КБ):',tail(base/'telegram'/'bundle'/PORTABLE/'proxy.log')]
    return redact('\n'.join(parts), base)


def save_report(path, reviewed_text):
    # The ZIP contains exactly the reviewed text, never raw settings/log files.
    target = Path(path)
    temp = target.with_name(target.name+'.tmp')
    try:
        with zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED) as z:
            z.writestr('report.txt', reviewed_text)
        os.replace(temp,target)
    finally:
        temp.unlink(missing_ok=True)
