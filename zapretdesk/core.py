"""Portable configuration, diagnostics and transactional bundle installation."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, asdict
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

import requests
import websocket
from .backups import BackupHistory

REPO = 'Flowseal/zapret-discord-youtube'
ENGINE_NAMES = ('winws.exe', 'winws2.exe')
# Common Lua modules loaded by every Flowseal 2.0.0 strategy.
ZAPRET2_MODULES = ('lua/blobs.lua', 'lua/zapret-lib.lua', 'lua/zapret-antidpi.lua')
API = f'https://api.github.com/repos/{REPO}/releases/latest'
MAX_DOWNLOAD = 256 * 1024 * 1024
MAX_EXTRACT = 512 * 1024 * 1024


class Cancelled(Exception):
    pass


def checkpoint(cancel):
    if cancel.is_set():
        raise Cancelled('Операция отменена')


def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    with temp.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


@dataclass
class Settings:
    strategy: str = ''
    auto_connect: bool = False
    auto_repair: bool = True
    resume_after_sleep: bool = True
    check_updates: bool = True

    @classmethod
    def load(cls, path):
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            defaults = asdict(cls())
            return cls(**{k: v for k, v in raw.items()
                          if k in defaults and type(v) is type(defaults[k])})
        except (OSError, ValueError, AttributeError):
            return cls()


def strategies(root: Path):
    def natural(path):
        return [int(p) if p.isdigit() else p.casefold()
                for p in re.split(r'(\d+)', path.name)]
    return sorted((p for p in root.glob('*.bat')
                   if p.name.casefold().startswith('general') and p.is_file()), key=natural)


def validate_bundle(root: Path):
    required = ['service.bat', 'bin/WinDivert.dll']
    engines = [name for name in ENGINE_NAMES if (root / 'bin' / name).is_file()]
    if 'winws2.exe' in engines:
        required.extend(ZAPRET2_MODULES)
    missing = [name for name in required if not (root / name).is_file()]
    if not engines:
        missing.append('bin/winws.exe или bin/winws2.exe')
    if not strategies(root):
        missing.append('general*.bat')
    if not (root / 'lists').is_dir():
        missing.append('lists/')
    if not any(p.is_file() for p in (root / 'bin').glob('*.sys')):
        missing.append('драйвер WinDivert (bin/*.sys)')
    if missing:
        raise ValueError('Неполный набор zapret. Отсутствует: ' + ', '.join(missing) + '.')


def safe_extract(archive: Path, dest: Path):
    """Validate every member before extracting anything (including Windows names)."""
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        if len(entries) > 12000 or sum(x.file_size for x in entries) > MAX_EXTRACT:
            raise ValueError('Архив превышает допустимый размер.')
        seen = set()
        reserved = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)),
                    *(f'LPT{i}' for i in range(1, 10))}
        for item in entries:
            raw = item.filename
            p = PurePosixPath(raw)
            if (p.is_absolute() or '\\' in raw or not p.parts or '..' in p.parts
                    or stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError('Недопустимый путь в архиве.')
            for part in p.parts:
                if (any(c in part for c in ':<>"|?*') or any(ord(c) < 32 for c in part)
                        or part.endswith((' ', '.')) or part.split('.')[0].upper() in reserved):
                    raise ValueError('Недопустимое имя файла в архиве.')
            key = str(p).casefold()
            if key in seen:
                raise ValueError('Повторяющееся имя в архиве.')
            seen.add(key)
        z.extractall(dest)


def find_bundle(root: Path):
    candidates = [p.parent for p in root.rglob('service.bat') if p.is_file()]
    if not candidates:
        raise ValueError('Неполный набор zapret. В архиве нет service.bat.')
    if len(candidates) == 1:
        validate_bundle(candidates[0])
        return candidates[0]
    valid = []
    for p in candidates:
        try:
            validate_bundle(p)
            valid.append(p)
        except ValueError:
            pass
    if not valid:
        raise ValueError('Неполный набор zapret. Ни одна папка с service.bat не прошла проверку.')
    if len(valid) > 1:
        raise ValueError('В архиве несколько наборов zapret. Импортируйте одну распакованную папку.')
    return valid[0]


def session(direct=False):
    s = requests.Session()
    from . import __version__
    s.headers['User-Agent'] = 'ZapretDesk/' + __version__
    if direct:
        s.trust_env = False
    return s


def latest_release():
    with session() as s:
        r = s.get(API, timeout=(8, 20))
        if r.status_code in (403, 429):
            raise RuntimeError('GitHub ограничил запросы. Повторите проверку позже.')
        r.raise_for_status()
        data = r.json()
    if data.get('draft') or data.get('prerelease') or not data.get('tag_name'):
        raise ValueError('GitHub не вернул стабильный релиз.')
    assets = [a for a in data.get('assets', [])
              if a.get('name', '').lower().endswith('.zip') and a.get('state') == 'uploaded']
    if not assets:
        raise ValueError('У релиза нет готового ZIP-набора. Скачайте и распакуйте '
                         'релиз вручную, затем выберите «Импорт папки».')
    return {'tag': data['tag_name'], 'assets': assets,
            'url': f'https://github.com/{REPO}/releases/latest'}


def download(asset, target: Path, cancel, log, repo=REPO, progress=None):
    url = asset['browser_download_url']
    parsed = urlparse(url)
    if (parsed.scheme != 'https' or parsed.netloc != 'github.com'
            or not parsed.path.startswith(f'/{repo}/releases/download/')):
        raise ValueError('Неожиданный источник архива.')
    digest = hashlib.sha256()
    total = 0
    started = time.monotonic()
    with session() as s, s.get(url, stream=True, timeout=(10, 20)) as r:
        r.raise_for_status()
        with target.open('wb') as out:
            for chunk in r.iter_content(128 * 1024):
                checkpoint(cancel)
                if time.monotonic() - started > 600:
                    raise TimeoutError('Загрузка заняла более 10 минут.')
                total += len(chunk)
                if total > MAX_DOWNLOAD:
                    raise ValueError('Архив больше 256 МБ.')
                digest.update(chunk)
                out.write(chunk)
                if progress and asset.get('size'):
                    progress(total, asset['size'])
    if asset.get('size') and total != asset['size']:
        raise ValueError('Размер архива не совпадает с данными GitHub.')
    expected = asset.get('digest')
    if expected and expected.startswith('sha256:'):
        if digest.hexdigest() != expected.split(':', 1)[1]:
            raise ValueError('SHA-256 не совпадает. Установка отменена.')
        log('Контрольная сумма SHA-256 проверена.')
    else:
        log('GitHub не предоставил SHA-256; архив получен по HTTPS.')


class BundleStore:
    validate = staticmethod(validate_bundle)
    backup_marker = 'service.bat'
    def __init__(self, base: Path):
        self.base = base
        self.current = base / 'bundle'
        self.backups = base / 'backups'
        self.journal = base / 'install-pending.json'
        self.base.mkdir(parents=True, exist_ok=True)
        self.backups.mkdir(exist_ok=True)
        self.history = BackupHistory(self.backups, self.journal, self.backup_marker)
        self.recover()

    def recover(self):
        if self.journal.exists():
            record = json.loads(self.journal.read_text(encoding='utf-8'))
            backup = self.backups / record['backup']
            if backup.parent != self.backups:
                raise ValueError('Повреждён журнал установки.')
            if not self.current.exists() and backup.is_dir():
                backup.rename(self.current)
            self.journal.unlink()

    def version(self):
        try:
            return json.loads((self.current / '.zapretdesk.json').read_text('utf-8'))['tag']
        except (OSError, ValueError, KeyError):
            return 'Локальный набор' if self.current.exists() else 'Не установлен'

    def commit(self, prepared: Path):
        self.validate(prepared)
        backup = self.history.destination()
        had_old = self.current.exists()
        atomic_json(self.journal, {'backup': backup.name})
        try:
            if had_old:
                self.current.rename(backup)
            prepared.rename(self.current)
        except Exception:
            if not self.current.exists() and backup.exists():
                backup.rename(self.current)
            raise
        finally:
            # Retain the journal if rollback itself failed.
            if self.current.exists() or not had_old:
                self.journal.unlink(missing_ok=True)
        return backup if had_old else None

    def restore_failed_start(self, backup: Path, prepared: Path):
        # Return the rejected build to staging, not to the list of rollback targets.
        self.validate(backup)
        atomic_json(self.journal, {'backup': backup.name})
        self.current.rename(prepared)
        backup.rename(self.current)
        self.journal.unlink()

    def prepare_release(self, release, asset, cancel, log):
        temp = Path(tempfile.mkdtemp(prefix='stage-', dir=self.base))
        try:
            log(f'Скачивание {asset["name"]}…')
            archive = temp / 'release.zip'
            download(asset, archive, cancel, log)
            checkpoint(cancel)
            safe_extract(archive, temp / 'unpacked')
            prepared = find_bundle(temp / 'unpacked')
            atomic_json(prepared / '.zapretdesk.json', {'tag': release['tag']})
            checkpoint(cancel)
            return temp, prepared
        except Exception:
            shutil.rmtree(temp, ignore_errors=True)
            raise

    def prepare_local(self, source: Path, cancel):
        source = source.resolve()
        if source == self.current.resolve() or self.base.resolve().is_relative_to(source):
            raise ValueError('Выберите внешнюю распакованную папку zapret.')
        validate_bundle(source)
        temp = Path(tempfile.mkdtemp(prefix='stage-', dir=self.base))
        try:
            for path in source.rglob('*'):
                checkpoint(cancel)
                if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
                    raise ValueError('Папка содержит символические ссылки.')
            shutil.copytree(source, temp / 'prepared')
            checkpoint(cancel)
            validate_bundle(temp / 'prepared')
            return temp, temp / 'prepared'
        except Exception:
            shutil.rmtree(temp, ignore_errors=True)
            raise


@dataclass
class Probe:
    ok: bool
    api: bool
    gateway: bool
    detail: str
    ms: int = 0


def discord_probe(cancel):
    checkpoint(cancel)
    start = time.monotonic()
    api_ok = gateway_ok = False
    details = []
    try:
        with session(direct=True) as s:
            r = s.get('https://discord.com/api/v10/gateway', timeout=(6, 6), allow_redirects=False)
            r.raise_for_status()
            api_ok = r.status_code == 200 and r.json().get('url') == 'wss://gateway.discord.gg'
            if not api_ok:
                details.append('API вернул неожиданный ответ')
    except (requests.RequestException, ValueError) as e:
        details.append('API: ' + type(e).__name__)
    checkpoint(cancel)
    try:
        # Fresh direct TLS/WebSocket; no user token or account login is needed.
        ws = websocket.create_connection('wss://gateway.discord.gg/?v=10&encoding=json',
                                         timeout=6, http_no_proxy=['*'], suppress_origin=True)
        try:
            hello = json.loads(ws.recv())
            gateway_ok = hello.get('op') == 10 and bool(hello.get('d', {}).get('heartbeat_interval'))
            if not gateway_ok:
                details.append('Gateway не прислал Hello')
        finally:
            ws.close(timeout=1)
    except (websocket.WebSocketException, OSError, ValueError) as e:
        details.append('Gateway: ' + type(e).__name__)
    checkpoint(cancel)
    ok = api_ok and gateway_ok
    return Probe(ok, api_ok, gateway_ok,
                 'API и Gateway доступны' if ok else '; '.join(details),
                 int((time.monotonic() - start) * 1000))


def internet_available(cancel):
    # A failed control test means "uncertain", not proof of no Internet.
    for url in ['https://www.microsoft.com/', 'https://www.cloudflare.com/cdn-cgi/trace']:
        checkpoint(cancel)
        try:
            with session(direct=True) as s, s.get(url, timeout=(4, 4), stream=True) as r:
                if r.status_code < 500:
                    return True
        except requests.RequestException:
            pass
    return False


class Controller:
    def __init__(self, engine, store, settings, log, probe=discord_probe, online=internet_available):
        self.engine, self.store, self.settings = engine, store, settings
        self.log, self.probe, self.online = log, probe, online
        from .history import StrategyHistory
        self.history = StrategyHistory(store.base)

    def start(self, name, cancel):
        self.engine.start(self.store.current, name, cancel)
        self.settings.strategy = name
        self.log('Запущена стратегия: ' + name)

    def search(self, cancel):
        if not self.online(cancel):
            raise RuntimeError('Контрольные сайты недоступны. Состояние Интернета неизвестно; '
                               'автоподбор приостановлен. Проверьте подключение.')
        options = [p.name for p in strategies(self.store.current)]
        if not options:
            raise RuntimeError('Сначала установите набор zapret.')
        previous = self.settings.strategy
        was_running = self.engine.running()
        context = self.history.fingerprint()
        options = self.history.ranked(options, previous, context)
        success = False
        try:
            for i, name in enumerate(options, 1):
                checkpoint(cancel)
                self.log(f'Подбор {i}/{len(options)}: {name}')
                self.engine.stop()
                try:
                    self.engine.start(self.store.current, name, cancel)
                except Cancelled:
                    raise
                except Exception as e:
                    self.log(f'Не удалось запустить: {e}')
                    continue
                first = self.probe(cancel)
                self.log(first.detail)
                if not first.ok:
                    self.remember(name, False, context)
                if first.ok:
                    if cancel.wait(1):
                        checkpoint(cancel)
                    second = self.probe(cancel)
                    if second.ok and self.engine.running():
                        self.settings.strategy = name
                        self.remember(name, True, context)
                        success = True
                        self.log('Две проверки пройдены. Стратегия сохранена: ' + name)
                        return second
                    self.remember(name, False, context)
            raise RuntimeError('Рабочая стратегия не найдена. Возможны проблемы DNS, '
                               'Discord или неподходящие стратегии для провайдера.')
        finally:
            if not success:
                self.engine.stop()
                if was_running and previous in options:
                    # Restore even after cancellation; never leave a tested candidate running.
                    self.engine.start(self.store.current, previous, threading.Event())
                    self.log('Восстановлена прежняя стратегия: ' + previous)

    def remember(self, name, ok, context):
        try:
            if self.history.fingerprint() == context:
                self.history.record(name, ok, context)
        except OSError:
            self.log('Историю стратегий не удалось сохранить. Подключение продолжает работать.')
