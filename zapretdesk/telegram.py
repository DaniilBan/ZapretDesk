"""TG WS Proxy integration: official EXE, portable config and MTProto diagnostics."""
from __future__ import annotations
from dataclasses import dataclass
import copy
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlencode
import uuid

import psutil
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .core import BundleStore, Cancelled, atomic_json, checkpoint, download, session, internet_available
from .windows import Engine

TG_REPO = 'Flowseal/tg-ws-proxy'
TG_EXE = 'TgWsProxy_windows.exe'
PORTABLE = 'TgWsProxy_data'
PROFILES = {
    'Стандартный': ['2:149.154.167.220', '4:149.154.167.220'],
    'Без DC → IP': [],
    'Только DC4': ['4:149.154.167.220'],
}


def validate_exe(path):
    with path.open('rb') as f:
        if f.read(2) != b'MZ':
            raise ValueError('Файл не является Windows EXE.')
        f.seek(0x3c)
        offset_data = f.read(4)
        if len(offset_data) != 4:
            raise ValueError('Повреждён заголовок EXE.')
        offset = struct.unpack('<I', offset_data)[0]
        if offset > path.stat().st_size - 6:
            raise ValueError('Повреждён заголовок PE.')
        f.seek(offset)
        if f.read(6) != b'PE\0\0\x64\x86':
            raise ValueError('Нужна версия TgWsProxy для Windows x64 (Intel/AMD).')


def validate_tg(root):
    validate_exe(root / TG_EXE)


def tg_release():
    with session() as s:
        r = s.get(f'https://api.github.com/repos/{TG_REPO}/releases/latest', timeout=(8, 20))
        if r.status_code in (403, 429):
            raise RuntimeError('GitHub ограничил запросы. Попробуйте позже.')
        r.raise_for_status()
        data = r.json()
    if data.get('draft') or data.get('prerelease') or not data.get('tag_name'):
        raise ValueError('GitHub не вернул стабильный релиз TgWsProxy.')
    assets = [a for a in data.get('assets', []) if a.get('name') == TG_EXE and a.get('state') == 'uploaded']
    if len(assets) != 1:
        raise ValueError(f'У релиза нет единственного {TG_EXE}. Используйте импорт EXE.')
    return {'tag': data['tag_name'], 'asset': assets[0],
            'url': f'https://github.com/{TG_REPO}/releases/latest'}


class TgStore(BundleStore):
    validate = staticmethod(validate_tg)
    backup_marker = TG_EXE

    @property
    def config_path(self):
        return self.current / PORTABLE / 'config.json'

    def config(self):
        if self.config_path.exists():
            data = json.loads(self.config_path.read_text('utf-8'))
            if not isinstance(data, dict):
                raise ValueError('Неверный формат конфигурации TgWsProxy.')
            return data
        return {'host': '127.0.0.1', 'port': 1443, 'secret': secrets.token_hex(16),
                'dc_ip': list(PROFILES['Стандартный']), 'cfproxy': True,
                'check_updates': False, 'autostart': False, 'language': 'ru'}

    def write_config(self, config):
        # Never log the secret or the connection URI.
        atomic_json(self.config_path, config)

    def prepare(self, cancel, log, release=None, source=None):
        temp = Path(tempfile.mkdtemp(prefix='stage-', dir=self.base))
        prepared = temp / 'prepared'
        prepared.mkdir()
        try:
            if release:
                log('Скачивание TgWsProxy для Windows x64…')
                download(release['asset'], prepared / TG_EXE, cancel, log, repo=TG_REPO)
                tag = release['tag']
            else:
                checkpoint(cancel)
                shutil.copy2(source, prepared / TG_EXE)
                tag = 'Локальный EXE'
            validate_tg(prepared)
            atomic_json(prepared / '.zapretdesk.json', {'tag': tag})
            checkpoint(cancel)
            return temp, prepared
        except Exception:
            shutil.rmtree(temp, ignore_errors=True)
            raise

    def preserve_config(self, prepared):
        # Called only after the old process stops, so its portable data is stable.
        source = self.current / PORTABLE
        dest = prepared / PORTABLE
        if dest.exists():
            shutil.rmtree(dest)
        if source.exists():
            shutil.copytree(source, dest)
        else:
            dest.mkdir()
            atomic_json(dest / 'config.json', self.config())
        cfg_path = dest / 'config.json'
        cfg = json.loads(cfg_path.read_text('utf-8'))
        # Updates and startup are owned by Zapret Desk.
        cfg['check_updates'] = False
        cfg['autostart'] = False
        atomic_json(cfg_path, cfg)


def connection_values(config):
    port = config.get('port', 1443)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Порт должен быть числом от 1 до 65535.')
    host = config.get('host', '127.0.0.1')
    if host not in ('127.0.0.1', 'localhost', '0.0.0.0'):
        raise ValueError('Диагностика поддерживает локальный IPv4-прокси. Укажите 127.0.0.1 в настройках.')
    secret = config.get('secret', '')
    if not isinstance(secret, str) or len(secret) != 32:
        raise ValueError('Ожидается Secret из 32 шестнадцатеричных символов.')
    try:
        key = bytes.fromhex(secret)
    except ValueError as e:
        raise ValueError('Неверный формат Secret.') from e
    if len(key) != 16:
        raise ValueError('Неверная длина Secret.')
    return '127.0.0.1', port, key


def proxy_link(config):
    host, port, secret = connection_values(config)
    return 'tg://proxy?' + urlencode({'server':host, 'port':port, 'secret':'dd' + secret.hex()})


def profile_name(config):
    return next((name for name, values in PROFILES.items() if config.get('dc_ip') == values), 'Пользовательский')


def client_crypto(secret, dc):
    """Build an MTProxy padded-intermediate obfuscation header and streams."""
    while True:
        init = bytearray(secrets.token_bytes(64))
        if (init[0] not in (0xef, 0x16) and init[:4] not in
                (b'HEAD', b'POST', b'GET ', b'OPTI', b'\xdd'*4, b'\xee'*4)
                and init[4:8] != b'\0'*4):
            break
    init[56:60] = b'\xdd'*4
    init[60:62] = struct.pack('<h', dc)
    reverse = bytes(init[::-1])
    enc = Cipher(algorithms.AES(hashlib.sha256(bytes(init[8:40]) + secret).digest()),
                 modes.CTR(bytes(init[40:56]))).encryptor()
    dec = Cipher(algorithms.AES(hashlib.sha256(reverse[8:40] + secret).digest()),
                 modes.CTR(reverse[40:56])).decryptor()
    encoded = enc.update(bytes(init))
    return bytes(init[:56]) + encoded[56:], enc, dec


def recv_exact(sock, size, cancel, deadline):
    result = bytearray()
    while len(result) < size:
        checkpoint(cancel)
        if time.monotonic() >= deadline:
            raise TimeoutError('Telegram не ответил за отведённое время.')
        sock.settimeout(min(1, max(.05, deadline - time.monotonic())))
        try:
            part = sock.recv(size - len(result))
        except socket.timeout:
            continue
        if not part:
            raise ConnectionError('Соединение закрыто до ответа Telegram.')
        result.extend(part)
    return bytes(result)


@dataclass
class TgProbe:
    ok: bool
    local: bool
    detail: str
    ms: int = 0


def tg_probe(config, cancel, dc=2, timeout=12):
    """Anonymous req_pq_multi/resPQ round trip through the actual local proxy.

    Does not authenticate a Telegram account or read/send any chat messages.
    A successful DC probe does not certify every DC, media route or calls.
    """
    checkpoint(cancel)
    host, port, secret = connection_values(config)
    start = time.monotonic()
    local = False
    try:
        with socket.create_connection((host, port), timeout=3) as sock:
            local = True
            nonce = secrets.token_bytes(16)
            hello, enc, dec = client_crypto(secret, dc)
            body = struct.pack('<I', 0xbe7e8ef1) + nonce
            msg_id = int(time.time() * (1 << 32)) & ~3
            message = struct.pack('<QQI', 0, msg_id, len(body)) + body
            sock.sendall(hello + enc.update(struct.pack('<I', len(message)) + message))
            deadline = start + timeout
            size = struct.unpack('<I', dec.update(recv_exact(sock, 4, cancel, deadline)))[0]
            if not 40 <= size <= 65536:
                raise ValueError('Некорректный размер ответа MTProto.')
            reply = dec.update(recv_exact(sock, size, cancel, deadline))
            body_len = struct.unpack_from('<I', reply, 16)[0]
            if (reply[:8] != b'\0'*8 or body_len < 20 or body_len > size - 20
                    or reply[20:24] != struct.pack('<I', 0x05162463) or reply[24:40] != nonce):
                raise ValueError('Ответ не является ожидаемым resPQ.')
        return TgProbe(True, True, f'Telegram DC{dc} ответил через локальный прокси',
                       int((time.monotonic()-start)*1000))
    except (OSError, ValueError) as e:
        return TgProbe(False, local, f'Проверка DC{dc}: {type(e).__name__}: {e}',
                       int((time.monotonic()-start)*1000))


class TgEngine(Engine):
    def running(self):
        for pid in self.pids():
            try:
                if psutil.Process(pid).name().casefold() == TG_EXE.casefold():
                    return True
            except psutil.NoSuchProcess:
                pass
        return False

    def assert_exclusive(self):
        owned = set(self.pids())
        for proc in psutil.process_iter(['pid', 'name']):
            name = (proc.info['name'] or '').casefold()
            if name.startswith('tgwsproxy') and proc.pid not in owned:
                raise RuntimeError('Другой TgWsProxy уже работает. Закройте его через его трей.')

    def listening(self, port):
        for pid in self.pids():
            try:
                for conn in psutil.Process(pid).net_connections(kind='tcp'):
                    if conn.status == psutil.CONN_LISTEN and conn.laddr.port == port:
                        return True
            except psutil.NoSuchProcess:
                pass
        return False

    def start(self, root, cancel):
        import win32api
        import win32con
        import win32job
        import win32process
        self.assert_exclusive()
        validate_tg(root)
        config = json.loads((root / PORTABLE / 'config.json').read_text('utf-8'))
        host, port, _ = connection_values(config)
        self.stop()
        # Check conflicts without stopping an unrelated listener.
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                sock.bind((host, port))
            except OSError as e:
                raise RuntimeError(f'Порт {port} занят. Выберите другой в настройках TgWsProxy.') from e
        job = win32job.CreateJobObject(None, 'ZapretDesk-TG-' + uuid.uuid4().hex)
        hp = ht = None
        try:
            info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
            info['BasicLimitInformation']['LimitFlags'] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
            env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
            hp, ht, _, _ = win32process.CreateProcess(
                str(root / TG_EXE), subprocess.list2cmdline([str(root / TG_EXE), '--portable']),
                None, None, False, win32con.CREATE_SUSPENDED | win32con.CREATE_UNICODE_ENVIRONMENT,
                env, str(root), win32process.STARTUPINFO())
            win32job.AssignProcessToJobObject(job, hp)
            self.job = job
            win32process.ResumeThread(ht)
            deadline = time.monotonic()+30
            while time.monotonic() < deadline:
                checkpoint(cancel)
                if self.running() and self.listening(port):
                    return
                if cancel.wait(.3):
                    checkpoint(cancel)
            raise RuntimeError('TgWsProxy не открыл порт за 30 секунд. Проверьте его журнал.')
        except Exception:
            if hp:
                try:
                    win32process.TerminateProcess(hp, 1)
                except Exception:
                    pass
            if self.job is not None:
                self.stop()
            else:
                win32api.CloseHandle(job)
            raise
        finally:
            if ht:
                win32api.CloseHandle(ht)
            if hp:
                win32api.CloseHandle(hp)


class TgController:
    def __init__(self, store, engine, log, probe=tg_probe, online=internet_available):
        self.store, self.engine, self.log = store, engine, log
        self.probe, self.online = probe, online
        from .history import StrategyHistory
        self.history = StrategyHistory(store.base)

    def install(self, cancel, release=None, source=None):
        self.engine.assert_exclusive()
        temp, prepared = self.store.prepare(cancel, self.log, release, source)
        try:
            self.replace(prepared, cancel)
        finally:
            shutil.rmtree(temp, ignore_errors=True)

    def replace(self, prepared, cancel):
        checkpoint(cancel)
        self.engine.assert_exclusive()
        active = self.engine.running()
        self.engine.stop()
        backup = None
        try:
            self.store.preserve_config(prepared)
            backup = self.store.commit(prepared)
            if active:
                self.engine.start(self.store.current, threading.Event())
        except Exception:
            self.engine.stop()
            if backup:
                self.store.restore_failed_start(backup, prepared)
            if active and self.store.current.exists():
                self.engine.start(self.store.current, threading.Event())
            raise
        self.log('TgWsProxy установлен. Настройки и Secret сохранены.')
        self.store.history.rotate(self.log)

    def search(self, cancel, dc=2):
        if not self.online(cancel):
            raise RuntimeError('Контрольные сайты недоступны. Подбор профиля отложен.')
        self.engine.assert_exclusive()
        original = copy.deepcopy(self.store.config())
        active = self.engine.running()
        success = False
        current_name = profile_name(original)
        options = [(current_name, original)]
        for name, ips in PROFILES.items():
            cfg = dict(original, dc_ip=list(ips))
            if cfg != original:
                options.append((name, cfg))
        context = self.history.fingerprint()
        by_name = dict(options)
        options = [(name, by_name[name]) for name in self.history.ranked(by_name, current_name, context)]
        try:
            for index, (name, cfg) in enumerate(options, 1):
                checkpoint(cancel)
                self.log(f'Подбор {index}/{len(options)}: {name}')
                self.engine.stop()
                self.store.write_config(cfg)
                try:
                    self.engine.start(self.store.current, cancel)
                except Cancelled:
                    raise
                except Exception as e:
                    self.log('Запуск профиля не удался: ' + str(e))
                    continue
                first = self.probe(cfg, cancel, dc)
                self.log(first.detail)
                if not first.ok:
                    self.remember(name, False, context)
                if first.ok:
                    if cancel.wait(1):
                        checkpoint(cancel)
                    second = self.probe(cfg, cancel, dc)
                    if second.ok and self.engine.running():
                        success = True
                        self.remember(name, True, context)
                        self.log('Рабочий профиль сохранён: ' + profile_name(cfg))
                        return second
                    self.remember(name, False, context)
            raise RuntimeError('Ни один профиль не прошёл проверку. Откройте журнал TgWsProxy.')
        finally:
            if not success:
                self.engine.stop()
                self.store.write_config(original)
                if active:
                    self.engine.start(self.store.current, threading.Event())

    def remember(self, name, ok, context):
        try:
            if self.history.fingerprint() == context:
                self.history.record(name, ok, context)
        except OSError:
            self.log('Историю профилей не удалось сохранить.')
